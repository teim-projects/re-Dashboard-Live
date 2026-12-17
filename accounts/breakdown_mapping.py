
import math
import numbers
import os
import re
import unicodedata
from datetime import datetime, time, timedelta
from types import SimpleNamespace

import pandas as pd

from accounts.breakdown_event_category import (
    event_category_source_code,
    normalize_event_category,
)


SOLAR_EVENT_CATEGORY_FIELDS = {
    "event_category_fm": "FM",
    "event_category_gf": "GF",
    "event_category_u": "U",
    "event_category_s": "S",
}
SOLAR_BREAKDOWN_HEADER_ALIASES = {
    "gen_date": {
        "date",
        "dgr_date",
        "event_date",
        "gen_date",
        "generation_date",
        "breakdown_date",
        "date_of_event",
    },
    "breakdown_remarks": {
        "breakdown_remarks",
        "breakdown_remark",
        "breakdown_details",
        "breakdown_description",
        "unnamed_19",
        "fault_description",
        "remarks_breakdown",
        "remarks",
        "remark",
        "description",
        "event_description",
    },
    "event_category_fm": {
        "fm",
        "fm_hrs",
        "fm_hours",
        "fm_duration",
        "force_majeure",
        "force_majeure_hours",
    },
    "event_category_gf": {
        "gf",
        "gf_hrs",
        "gf_hours",
        "gf_duration",
        "grid_failure",
        "grid_fault",
    },
    "event_category_u": {
        "u",
        "u_hrs",
        "u_hours",
        "u_duration",
        "unscheduled",
        "unscheduled_hours",
    },
    "event_category_s": {
        "s",
        "s_hrs",
        "s_hours",
        "s_duration",
        "scheduled",
        "scheduled_hours",
    },
}
SOLAR_REQUIRED_BREAKDOWN_FIELDS = {"gen_date", "breakdown_remarks"}
SOLAR_MAIN_REQUIRED_COLUMNS = {"date", "site", "location"}
SOLAR_WEATHER_WORDS = {
    "and", "bad", "clear", "cloud", "cloudy", "condition", "conditions",
    "drizzle", "driziling", "drizling", "drizzling", "fair", "fine", "good",
    "haze", "inttermediate", "intermediate", "intermitent", "intermittent",
    "irradiance", "irradiation", "mist", "monsoon", "nil",
    "normal", "overcast", "partly", "poor", "radiation", "rain", "rainy",
    "sky", "storm", "sun", "sunny", "weather", "wind", "windy",
}
SOLAR_NON_EVENT_REMARKS = {"-", "n a", "na", "nil", "none"}

MULTI_SOURCE_BREAKDOWN_FIELDS = {
    "loc_no": "_",
    "breakdown_remarks": "_",
}

REQUIRED_BREAKDOWN_FIELDS = {"gen_date", "loc_no", "breakdown_remarks"}


def _solar_header_matches_alias(header, aliases):
    normalized_header = re.sub(r"[^a-z0-9]+", "", str(header).lower())
    return any(
        normalized_header == re.sub(r"[^a-z0-9]+", "", alias.lower())
        for alias in aliases
    )


def is_solar_non_event_remark(remarks, weather=None):
    def is_weather_or_empty(value):
        if value is None or pd.isna(value):
            return True
        text = unicodedata.normalize("NFKC", str(value)).strip().casefold()
        normalized = re.sub(r"[^a-z0-9]+", " ", text).strip()
        if not normalized or normalized in SOLAR_NON_EVENT_REMARKS:
            return True
        words = set(re.findall(r"[a-z]+", normalized))
        return bool(words) and words.issubset(SOLAR_WEATHER_WORDS)

    return is_weather_or_empty(remarks) and is_weather_or_empty(weather)


def fill_solar_unnamed_headers(dataframe, previous_header_row):
    if previous_header_row is None:
        return dataframe

    columns = list(dataframe.columns)
    previous_values = list(previous_header_row)
    for index, column in enumerate(columns):
        is_unnamed = (
            not str(column).strip()
            or re.fullmatch(r"unnamed\s*:\s*\d+", str(column).strip(), re.IGNORECASE)
        )
        if not is_unnamed or index >= len(previous_values):
            continue
        previous_value = previous_values[index]
        if previous_value is not None and pd.notna(previous_value):
            previous_value = str(previous_value).strip()
            if previous_value:
                columns[index] = previous_value

    dataframe.columns = columns
    return dataframe


