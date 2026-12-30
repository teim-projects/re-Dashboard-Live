import hashlib
import json
import math
import numbers
import re
import unicodedata
from datetime import date, datetime, time, timedelta

import pandas as pd
from django.db import connection, transaction
from django.utils import timezone

from accounts.breakdown_mapping import (
    REQUIRED_BREAKDOWN_FIELDS,
    canonicalize_breakdown_dataframe,
    normalize_solar_location_id,
)
from accounts.breakdown_event_category import event_category_source_code
from accounts.models import BreakdownClassificationJob


FINGERPRINT_FIELDS = (
    "provider_id",
    "site",
    "gen_date",
    "loc_no",
    "breakdown_remarks",
    "start_time",
    "end_time",
    "duration_hrs",
    "capacity_weighted_hrs",
    "actual_equipment_hrs",
    "event_category",
    "event_category_source",
)

BREAKDOWN_STORAGE_COLUMNS = {
    "state": "`state` VARCHAR(100) NULL",
    "rds_code": "`rds_code` VARCHAR(50) NOT NULL DEFAULT 'UNCATEGORIZED'",
    "system_name": "`system_name` VARCHAR(150) NOT NULL DEFAULT 'General Maintenance'",
    "standard_component": "`standard_component` VARCHAR(150) NOT NULL DEFAULT 'Unmapped Remark'",
    "classification_status": "`classification_status` VARCHAR(16) NOT NULL DEFAULT 'PENDING'",
    "classification_confidence": "`classification_confidence` FLOAT NULL",
    "classification_processed_at": "`classification_processed_at` DATETIME NULL",
    "record_fingerprint": "`record_fingerprint` CHAR(64) NULL",
    "event_category_source": "`event_category_source` VARCHAR(8) NULL",
}
SOLAR_BREAKDOWN_STORAGE_COLUMNS = {
    "parent_site": "`parent_site` VARCHAR(100) NULL",
    "sub_asset_id": "`sub_asset_id` VARCHAR(150) NULL",
    "capacity_weighted_hrs": "`capacity_weighted_hrs` FLOAT NULL",
    "actual_equipment_hrs": "`actual_equipment_hrs` FLOAT NULL",
    "solar_record_key": "`solar_record_key` CHAR(64) NULL",
}

TIME_ONLY_PATTERN = re.compile(
    r"^(\d{1,2})\s*:\s*(\d{2})(?:\s*:\s*(\d{2})(?:\.(\d+))?)?"
    r"\s*([AaPp][Mm])?$"
)


def _normalize_fingerprint_value(value):
    if value is None or pd.isna(value):
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if isinstance(value, str):
        return " ".join(unicodedata.normalize("NFKC", value).casefold().split())
    return str(value)


def breakdown_record_fingerprint(record):
    payload = {
        field: _normalize_fingerprint_value(record.get(field))
        for field in FINGERPRINT_FIELDS
    }
    if payload["event_category_source"] is None:
        payload.pop("event_category_source")
    if not any(value is not None for value in payload.values()):
        payload["legacy_row_id"] = record.get("id")
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def deduplicate_breakdown_dataframe(dataframe):
    rows = dataframe.copy()
    rows["record_fingerprint"] = rows.apply(
        lambda row: breakdown_record_fingerprint(row.to_dict()),
        axis=1,
    )
    before = len(rows)
    rows = rows.drop_duplicates(subset=["record_fingerprint"], keep="first")
    return rows, before - len(rows)


def is_solar_breakdown_table(table_name):
    return bool(
        re.search(
            r"(?:^|_)solar(?:_[a-z0-9]+)*_breakdowndata$",
            table_name,
            re.IGNORECASE,
        )
    )