def is_summary_sheet(sheet_name):
    return "summary" in re.findall(r"[a-z0-9]+", str(sheet_name).lower())


def is_solar_category_mapping(mapping_fields):
    canonical_headers = {
        getattr(mapping, "canonical_header", mapping)
        for mapping in mapping_fields
    }
    return bool(canonical_headers & set(SOLAR_EVENT_CATEGORY_FIELDS))


def required_breakdown_fields(mapping_fields):
    if is_solar_category_mapping(mapping_fields):
        return SOLAR_REQUIRED_BREAKDOWN_FIELDS
    return REQUIRED_BREAKDOWN_FIELDS


def has_solar_main_columns(columns):
    normalized_columns = {str(column).strip().lower() for column in columns}
    return SOLAR_MAIN_REQUIRED_COLUMNS.issubset(normalized_columns)


def is_solar_breakdown_only_upload(table_name, is_mapped_dgr_source, columns):
    return (
        "solar" in str(table_name).lower()
        and is_mapped_dgr_source
        and not has_solar_main_columns(columns)
    )


def resolve_solar_breakdown_mappings(columns, mappings):
    normalized_columns = {str(column).strip().lower() for column in columns}
    mappings = list(mappings)
    if mappings and has_required_breakdown_sources(normalized_columns, mappings):
        return list(mappings)

    matched_mappings = [
        mapping
        for mapping in mappings
        if mapping.source_header in normalized_columns
    ]
    inferred_categories = {
        canonical
        for canonical in SOLAR_EVENT_CATEGORY_FIELDS
        if any(
            _solar_header_matches_alias(
                column,
                SOLAR_BREAKDOWN_HEADER_ALIASES[canonical],
            )
            for column in normalized_columns
        )
    }
    if not inferred_categories:
        return matched_mappings

    matched_mappings = [
        mapping
        for mapping in matched_mappings
        if mapping.canonical_header != "event_category"
    ]
    mapped_fields = {mapping.canonical_header for mapping in matched_mappings}
    used_sources = {mapping.source_header for mapping in matched_mappings}
    for canonical, aliases in SOLAR_BREAKDOWN_HEADER_ALIASES.items():
        if canonical in mapped_fields:
            continue
        source = next(
            (
                header for header in columns
                if _solar_header_matches_alias(header, aliases)
                and str(header).strip().lower() not in used_sources
            ),
            None,
        )
        if source is None:
            continue
        source = str(source).strip().lower()
        matched_mappings.append(
            SimpleNamespace(
                source_header=source,
                canonical_header=canonical,
            )
        )
        mapped_fields.add(canonical)
        used_sources.add(source)

    return matched_mappings


def normalize_solar_location_id(value):
    if value is None or pd.isna(value):
        return None
    text = unicodedata.normalize("NFKC", str(value)).strip().upper()
    if not text:
        return None

    match = re.fullmatch(r"([A-Z]{1,4})[\s_-]*(\d{1,4})", text)
    if match:
        return f"{match.group(1)}-{match.group(2)}"

    text = re.sub(r"[^A-Z0-9]+", "-", text).strip("-")
    return text or None


def _solar_filename_stem(filename):
    if not filename:
        return ""
    filename = str(filename).replace("\\", "/").rsplit("/", 1)[-1]
    return os.path.splitext(filename)[0]


def extract_solar_banner_location(rows):
    for row in rows:
        values = [str(value).strip() for value in row if pd.notna(value)]
        for index, value in enumerate(values):
            match = re.search(
                r"\blocation\s*(?:no\.?|number)\s*[:#-]?\s*(.*)$",
                value,
                re.IGNORECASE,
            )
            if not match:
                continue
            location = match.group(1).strip()
            if not location and index + 1 < len(values):
                location = values[index + 1]
            normalized = normalize_solar_location_id(location)
            if normalized:
                return normalized
    return None


def _solar_location_from_filename(filename):
    stem = _solar_filename_stem(filename)
    if not stem:
        return None
    match = re.search(
        r"(?<![A-Z0-9])([A-Z]{1,2})[-_\s]*(\d{1,3})(?!\d)",
        stem,
        re.IGNORECASE,
    )
    if not match:
        return None
    return normalize_solar_location_id("".join(match.groups()))


def _solar_sub_asset_from_remarks(remarks):
    if remarks is None or pd.isna(remarks):
        return None
    text = unicodedata.normalize("NFKC", str(remarks))
    match = re.search(r"\b(?:inverter|inv)\s*[-#:]?\s*0*(\d{1,2})\b", text, re.I)
    if match:
        return f"INV-{int(match.group(1)):02d}"

    match = re.search(
        r"\b(?:feeder|fedeer|fdr)\b\s*(?:no\.?\s*)?[-#:]?\s*"
        r"((?:\d{1,3}\s*(?:,|&|and|-)\s*)*\d{1,3})",
        text,
        re.I,
    )
    if match:
        feeder_numbers = [
            int(number) for number in re.findall(r"\d{1,3}", match.group(1))
        ]
        if len(feeder_numbers) == 1:
            return f"FDR-{feeder_numbers[0]:02d}"
        return "FDR-" + "-".join(str(number) for number in feeder_numbers)

    match = re.search(r"\bptr\s*[-#:]?\s*0*(\d{1,2})\b", text, re.I)
    if match:
        return f"PTR-{int(match.group(1)):02d}"
    if re.search(r"\b132\s*kv\s*(?:transmission\s*)?line\b", text, re.I):
        return "LINE-01"
    return None


def _split_solar_compound_remarks(remarks):
    if remarks is None or pd.isna(remarks):
        return [remarks]
    text = unicodedata.normalize("NFKC", str(remarks)).strip()
    if not text:
        return [remarks]

    numbered_parts = re.split(r"\s+(?=\d+\s*[.)]\s+)", text)
    clauses = []
    equipment_clause = re.compile(
        r"\s+\band\b\s+(?:(?:[A-Z]{1,4}\s*[- ]?\s*\d+)\s*)?"
        r"(?=(?:inverter|inv\b|feeder|fedeer|fdr\b|ptr\b|transformer|"
        r"132\s*kv|vcb\b|isolator|breaker)\b)",
        re.IGNORECASE,
    )
    for part in numbered_parts:
        part = re.sub(r"^\s*\d+\s*[.)]\s*", "", part).strip()
        for line in re.split(r"[;\n]+", part):
            clauses.extend(
                clause.strip()
                for clause in equipment_clause.split(line)
                if clause.strip()
            )
    return clauses or [text]


def _solar_parse_duration_text(value):
    text = str(value or "").strip().casefold()
    if not text:
        return None

    hours = re.search(r"(\d+(?:\.\d+)?)\s*(?:hours?|hrs?|h)\b", text)
    minutes = re.search(r"(\d+(?:\.\d+)?)\s*(?:minutes?|mins?|m)\b", text)
    seconds = re.search(r"(\d+(?:\.\d+)?)\s*(?:seconds?|secs?|s)\b", text)
    if hours or minutes or seconds:
        return (
            float(hours.group(1)) if hours else 0
        ) + (
            float(minutes.group(1)) / 60 if minutes else 0
        ) + (
            float(seconds.group(1)) / 3600 if seconds else 0
        )

    clock = re.search(r"\b(\d{1,3}):(\d{2})(?::(\d{2}))?\b", text)
    if clock:
        return (
            int(clock.group(1))
            + int(clock.group(2)) / 60
            + int(clock.group(3) or 0) / 3600
        )
    return None


def _solar_parse_time_range(remarks):
    if remarks is None or pd.isna(remarks):
        return None
    match = re.search(
        r"\b(?:from|at)?\s*(\d{1,2}:\d{2})(?::\d{2})?\s*(?:hrs?|h)?"
        r"\s+to\s+(\d{1,2}:\d{2})(?::\d{2})?\s*(?:hrs?|h)?\b",
        str(remarks),
        re.I,
    )
    if not match:
        return None
    start_hour, start_minute = (int(value) for value in match.group(1).split(":"))
    end_hour, end_minute = (int(value) for value in match.group(2).split(":"))
    start_minutes = start_hour * 60 + start_minute
    end_minutes = end_hour * 60 + end_minute
    if end_minutes < start_minutes:
        end_minutes += 24 * 60
    return (end_minutes - start_minutes) / 60