def solar_breakdown_record_key(record):
    def present(value):
        if value is None:
            return None
        try:
            if pd.isna(value):
                return None
        except (TypeError, ValueError):
            pass
        return value

    site = normalize_solar_location_id(present(record.get("parent_site")))
    asset = present(record.get("sub_asset_id"))
    if asset is None:
        asset = present(record.get("loc_no"))
    if asset is not None:
        asset = unicodedata.normalize("NFKC", str(asset)).strip()

    if not site and asset and "_" in asset:
        site, _ = asset.split("_", 1)
        site = normalize_solar_location_id(site)
    if not site:
        site = normalize_solar_location_id(present(record.get("site")))

    if asset and site and asset.casefold() == site.casefold():
        asset = f"{site}_PLANT"
    elif not asset and site:
        asset = f"{site}_PLANT"

    event_date = _event_date(record.get("gen_date"))
    category = present(record.get("event_category_source"))
    if category is None:
        category = event_category_source_code(
            present(record.get("event_category"))
        )
    if category is None:
        category = present(record.get("event_category"))
    if not site or not asset or not event_date or not category:
        return None

    return (
        site.casefold(),
        event_date.isoformat(),
        asset.casefold(),
        str(category).strip().casefold(),
    )


def _solar_record_key_fingerprint(record):
    key = solar_breakdown_record_key(record)
    payload = key or ("record", breakdown_record_fingerprint(record))
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def deduplicate_solar_breakdown_dataframe(dataframe):
    rows, duplicate_count = deduplicate_breakdown_dataframe(dataframe)
    rows["solar_record_key"] = rows.apply(
        lambda row: _solar_record_key_fingerprint(row.to_dict()),
        axis=1,
    )
    before = len(rows)
    rows = rows.drop_duplicates(subset=["solar_record_key"], keep="first")
    return rows, duplicate_count + before - len(rows)


def enqueue_breakdown_classification_jobs(table_name, record_ids):
    if not record_ids:
        return

    chunk_size = 500
    now = timezone.now()
    for start in range(0, len(record_ids), chunk_size):
        chunk = record_ids[start:start + chunk_size]
        BreakdownClassificationJob.objects.bulk_create(
            [
                BreakdownClassificationJob(
                    table_name=table_name,
                    record_id=record_id,
                )
                for record_id in chunk
            ],
            batch_size=chunk_size,
            ignore_conflicts=True,
        )
        BreakdownClassificationJob.objects.filter(
            table_name=table_name,
            record_id__in=chunk,
        ).update(
            status=BreakdownClassificationJob.Status.PENDING,
            attempts=0,
            last_error="",
            updated_at=now,
        )