def _solar_labelled_actual_hours(remarks):
    if remarks is None or pd.isna(remarks):
        return None
    pattern = re.compile(
        r"\b(?:total\s*)?(?:b\s*/\s*d|breakdown\s*(?:time|duration))"
        r"\s*(?:time)?\s*[:=]\s*([^.;\n]+)",
        re.I,
    )
    labelled_values = [
        _solar_parse_duration_text(match.group(1))
        for match in pattern.finditer(str(remarks))
    ]
    labelled_values = [value for value in labelled_values if value is not None]
    if not labelled_values:
        return None
    total_label = re.search(
        r"\btotal\s*(?:b\s*/\s*d|breakdown)",
        str(remarks),
        re.I,
    )
    if total_label:
        return labelled_values[0]
    return sum(labelled_values)


def _solar_explicit_actual_hours(remarks):
    if remarks is None or pd.isna(remarks):
        return None
    text = str(remarks)
    labelled = _solar_labelled_actual_hours(text)
    if labelled is not None:
        return labelled
    ranged = _solar_parse_time_range(text)
    if ranged is not None:
        return ranged
    equals_match = re.search(
        r"=\s*(\d+(?:\.\d+)?)\s*(hours?|hrs?|h|minutes?|mins?|m)\b",
        text,
        re.I,
    )
    if equals_match:
        return _solar_parse_duration_text(equals_match.group(0).lstrip("= "))
    return _solar_parse_duration_text(text)


def _solar_fault_duration_weights(remarks):
    weights = []
    for clause in remarks:
        ranged = _solar_parse_time_range(clause)
        if ranged is not None:
            weights.append(ranged)
            continue
        has_total_duration = re.search(
            r"\btotal\s*(?:b\s*/\s*d|breakdown)",
            str(clause),
            re.I,
        )
        weights.append(
            None if has_total_duration else _solar_explicit_actual_hours(clause)
        )
    known_weights = [
        weight for weight in weights
        if weight is not None and weight > 0
    ]
    if known_weights:
        fallback_weight = sum(known_weights) / len(known_weights)
        resolved_weights = [
            weight if weight is not None else fallback_weight
            for weight in weights
        ]
        total_weight = sum(resolved_weights)
        if total_weight > 0:
            return [weight / total_weight for weight in resolved_weights]
    return [1 / len(remarks)] * len(remarks)


def _allocate_solar_duration(total, shares):
    allocated = [total * share for share in shares]
    if allocated:
        allocated[-1] += total - sum(allocated)
    return allocated


def _solar_site_name(row):
    for column in (
        "provider_site_name",
        "site",
        "site_name",
        "plant",
        "plant_name",
        "project",
        "project_name",
    ):
        if column in row.index and pd.notna(row[column]) and str(row[column]).strip():
            return normalize_solar_location_id(row[column])
    return None


def _solar_category_duration_hours(value, source_header, row_number):
    if value is None or pd.isna(value):
        return 0.0
    if isinstance(value, bool):
        raise ValueError(
            f"Invalid duration in source column '{source_header}' at row {row_number}."
        )
    if isinstance(value, timedelta):
        duration = value.total_seconds() / 3600
    elif isinstance(value, datetime):
        duration = (
            value.hour
            + value.minute / 60
            + value.second / 3600
            + value.microsecond / 3_600_000_000
        )
    elif isinstance(value, time):
        duration = (
            value.hour
            + value.minute / 60
            + value.second / 3600
            + value.microsecond / 3_600_000_000
        )
    elif isinstance(value, numbers.Real):
        duration = float(value)
    else:
        text = str(value).strip()
        if not text:
            return 0.0
        day_match = re.fullmatch(
            r"(\d+(?:\.\d+)?)\s+days?,?\s+(\d{1,3}):(\d{2})(?::(\d{2}(?:\.\d+)?))?",
            text,
            re.IGNORECASE,
        )
        if day_match:
            days, hours, minutes, seconds = day_match.groups()
            duration = (
                float(days) * 24
                + int(hours)
                + int(minutes) / 60
                + float(seconds or 0) / 3600
            )
        elif ":" in text:
            parts = text.split(":")
            try:
                if len(parts) == 2:
                    hours, minutes = float(parts[0]), float(parts[1])
                    if minutes >= 60:
                        raise ValueError
                    duration = hours + minutes / 60
                elif len(parts) == 3:
                    hours, minutes, seconds = (
                        float(parts[0]),
                        float(parts[1]),
                        float(parts[2]),
                    )
                    if minutes >= 60 or seconds >= 60:
                        raise ValueError
                    duration = hours + minutes / 60 + seconds / 3600
                else:
                    raise ValueError
            except ValueError as error:
                raise ValueError(
                    f"Invalid duration '{text}' in source column "
                    f"'{source_header}' at row {row_number}."
                ) from error
        else:
            try:
                duration = float(text)
            except ValueError as error:
                raise ValueError(
                    f"Invalid duration '{text}' in source column "
                    f"'{source_header}' at row {row_number}."
                ) from error

    if not math.isfinite(duration):
        raise ValueError(
            f"Invalid duration in source column '{source_header}' at row {row_number}."
        )
    if duration < 0:
        raise ValueError(
            f"Negative duration in source column '{source_header}' at row {row_number}."
        )
    return duration