def ensure_breakdown_deduplication(table_name):
    if not re.fullmatch(r"[a-zA-Z0-9_]+", table_name):
        raise ValueError("Invalid breakdown table name.")

    with connection.cursor() as cursor:
        cursor.execute(f"SHOW COLUMNS FROM `{table_name}`")
        existing_columns = {row[0].lower() for row in cursor.fetchall()}
        for column_name, definition in BREAKDOWN_STORAGE_COLUMNS.items():
            if column_name not in existing_columns:
                cursor.execute(
                    f"ALTER TABLE `{table_name}` ADD COLUMN {definition}"
                )
                existing_columns.add(column_name)
        is_solar = is_solar_breakdown_table(table_name)
        if is_solar:
            for column_name, definition in SOLAR_BREAKDOWN_STORAGE_COLUMNS.items():
                if column_name not in existing_columns:
                    cursor.execute(
                        f"ALTER TABLE `{table_name}` ADD COLUMN {definition}"
                    )
                    existing_columns.add(column_name)

        cursor.execute(f"SHOW FULL COLUMNS FROM `{table_name}`")
        needs_utf8mb4 = any(
            row[2] and not row[2].lower().startswith("utf8mb4")
            for row in cursor.fetchall()
        )
        if needs_utf8mb4:
            cursor.execute(
                f"ALTER TABLE `{table_name}` CONVERT TO CHARACTER SET "
                "utf8mb4 COLLATE utf8mb4_unicode_ci"
            )

        cursor.execute(f"SHOW INDEX FROM `{table_name}`")
        indexes = {}
        for row in cursor.fetchall():
            indexes.setdefault(row[2], []).append(row)
        has_unique_solar_key = any(
            len(index_rows) == 1
            and index_rows[0][1] == 0
            and index_rows[0][4] == "solar_record_key"
            for index_rows in indexes.values()
        )
        if is_solar and not has_unique_solar_key:
            cursor.execute(
                f"SELECT `id`, `parent_site`, `gen_date`, `loc_no`, "
                f"`sub_asset_id`, `event_category_source`, `event_category`, "
                f"`site`, `record_fingerprint` FROM `{table_name}` ORDER BY `id`"
            )
            columns = (
                "id", "parent_site", "gen_date", "loc_no", "sub_asset_id",
                "event_category_source", "event_category", "site",
                "record_fingerprint",
            )
            seen_keys = set()
            duplicate_ids = []
            updates = []
            for row in cursor.fetchall():
                record = dict(zip(columns, row))
                solar_key = _solar_record_key_fingerprint(record)
                if solar_key in seen_keys:
                    duplicate_ids.append(record["id"])
                else:
                    seen_keys.add(solar_key)
                    updates.append((solar_key, record["id"]))
            if duplicate_ids:
                placeholders = ", ".join(["%s"] * len(duplicate_ids))
                cursor.execute(
                    f"DELETE FROM `{table_name}` WHERE `id` IN ({placeholders})",
                    duplicate_ids,
                )
            if updates:
                cursor.executemany(
                    f"UPDATE `{table_name}` SET `solar_record_key` = %s "
                    "WHERE `id` = %s",
                    updates,
                )
            cursor.execute(
                f"CREATE UNIQUE INDEX `uq_solar_breakdown_key` "
                f"ON `{table_name}` (`solar_record_key`)"
            )

        has_unique_fingerprint = any(
            len(index_rows) == 1
            and index_rows[0][1] == 0
            and index_rows[0][4] == "record_fingerprint"
            for index_rows in indexes.values()
        )
        if has_unique_fingerprint:
            return

        fingerprint_columns = [
            field
            for field in FINGERPRINT_FIELDS
            if field in existing_columns
        ]
        select_columns = ["id", *fingerprint_columns, "record_fingerprint"]
        cursor.execute(
            f"SELECT {', '.join(f'`{column}`' for column in select_columns)} "
            f"FROM `{table_name}` ORDER BY `id`"
        )
        rows = cursor.fetchall()
        seen_fingerprints = set()
        duplicate_ids = []
        updates = []
        for row in rows:
            record = dict(zip(select_columns, row))
            fingerprint = breakdown_record_fingerprint(record)
            if fingerprint in seen_fingerprints:
                duplicate_ids.append(record["id"])
            else:
                seen_fingerprints.add(fingerprint)
                updates.append((fingerprint, record["id"]))

        if updates:
            cursor.executemany(
                f"UPDATE `{table_name}` SET `record_fingerprint` = %s WHERE `id` = %s",
                updates,
            )
        if duplicate_ids:
            placeholders = ", ".join(["%s"] * len(duplicate_ids))
            cursor.execute(
                f"DELETE FROM `{table_name}` WHERE `id` IN ({placeholders})",
                duplicate_ids,
            )
        cursor.execute(
            f"CREATE UNIQUE INDEX `uq_record_fingerprint` "
            f"ON `{table_name}` (`record_fingerprint`)"
        )


def insert_canonical_breakdown_rows(table_name, dataframe):
    if dataframe.empty:
        return 0, 0

    missing_fields = REQUIRED_BREAKDOWN_FIELDS - set(dataframe.columns)
    if missing_fields:
        raise ValueError(
            "Canonical breakdown rows are missing required fields: "
            + ", ".join(sorted(missing_fields))
        )

    dataframe = normalize_breakdown_datetime_columns(dataframe)
    ensure_breakdown_deduplication(table_name)
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(f"SHOW COLUMNS FROM `{table_name}`")
            table_columns = {row[0].lower() for row in cursor.fetchall()}

        if is_solar_breakdown_table(table_name):
            rows, duplicate_count = deduplicate_solar_breakdown_dataframe(
                dataframe
            )
        else:
            rows, duplicate_count = deduplicate_breakdown_dataframe(dataframe)
        final_columns = [
            column for column in rows.columns
            if column.lower() in table_columns
            and column.lower() != "energy_type"
        ]
        if "record_fingerprint" not in final_columns:
            raise RuntimeError(
                f"Breakdown table '{table_name}' does not contain record_fingerprint."
            )

        inserted_ids = []
        columns_sql = ", ".join(f"`{column}`" for column in final_columns)
        placeholders = ", ".join(["%s"] * len(final_columns))
        insert_sql = (
            f"INSERT IGNORE INTO `{table_name}` ({columns_sql}) "
            f"VALUES ({placeholders})"
        )
        use_solar_key = (
            is_solar_breakdown_table(table_name)
            and "solar_record_key" in final_columns
        )
        fp_idx = final_columns.index("record_fingerprint")
        sk_idx = final_columns.index("solar_record_key") if use_solar_key else None
        key_col = "solar_record_key" if use_solar_key else "record_fingerprint"
        key_idx = sk_idx if use_solar_key else fp_idx

        all_rows = [
            tuple(None if pd.isna(value) else value for value in row)
            for row in rows[final_columns].itertuples(index=False, name=None)
        ]

        chunk_size = 250
        with connection.cursor() as cursor:
            for start in range(0, len(all_rows), chunk_size):
                chunk = all_rows[start:start + chunk_size]
                chunk_fps = [row[fp_idx] for row in chunk if row[fp_idx] is not None]
                existing_fps = set()
                if chunk_fps:
                    in_sql = ", ".join(["%s"] * len(chunk_fps))
                    cursor.execute(
                        f"SELECT `record_fingerprint` FROM `{table_name}` "
                        f"WHERE `record_fingerprint` IN ({in_sql})",
                        chunk_fps,
                    )
                    existing_fps = {row[0] for row in cursor.fetchall()}

                existing_sks = set()
                if use_solar_key:
                    chunk_sks = [row[sk_idx] for row in chunk if row[sk_idx] is not None]
                    if chunk_sks:
                        in_sql = ", ".join(["%s"] * len(chunk_sks))
                        cursor.execute(
                            f"SELECT `solar_record_key` FROM `{table_name}` "
                            f"WHERE `solar_record_key` IN ({in_sql})",
                            chunk_sks,
                        )
                        existing_sks = {row[0] for row in cursor.fetchall()}

                new_rows = [
                    row for row in chunk
                    if row[fp_idx] not in existing_fps
                    and (not use_solar_key or row[sk_idx] not in existing_sks)
                ]
                if not new_rows:
                    continue

                cursor.executemany(insert_sql, new_rows)
                new_keys = [row[key_idx] for row in new_rows if row[key_idx] is not None]
                if new_keys:
                    in_sql = ", ".join(["%s"] * len(new_keys))
                    cursor.execute(
                        f"SELECT `id` FROM `{table_name}` "
                        f"WHERE `{key_col}` IN ({in_sql})",
                        new_keys,
                    )
                    inserted_ids.extend(row[0] for row in cursor.fetchall())

        if inserted_ids:
            enqueue_breakdown_classification_jobs(table_name, inserted_ids)

    return len(inserted_ids), duplicate_count + len(rows) - len(inserted_ids)


def _event_date(value):
    if value is None or pd.isna(value):
        return None
    parsed = pd.to_datetime(value, errors="coerce")
    if pd.isna(parsed):
        return None
    return parsed.date()