def canonicalize_breakdown_dataframe(
    dataframe,
    mappings,
    solar_banner_location=None,
    source_filename=None,
):
    solar_category_mapping_configured = is_solar_category_mapping(mappings)
    source_to_canonical = {
        mapping.source_header: mapping.canonical_header
        for mapping in mappings
    }
    available_mappings = {
        source: canonical
        for source, canonical in source_to_canonical.items()
        if source in dataframe.columns
    }
    category_mappings = [
        (source, canonical)
        for source, canonical in available_mappings.items()
        if canonical in SOLAR_EVENT_CATEGORY_FIELDS
    ]
    if solar_category_mapping_configured and not category_mappings:
        raise ValueError("No mapped solar FM/GF/U/S duration columns are present.")
    standard_mappings = {
        source: canonical
        for source, canonical in available_mappings.items()
        if canonical not in SOLAR_EVENT_CATEGORY_FIELDS
    }
    if category_mappings and "event_category" in standard_mappings.values():
        raise ValueError(
            "Map either the standard Event category column or the solar "
            "FM/GF/U/S duration columns, not both."
        )

    required_fields = required_breakdown_fields(available_mappings.values())
    missing_fields = required_fields - set(available_mappings.values())
    if missing_fields:
        raise ValueError(
            "Breakdown sheet is missing mapped source columns for: "
            + ", ".join(sorted(missing_fields))
        )

    canonical_sources = {}
    for source, canonical in standard_mappings.items():
        canonical_sources.setdefault(canonical, []).append(source)

    result = dataframe.copy()
    for canonical, sources in canonical_sources.items():
        if len(sources) == 1:
            result[canonical] = dataframe[sources[0]]
            continue

        separator = MULTI_SOURCE_BREAKDOWN_FIELDS.get(canonical)
        if separator is None:
            raise ValueError(
                f"Only these canonical fields support combining source columns: "
                f"{', '.join(sorted(MULTI_SOURCE_BREAKDOWN_FIELDS))}."
            )

        result[canonical] = dataframe[sources].apply(
            lambda row: separator.join(
                str(value).strip()
                for value in row
                if pd.notna(value) and str(value).strip()
            ),
            axis=1,
        ).replace("", None)

    if "event_category" in result:
        raw_categories = result["event_category"]
        if "event_category_source" not in result:
            result["event_category_source"] = None
        source_codes = raw_categories.map(event_category_source_code)
        existing_sources = result["event_category_source"]
        result["event_category_source"] = existing_sources.where(
            existing_sources.notna() & existing_sources.astype(str).str.strip().ne(""),
            source_codes,
        )
        result["event_category"] = result["event_category"].map(
            normalize_event_category
        )

    if category_mappings:
        if not any(
            canonical in SOLAR_EVENT_CATEGORY_FIELDS
            for canonical in available_mappings.values()
        ):
            raise ValueError("Map at least one solar FM/GF/U/S duration column.")
        if "event_category_source" not in result:
            result["event_category_source"] = None
        if "event_category" not in result:
            result["event_category"] = None
        if "duration_hrs" not in result:
            result["duration_hrs"] = None
        if "loc_no" not in result:
            result["loc_no"] = None
        if "parent_site" not in result:
            result["parent_site"] = None
        if "sub_asset_id" not in result:
            result["sub_asset_id"] = None
        if "capacity_weighted_hrs" not in result:
            result["capacity_weighted_hrs"] = None
        if "actual_equipment_hrs" not in result:
            result["actual_equipment_hrs"] = None

        banner_location = normalize_solar_location_id(
            solar_banner_location or dataframe.attrs.get("solar_banner_location")
        )
        filename_location = _solar_location_from_filename(source_filename)
        filename_fallback = normalize_solar_location_id(
            _solar_filename_stem(source_filename)
        )

        expanded_rows = []
        for row_index in range(len(dataframe)):
            canonical_row = result.iloc[row_index].to_dict()
            source_row = dataframe.iloc[row_index]
            remarks = canonical_row.get("breakdown_remarks")
            source_durations = {
                source: _solar_category_duration_hours(
                    source_row[source],
                    source,
                    row_index + 1,
                )
                for source, _ in category_mappings
            }
            if (
                sum(source_durations.values()) <= 0
                and is_solar_non_event_remark(
                    remarks,
                    canonical_row.get("weather"),
                )
            ):
                continue

            base_location = (
                normalize_solar_location_id(canonical_row.get("loc_no"))
                or normalize_solar_location_id(canonical_row.get("parent_site"))
                or banner_location
                or filename_location
                or _solar_site_name(source_row)
                or filename_fallback
            )
            fault_remarks = _split_solar_compound_remarks(remarks)
            fault_sub_assets = [
                _solar_sub_asset_from_remarks(fault_remark)
                for fault_remark in fault_remarks
            ]
            fault_duration_weights = _solar_fault_duration_weights(fault_remarks)
            explicit_fault_durations = [
                _solar_explicit_actual_hours(fault_remark)
                for fault_remark in fault_remarks
            ]

            for source, canonical in category_mappings:
                duration = source_durations[source]
                if duration <= 0:
                    continue

                labelled_actual_duration = _solar_labelled_actual_hours(remarks)
                if labelled_actual_duration is not None:
                    actual_duration = labelled_actual_duration
                elif all(
                    fault_duration is not None
                    for fault_duration in explicit_fault_durations
                ):
                    actual_duration = sum(explicit_fault_durations)
                else:
                    actual_duration = duration

                capacity_shares = _allocate_solar_duration(
                    duration,
                    fault_duration_weights,
                )
                actual_shares = _allocate_solar_duration(
                    actual_duration,
                    fault_duration_weights,
                )
                category_code = SOLAR_EVENT_CATEGORY_FIELDS[canonical]
                event_category = normalize_event_category(category_code)
                if category_code == "U" and duration >= 12:
                    event_category = "FORCED_MAJOR"

                for (
                    fault_remark,
                    sub_asset,
                    capacity_hours,
                    actual_hours,
                ) in zip(
                    fault_remarks,
                    fault_sub_assets,
                    capacity_shares,
                    actual_shares,
                ):
                    expanded_row = canonical_row.copy()
                    site_value = canonical_row.get("site")
                    if site_value is None or pd.isna(site_value) or not str(site_value).strip():
                        site_value = _solar_site_name(source_row) or base_location
                    full_sub_asset_id = (
                        f"{base_location}_{sub_asset or 'PLANT'}"
                        if base_location
                        else None
                    )
                    expanded_row["site"] = site_value
                    expanded_row["parent_site"] = base_location
                    expanded_row["sub_asset_id"] = full_sub_asset_id
                    expanded_row["loc_no"] = full_sub_asset_id
                    expanded_row["breakdown_remarks"] = fault_remark
                    expanded_row["event_category"] = event_category
                    expanded_row["event_category_source"] = category_code
                    expanded_row["duration_hrs"] = capacity_hours
                    expanded_row["capacity_weighted_hrs"] = capacity_hours
                    expanded_row["actual_equipment_hrs"] = actual_hours
                    expanded_rows.append(expanded_row)

        result = pd.DataFrame(expanded_rows, columns=result.columns)

    return result, available_mappings


def has_required_breakdown_sources(columns, mappings):
    available_columns = set(columns)
    mapped_fields = {
        mapping.canonical_header
        for mapping in mappings
        if mapping.source_header in available_columns
    }
    required_fields = required_breakdown_fields(mappings)
    if not required_fields.issubset(mapped_fields):
        return False
    if is_solar_category_mapping(mappings):
        return bool(mapped_fields & set(SOLAR_EVENT_CATEGORY_FIELDS))
    return True