def _parse_time_only_text(value):
    match = TIME_ONLY_PATTERN.fullmatch(value)
    if match:
        hour, minute, second, fractional, meridiem = match.groups()
        hour = int(hour)
        minute = int(minute)
        second = int(second or 0)
        microsecond = int((fractional or "")[:6].ljust(6, "0"))
        if meridiem:
            if not 1 <= hour <= 12:
                raise ValueError("Hour is out of range for an AM/PM value.")
            hour = hour % 12 + (12 if meridiem.lower() == "pm" else 0)
        return time(hour, minute, second, microsecond)

    for time_format in ("%H:%M:%S", "%H:%M", "%H:%M:%S.%f", "%H:%M.%f"):
        try:
            return datetime.strptime(value, time_format).time()
        except ValueError:
            continue
    return None


def _normalize_breakdown_datetime(value, event_date_value, column_name, row_number):
    if value is None or pd.isna(value):
        return None
    if isinstance(value, timedelta):
        event_date = _event_date(event_date_value)
        if event_date is None:
            raise ValueError(
                f"Cannot normalize time-only {column_name} value at row {row_number}: "
                "the event date is missing or invalid."
            )
        return datetime.combine(event_date, time.min) + value
    if isinstance(value, str):
        value = unicodedata.normalize("NFKC", value)
        value = "".join(
            character
            for character in value
            if unicodedata.category(character) not in {"Cc", "Cf"}
        ).strip()
        if not value:
            return None
        try:
            parsed_time = _parse_time_only_text(value)
        except ValueError as error:
            raise ValueError(
                f"Invalid {column_name} value '{value}' at row {row_number}."
            ) from error
        if parsed_time is not None:
            value = parsed_time
        else:
            parsed = pd.to_datetime(value, errors="coerce")
            if pd.isna(parsed):
                raise ValueError(
                    f"Could not parse {column_name} value {value!r} at row {row_number}."
                )
            return parsed.to_pydatetime()

    if isinstance(value, numbers.Real) and not isinstance(value, bool):
        if 0 <= value <= 1:
            seconds = round(float(value) * 24 * 60 * 60) % (24 * 60 * 60)
            value = (datetime.min + timedelta(seconds=seconds)).time()

    if isinstance(value, time):
        event_date = _event_date(event_date_value)
        if event_date is None:
            raise ValueError(
                f"Cannot normalize time-only {column_name} value at row {row_number}: "
                "the event date is missing or invalid."
            )
        return datetime.combine(event_date, value)

    if isinstance(value, datetime):
        if value.date() == date(1899, 12, 30):
            event_date = _event_date(event_date_value)
            if event_date is None:
                raise ValueError(
                    f"Cannot normalize time-only {column_name} value at row {row_number}: "
                    "the event date is missing or invalid."
                )
            return datetime.combine(event_date, value.time())
        return value

    if isinstance(value, date):
        return datetime.combine(value, time.min)

    parsed = pd.to_datetime(value, errors="coerce")
    if pd.isna(parsed):
        raise ValueError(
            f"Could not parse {column_name} value {value!r} at row {row_number}."
        )
    return parsed.to_pydatetime()


def normalize_breakdown_datetime_columns(dataframe):
    rows = dataframe.copy()
    if "gen_date" not in rows.columns:
        return rows

    for column_name in ("start_time", "end_time"):
        if column_name not in rows.columns:
            continue
        rows[column_name] = pd.Series(
            [
                _normalize_breakdown_datetime(
                    value,
                    event_date_value,
                    column_name,
                    row_number,
                )
                for row_number, (value, event_date_value) in enumerate(
                    zip(rows[column_name], rows["gen_date"]),
                    start=1,
                )
            ],
            index=rows.index,
            dtype=object,
        )
    return rows


def insert_mapped_breakdown_rows(
    table_name,
    dataframe,
    mappings,
    metadata=None,
    solar_banner_location=None,
    source_filename=None,
):
    rows, _ = canonicalize_breakdown_dataframe(
        dataframe,
        mappings,
        solar_banner_location=solar_banner_location,
        source_filename=source_filename,
    )
    rows = rows.dropna(subset=list(REQUIRED_BREAKDOWN_FIELDS))
    for column, value in (metadata or {}).items():
        if column.lower() == "energy_type":
            continue
        rows[column] = value
    return insert_canonical_breakdown_rows(table_name, rows)
