import re
from math import exp, isfinite
import unicodedata
from difflib import SequenceMatcher

import pandas as pd


SOLAR_DAYLIGHT_HOURS = 13.0
SOLAR_DEFAULT_TARIFF_INR = 4.0
SOLAR_DEFAULT_DSM_PENALTY_INR = 1.0
SOLAR_FINANCIAL_EVENT_CATEGORIES = {
    "UNSCHEDULED",
    "FORCED_MAJOR",
}


def _text(value):
    if value is None or pd.isna(value):
        return ""
    return str(value).strip()


def _normalized_key(value):
    return re.sub(r"[^a-z0-9]+", "", _text(value).casefold())


def _row_remark(row):
    for field in ("raw_remark", "breakdown_remarks", "remarks"):
        remark = _text(row.get(field))
        if remark:
            return remark
    return ""


def solar_fault_signature(remark):
    text = unicodedata.normalize("NFKC", _text(remark)).casefold()
    text = re.split(r"\bfrom\b", text, maxsplit=1)[0]
    text = re.sub(r"\b\d{1,2}:\d{2}(?::\d{2})?\b", " ", text)
    text = re.sub(r"\b\d+(?:[.,]\d+)?\b", " ", text)
    words = re.findall(r"[a-z]+", text)
    stop_words = {"a", "and", "at", "by", "due", "from", "in", "on", "the", "to", "was", "with"}
    normalized = set()
    for word in words:
        if word in stop_words:
            continue
        if word in {"failed", "failure", "issue", "outage", "trip", "tripped"}:
            word = "fault"
        elif word in {"boards", "card", "cards"}:
            word = "card"
        normalized.add(word)
    return " ".join(sorted(normalized))


_GRID_FAILURE_RE = re.compile(
    r"\b(?:external grid|grid|feeder|transmission line|utility)\s+"
    r"(?:failure|fault|outage|trip|tripped)\b",
    re.IGNORECASE,
)
_WEATHER_SHUTDOWN_RE = re.compile(
    r"\b(?:weather|rain|storm|thunder|wind)\s+"
    r"(?:shutdown|shutdowns|precaution|precautionary|trip|tripped)\b"
    r"|\bprecautionary shutdown\b",
    re.IGNORECASE,
)


def _solar_downtime_group(row):
    category = _text(row.get("event_category")).upper()
    source = _text(row.get("event_category_source")).upper()
    remark = _row_remark(row)
    if source == "GF":
        return "grid_failure"
    if _GRID_FAILURE_RE.search(remark):
        return "grid_failure"
    if _WEATHER_SHUTDOWN_RE.search(remark):
        return "external_shutdown"
    if source == "S" or category == "SCHEDULED":
        return "scheduled"
    if source == "FM" or category == "FORCED_MAJOR":
        return "forced_major"
    if category == "EXTERNAL_FORCE_MAJEURE" and source != "FM":
        return "external_shutdown"
    return "unscheduled"


def _fault_signature_similarity(first, second):
    if first == second:
        return 1.0
    first_words = set(first.split())
    second_words = set(second.split())
    if not first_words or not second_words:
        return 0.0
    overlap = len(first_words & second_words) / len(first_words | second_words)
    sequence = SequenceMatcher(None, first, second).ratio()
    return max(overlap, sequence)


def _same_solar_outage_condition(existing_rows, row):
    existing_groups = {
        _solar_downtime_group(existing)
        for existing in existing_rows
    }
    new_group = _solar_downtime_group(row)
    if new_group not in existing_groups:
        equipment_groups = {"unscheduled", "forced_major"}
        grid_overlap = (
            new_group == "grid_failure"
            and bool(existing_groups & equipment_groups)
        ) or (
            new_group in equipment_groups
            and "grid_failure" in existing_groups
        )
        if not grid_overlap:
            return False
        row_start = row["_event_start_date"]
        row_end = row["_event_end_date"]
        if not any(
            row_start <= existing["_event_end_date"]
            and row_end >= existing["_event_start_date"]
            for existing in existing_rows
        ):
            return False
        combined_start = min(
            [row_start, *[
                existing["_event_start_date"]
                for existing in existing_rows
            ]]
        )
        combined_end = max(
            [row_end, *[
                existing["_event_end_date"]
                for existing in existing_rows
            ]]
        )
        if (combined_end - combined_start).days < 1:
            return False
    signature = row["_fault_signature"]
    return any(
        _fault_signature_similarity(existing["_fault_signature"], signature) >= 0.6
        or (
            new_group == "grid_failure"
            and _solar_downtime_group(existing) in {"unscheduled", "forced_major"}
        )
        or (
            new_group in {"unscheduled", "forced_major"}
            and _solar_downtime_group(existing) == "grid_failure"
        )
        for existing in existing_rows
    )


def solar_episode_recurrence_key(row):
    asset = _solar_asset(row).casefold()
    code = _text(row.get("rds_code")).casefold()
    signature = _text(row.get("fault_signature")) or solar_fault_signature(
        row.get("breakdown_remarks")
    )
    if not asset or not signature:
        return None
    return (
        asset,
        code or _solar_component(row).casefold(),
        _solar_downtime_group(row),
        signature,
    )


def annotate_solar_episode_counts(episodes):
    if episodes.empty:
        result = episodes.copy()
        result["episode_count"] = pd.Series(dtype=int)
        return result
    rows = episodes.to_dict("records")
    keys = [solar_episode_recurrence_key(row) for row in rows]
    counts = {}
    for key in keys:
        if key is not None:
            counts[key] = counts.get(key, 0) + 1
    result = episodes.copy()
    result["episode_count"] = [
        counts.get(key, 1) if key is not None else 1
        for key in keys
    ]
    return result


def filter_solar_repeated_episodes(episodes):
    result = annotate_solar_episode_counts(episodes)
    return result[result["episode_count"] >= 2].copy()


def filter_solar_reliability_episodes(episodes):
    if episodes.empty:
        return episodes.copy()
    if "reliability_eligible" not in episodes:
        return episodes.copy()
    eligible = episodes["reliability_eligible"].fillna(False).astype(bool)
    return episodes[eligible].copy()


def _hours(value, fallback=0.0):
    parsed = pd.to_numeric(value, errors="coerce")
    if pd.isna(parsed) or not isfinite(float(parsed)) or float(parsed) < 0:
        return fallback
    return float(parsed)


def _make_episode(rows):
    dates = sorted({
        event_date
        for row in rows
        for event_date in pd.date_range(
            row["_event_start_date"],
            row["_event_end_date"],
            freq="D",
        ).date
    })
    daily_capacity = {}
    daily_actual = {}
    for row in rows:
        event_dates = list(pd.date_range(
            row["_event_start_date"],
            row["_event_end_date"],
            freq="D",
        ).date)
        share = 1 / len(event_dates)
        for event_date in event_dates:
            daily_capacity[event_date] = (
                daily_capacity.get(event_date, 0.0)
                + row["_capacity_hours"] * share
            )
            daily_actual[event_date] = (
                daily_actual.get(event_date, 0.0)
                + row["_actual_hours"] * share
            )

    episode = dict(rows[0])
    for private_field in (
        "_event_date",
        "_event_start_date",
        "_event_end_date",
        "_capacity_hours",
        "_actual_hours",
        "_fault_signature",
    ):
        episode.pop(private_field, None)

    episode["start_date"] = dates[0]
    episode["end_date"] = dates[-1]
    episode["gen_date"] = pd.Timestamp(dates[0])
    episode["start_time"] = pd.Timestamp(dates[0])
    episode["end_time"] = pd.Timestamp(dates[-1])
    episode["outage_days"] = len(dates)
    episode["capacity_weighted_hrs"] = sum(daily_capacity.values())
    episode["actual_equipment_hrs"] = sum(daily_actual.values())
    episode["duration_hrs"] = episode["actual_equipment_hrs"]
    episode["daily_capacity_hours"] = [
        {"date": event_date, "hours": daily_capacity[event_date]}
        for event_date in dates
    ]
    episode["daily_actual_hours"] = [
        {"date": event_date, "hours": daily_actual[event_date]}
        for event_date in dates
    ]
    episode["fault_signature"] = rows[0]["_fault_signature"]
    weather_counts = {}
    for row in rows:
        weather = _weather_bucket(row.get("weather_condition"))
        if weather != "Unknown":
            weather_counts[weather] = weather_counts.get(weather, 0) + 1
    if weather_counts:
        episode["weather_condition"] = max(
            weather_counts,
            key=weather_counts.get,
        )
    source_groups = {
        _solar_downtime_group(row)
        for row in rows
    }
    equipment_groups = source_groups - {
        "grid_failure",
        "external_shutdown",
        "scheduled",
    }
    if "forced_major" in equipment_groups:
        source_group = "forced_major"
        episode["event_category"] = "FORCED_MAJOR"
    elif "unscheduled" in equipment_groups:
        source_group = "unscheduled"
        episode["event_category"] = (
            "FORCED_MAJOR"
            if episode["actual_equipment_hrs"] >= 12.0
            else "UNSCHEDULED"
        )
    elif "scheduled" in source_groups:
        source_group = "scheduled"
        episode["event_category"] = "SCHEDULED"
    elif "grid_failure" in source_groups:
        source_group = "grid_failure"
        episode["event_category"] = "EXTERNAL_FORCE_MAJEURE"
    else:
        source_group = "external_shutdown"
        episode["event_category"] = "EXTERNAL_FORCE_MAJEURE"
    if source_group == "grid_failure":
        downtime_source = "Grid Failure"
    elif source_group == "external_shutdown":
        downtime_source = "External Grid / Weather Shutdown"
    elif source_group == "scheduled":
        downtime_source = "Scheduled Maintenance"
    elif source_group == "forced_major" or episode["event_category"] == "FORCED_MAJOR":
        downtime_source = "Forced Major"
    else:
        downtime_source = "Unscheduled Maintenance"
    is_external_shutdown = source_group in {
        "grid_failure",
        "external_shutdown",
    }
    episode["downtime_source"] = downtime_source
    episode["is_external_shutdown"] = is_external_shutdown
    episode["exclude_from_equipment_reliability"] = is_external_shutdown
    episode["reliability_eligible"] = not is_external_shutdown
    return episode


def build_solar_breakdown_episodes(events):
    if events.empty:
        return events.copy()

    rows = []
    for position, (_, source_row) in enumerate(events.iterrows()):
        row = source_row.to_dict()
        fallback_date = pd.to_datetime(row.get("gen_date"), errors="coerce")
        start_date = pd.to_datetime(row.get("start_date"), errors="coerce")
        end_date = pd.to_datetime(row.get("end_date"), errors="coerce")
        if pd.isna(start_date):
            start_date = fallback_date
        if pd.isna(end_date):
            end_date = start_date
        if pd.isna(start_date):
            continue
        start_date = start_date.date()
        end_date = max(start_date, end_date.date())
        signature = solar_fault_signature(_row_remark(row))
        if not signature:
            signature = (
                f"{_solar_downtime_group(row)}-"
                f"{_text(row.get('rds_code')).casefold() or 'unclassified'}"
            )

        capacity = _hours(
            row.get("capacity_weighted_hrs"),
            fallback=_hours(row.get("duration_hrs")),
        )
        actual = _hours(
            row.get("actual_equipment_hrs"),
            fallback=capacity,
        )
        row["_event_date"] = start_date
        row["_event_start_date"] = start_date
        row["_event_end_date"] = end_date
        row["_fault_signature"] = signature
        row["_capacity_hours"] = capacity
        row["_actual_hours"] = actual
        row["sub_asset_id"] = (
            _text(row.get("sub_asset_id"))
            or _text(row.get("loc_no"))
        )
        row["equipment_unit"] = (
            _text(row.get("equipment_unit"))
            or solar_equipment_unit(row)
        )
        rows.append(row)

    if not rows:
        return events.iloc[0:0].copy()

    grouped = {}
    for row in rows:
        key = _text(row.get("sub_asset_id")).casefold()
        if not key:
            key = f"missing-asset-{row['_event_date']}-{len(grouped)}"
        grouped.setdefault(key, []).append(row)

    episodes = []
    for group_rows in grouped.values():
        group_rows.sort(
            key=lambda row: (
                row["_event_start_date"],
                row["_event_end_date"],
            )
        )
        current_groups = []
        for row in group_rows:
            event_start_date = row["_event_start_date"]
            matching_groups = [
                candidate
                for candidate in current_groups
                if (
                    (event_start_date - max(
                        item["_event_end_date"] for item in candidate
                    )).days <= 1
                    and _same_solar_outage_condition(candidate, row)
                )
            ]
            if matching_groups:
                selected_group = max(
                    matching_groups,
                    key=lambda candidate: max(
                        _fault_signature_similarity(
                            item["_fault_signature"],
                            row["_fault_signature"],
                        )
                        for item in candidate
                    ),
                )
                selected_group.append(row)
                for candidate in matching_groups:
                    if candidate is selected_group:
                        continue
                    selected_group.extend(candidate)
                    current_groups.remove(candidate)
                selected_group.sort(
                    key=lambda item: (
                        item["_event_start_date"],
                        item["_event_end_date"],
                    )
                )
            else:
                current_groups.append([row])
        for current in current_groups:
            episodes.append(_make_episode(current))

    result = annotate_solar_episode_counts(pd.DataFrame(episodes))
    return result.sort_values(
        ["gen_date", "sub_asset_id", "rds_code"],
        na_position="last",
    ).reset_index(drop=True)


def _weather_key(value):
    text = re.sub(r"[^a-z]+", " ", _text(value).casefold()).strip()
    if "intermittent" in text:
        return "intermittent irradiation"
    if "cloud" in text or "rain" in text:
        return "cloudy rainy"
    if "good" in text or "clear" in text:
        return "good irradiation"
    return text


def _availability_fraction(value):
    text = _text(value).replace("%", "")
    parsed = pd.to_numeric(text, errors="coerce")
    if pd.isna(parsed):
        return None
    parsed = float(parsed)
    if parsed > 1:
        parsed /= 100
    return parsed if isfinite(parsed) and 0 <= parsed <= 1 else None


def calculate_solar_financial_exposure(
    episodes,
    generation_history,
    tariff_inr=SOLAR_DEFAULT_TARIFF_INR,
    dsm_penalty_inr=SOLAR_DEFAULT_DSM_PENALTY_INR,
):
    result = episodes.copy()
    if result.empty:
        for column in (
            "expected_hourly_kw",
            "estimated_gen_loss_kwh",
            "estimated_gen_loss_mwh",
            "revenue_loss_inr",
            "dsm_grid_penalty_inr",
            "financial_coverage_days",
        ):
            result[column] = pd.Series(dtype=float)
        return result

    history = generation_history.copy()
    if history.empty:
        history = pd.DataFrame(columns=[
            "date",
            "site",
            "location",
            "daily_generation",
            "plant_availability",
            "weather_condition",
        ])
    else:
        missing_columns = {
            "date",
            "daily_generation",
        } - set(history.columns)
        if not ({"site", "location"} & set(history.columns)):
            missing_columns.add("site or location")
        if missing_columns:
            raise ValueError(
                "Solar generation history is missing required columns: "
                + ", ".join(sorted(missing_columns))
            )

    history["_event_date"] = pd.to_datetime(
        history.get("date"),
        errors="coerce",
    ).dt.date
    history["_generation"] = pd.to_numeric(
        history.get("daily_generation"),
        errors="coerce",
    )
    history["_availability"] = history.get(
        "plant_availability",
        pd.Series(index=history.index, dtype=object),
    ).map(_availability_fraction)
    history["_weather"] = history.get(
        "weather_condition",
        pd.Series(index=history.index, dtype=object),
    ).map(_weather_key)

    parent_keys = []
    for _, row in history.iterrows():
        keys = {
            _normalized_key(row.get("site")),
            _normalized_key(row.get("location")),
        } - {""}
        parent_keys.append(keys)

    daily_rows = {}
    baseline_values = {}
    for position, (_, row) in enumerate(history.iterrows()):
        if pd.isna(row["_event_date"]):
            continue
        keys = parent_keys[position]
        for key in keys:
            daily_rows.setdefault((key, row["_event_date"]), []).append(row)
            if (
                row["_availability"] is not None
                and row["_availability"] >= 0.999
                and pd.notna(row["_generation"])
                and row["_generation"] >= 0
                and row["_weather"]
            ):
                baseline_values.setdefault((key, row["_weather"]), []).append(
                    float(row["_generation"])
                )
    baselines = {
        key: sum(values) / len(values)
        for key, values in baseline_values.items()
    }

    expected_hourly_values = []
    loss_kwh_values = []
    loss_mwh_values = []
    revenue_values = []
    penalty_values = []
    coverage_values = []
    for _, episode in result.iterrows():
        parent_value = next(
            (
                value
                for value in (
                    episode.get("parent_site"),
                    episode.get("site"),
                    episode.get("loc_no"),
                )
                if _text(value)
            ),
            "",
        )
        parent_key = _normalized_key(parent_value)
        daily_capacity = episode.get("daily_capacity_hours")
        if not isinstance(daily_capacity, list):
            daily_capacity = [{
                "date": pd.to_datetime(episode.get("gen_date"), errors="coerce"),
                "hours": _hours(episode.get("capacity_weighted_hrs")),
            }]

        estimated_loss = 0.0
        expected_capacity_hours = 0.0
        coverage_days = 0
        missing_baseline = False
        for day in daily_capacity:
            event_date = pd.to_datetime(day.get("date"), errors="coerce")
            if pd.isna(event_date):
                missing_baseline = True
                continue
            event_date = event_date.date()
            matches = daily_rows.get((parent_key, event_date), [])
            if not matches:
                missing_baseline = True
                continue
            generation_row = matches[0]
            baseline = baselines.get((parent_key, generation_row["_weather"]))
            if baseline is None:
                missing_baseline = True
                continue
            capacity_hours = _hours(day.get("hours"))
            expected_hourly = baseline / SOLAR_DAYLIGHT_HOURS
            estimated_loss += capacity_hours * expected_hourly
            expected_capacity_hours += capacity_hours
            coverage_days += 1

        complete_financial_data = (
            coverage_days == len(daily_capacity)
            and not missing_baseline
        )
        estimated_kwh = estimated_loss if complete_financial_data else None
        expected_hourly_kw = (
            estimated_loss / expected_capacity_hours
            if complete_financial_data and expected_capacity_hours > 0
            else None
        )
        category = _text(episode.get("event_category")).upper()
        revenue = (
            estimated_kwh * float(tariff_inr)
            if category in SOLAR_FINANCIAL_EVENT_CATEGORIES
            and estimated_kwh is not None
            else 0.0
            if category not in SOLAR_FINANCIAL_EVENT_CATEGORIES
            else None
        )
        penalty = (
            estimated_kwh * float(dsm_penalty_inr)
            if category == "FORCED_MAJOR" and estimated_kwh is not None
            else 0.0
            if category != "FORCED_MAJOR"
            else None
        )
        expected_hourly_values.append(expected_hourly_kw)
        loss_kwh_values.append(estimated_kwh)
        loss_mwh_values.append(
            estimated_kwh / 1000 if estimated_kwh is not None else None
        )
        revenue_values.append(revenue)
        penalty_values.append(penalty)
        coverage_values.append(coverage_days)

    result["expected_hourly_kw"] = expected_hourly_values
    result["estimated_gen_loss_kwh"] = loss_kwh_values
    result["estimated_gen_loss_mwh"] = loss_mwh_values
    result["revenue_loss_inr"] = revenue_values
    result["dsm_grid_penalty_inr"] = penalty_values
    result["financial_coverage_days"] = coverage_values
    return result


def solar_work_order_recommendation(rds_code, component=""):
    code = _text(rds_code).upper()
    component_text = _text(component).casefold()
    if code == "MSA11" or "igbt" in component_text or "gate driver" in component_text:
        return "Inspect inverter IGBT stack and gate-driver board; confirm spare card availability."
    if code == "MSA13" or "current sensor" in component_text:
        return "Inspect inverter AC/DC current transformers and validate sensor calibration."
    if code == "MSA12" or "dc input" in component_text:
        return "Inspect DC strings, input protection, and inverter DC-voltage/current alarms."
    if code == "MSA10" or "inverter" in component_text:
        return "Inspect inverter trip history, cooling, and power-stage connections."
    if code == "MSB20" or "circuit breaker" in component_text or "vcb" in component_text:
        return "Inspect VCB mechanism, interrupter condition, and protection-trip records."
    if code == "MSB10" or "transformer" in component_text or "isolator" in component_text:
        return "Inspect transformer connections, pad clamps, and HV isolator contacts."
    if code == "MXA10" or "feeder" in component_text or "grid" in component_text:
        return "Audit feeder protection relays and inspect line insulators for repeat O/C or E/F trips."
    if code == "MXA20" or "weather" in component_text:
        return "Review weather shutdown interlocks and verify the site restart checklist."
    return "Review the breakdown history and schedule an engineering inspection."


def build_solar_prescriptions(episodes, predictions):
    prescriptions = []
    eligible_episodes = filter_solar_reliability_episodes(episodes)
    for prediction in predictions:
        asset = _text(prediction.get("asset"))
        rds_code = _text(prediction.get("rds_code"))
        provider = _text(prediction.get("provider"))
        matching = eligible_episodes
        if "loc_no" in matching:
            matching = matching[
                matching["loc_no"].astype(str).str.strip() == asset
            ]
        if "rds_code" in matching:
            matching = matching[
                matching["rds_code"].astype(str).str.strip() == rds_code
            ]
        if "provider" in matching and provider:
            matching = matching[
                matching["provider"].astype(str).str.strip() == provider
            ]
        if matching.empty:
            continue

        latest = matching.sort_values("gen_date").iloc[-1]
        probability = prediction.get("probability")
        probability_score = (
            float(probability) * 50
            if probability is not None and pd.notna(probability)
            else 0.0
        )
        failures_30d = _hours(latest.get("failures_last_30d"))
        failures_90d = _hours(latest.get("failures_last_90d"))
        duration_hours = _hours(latest.get("actual_equipment_hrs"))
        risk_index = min(
            100,
            round(
                probability_score
                + min(20, failures_30d * 10)
                + min(15, failures_90d * 3)
                + min(15, duration_hours / 12 * 15)
            ),
        )
        component = (
            _text(latest.get("standard_component"))
            or _text(latest.get("component"))
            or _text(latest.get("subsystem_name"))
            or _text(latest.get("system_name"))
            or "Unclassified component"
        )
        last_event = pd.to_datetime(latest.get("gen_date"), errors="coerce")
        weather_counts = matching.get(
            "weather_condition",
            pd.Series(dtype=object),
        ).map(_weather_bucket).value_counts()
        weather_trigger = (
            weather_counts.index[0]
            if not weather_counts.empty and weather_counts.index[0] != "Unknown"
            else "Not established"
        )
        event_exposures = []
        exposure_is_available = {
            "revenue_loss_inr",
            "dsm_grid_penalty_inr",
        }.issubset(matching.columns)
        for _, event in matching.iterrows():
            category = _text(event.get("event_category")).upper()
            revenue = _number(event.get("revenue_loss_inr"))
            penalty = _number(event.get("dsm_grid_penalty_inr"))
            if (
                category in SOLAR_FINANCIAL_EVENT_CATEGORIES
                and revenue is None
            ) or (
                category == "FORCED_MAJOR"
                and penalty is None
            ):
                exposure_is_available = False
                break
            event_exposures.append((revenue or 0) + (penalty or 0))
        probability_value = (
            float(probability)
            if probability is not None and pd.notna(probability)
            else None
        )
        exposure_probability = (
            probability_value
            if probability_value is not None
            else risk_index / 100
        )
        predicted_downtime = _number(
            prediction.get("predicted_mttr_hrs")
        )
        if predicted_downtime is None:
            durations = pd.to_numeric(
                matching.get(
                    "actual_equipment_hrs",
                    pd.Series(dtype=float),
                ),
                errors="coerce",
            ).dropna()
            predicted_downtime = (
                float(durations.mean()) if not durations.empty else None
            )
        expected_downtime = (
            predicted_downtime * probability_value
            if predicted_downtime is not None
            and probability_value is not None
            else None
        )
        episode_mwh = pd.to_numeric(
            matching.get(
                "estimated_gen_loss_mwh",
                pd.Series(dtype=float),
            ),
            errors="coerce",
        ).dropna()
        mwh_at_risk = (
            float(episode_mwh.mean()) * probability_value
            if not episode_mwh.empty and probability_value is not None
            else None
        )
        avoidable_loss = (
            sum(event_exposures) / len(event_exposures) * exposure_probability
            if exposure_is_available and event_exposures
            else None
        )
        target_sla = (
            "24 hours"
            if risk_index >= 75
            else "7 days"
            if risk_index >= 50
            else "30 days"
        )
        if risk_index >= 75:
            action_type = "Urgent corrective maintenance"
            recommendation = (
                "Immediate inspection (within 24 hours): "
                + solar_work_order_recommendation(rds_code, component)
            )
        elif risk_index >= 50:
            action_type = "Preventive maintenance"
            recommendation = (
                "Schedule within 7 days: "
                + solar_work_order_recommendation(rds_code, component)
            )
        else:
            action_type = "Routine monitoring"
            recommendation = (
                "Monitor and verify at the next planned visit: "
                + solar_work_order_recommendation(rds_code, component)
            )
        prediction.update({
            "risk_index": risk_index,
            "recommendation": recommendation,
            "action_type": action_type,
            "component": component,
            "actual_equipment_hrs": duration_hours,
            "estimated_downtime_hours": (
                round(expected_downtime, 2)
                if expected_downtime is not None
                else None
            ),
            "mwh_at_risk": (
                round(mwh_at_risk, 3)
                if mwh_at_risk is not None
                else None
            ),
            "failures_last_30d": int(failures_30d),
            "failures_last_90d": int(failures_90d),
            "last_event_date": (
                last_event.date() if pd.notna(last_event) else None
            ),
            "weather_trigger": weather_trigger,
            "avoidable_loss_inr": (
                round(avoidable_loss, 2)
                if avoidable_loss is not None
                else None
            ),
            "target_sla": target_sla,
        })
        prescriptions.append(prediction)
    return prescriptions


def _number(value):
    parsed = pd.to_numeric(value, errors="coerce")
    if pd.isna(parsed) or not isfinite(float(parsed)):
        return None
    return float(parsed)


def _date(value):
    parsed = pd.to_datetime(value, errors="coerce")
    return None if pd.isna(parsed) else parsed.date()


def _solar_asset(row):
    return (
        _text(row.get("sub_asset_id"))
        or _text(row.get("asset_id"))
        or _text(row.get("loc_no"))
        or "Unknown asset"
    )


def solar_equipment_unit(row):
    asset = _solar_asset(row).upper()
    component = " ".join(
        _text(row.get(field)).casefold()
        for field in ("standard_component", "component", "system_name")
    )
    code = _text(row.get("rds_code")).upper()
    if re.search(r"(?<![A-Z0-9])(?:INV|INVERTER)(?:[-_ ]?\d+)?(?![A-Z0-9])", asset):
        return "Inverter"
    if re.search(r"(?<![A-Z0-9])(?:FDR|FEEDER)(?:[-_ ]?\d+)?(?![A-Z0-9])", asset):
        return "Feeder"
    if re.search(r"(?<![A-Z0-9])(?:PTR|TRANSFORMER)(?:[-_ ]?\d+)?(?![A-Z0-9])", asset):
        return "Transformer"
    if "inverter" in component or code.startswith("MSA"):
        return "Inverter"
    if "feeder" in component or "grid" in component or code.startswith("MXA"):
        return "Feeder"
    if "transformer" in component or code.startswith("MSB"):
        return "Transformer"
    return None


def _solar_site_key(row):
    site = (
        _text(row.get("parent_site"))
        or _text(row.get("site"))
        or _solar_asset(row).split("_", 1)[0]
    )
    return re.sub(r"[^a-z0-9]+", "", site.casefold())


def solar_dataset_end_dates(generation_history):
    if (
        not isinstance(generation_history, pd.DataFrame)
        or generation_history.empty
        or "date" not in generation_history
    ):
        return {}
    dates = pd.to_datetime(generation_history["date"], errors="coerce")
    valid_dates = dates.dropna()
    if valid_dates.empty:
        return {}
    end_dates = {"__default__": valid_dates.max().date()}
    if "location" not in generation_history:
        return end_dates

    locations = generation_history["location"]
    for location, event_date in zip(locations, dates):
        if pd.isna(location) or pd.isna(event_date):
            continue
        key = _solar_site_key({"parent_site": location})
        if not key:
            continue
        end_dates[key] = max(
            end_dates.get(key, event_date.date()),
            event_date.date(),
        )
    return end_dates


def solar_dataset_end_date_for(dataset_end_dates, site=None):
    if not isinstance(dataset_end_dates, dict):
        return _date(dataset_end_dates)
    site_key = _normalized_key(site)
    return (
        dataset_end_dates.get(site_key)
        or dataset_end_dates.get("__default__")
    )


def _solar_component(row):
    return (
        _text(row.get("standard_component"))
        or _text(row.get("component"))
        or _text(row.get("rds_code"))
        or "Unclassified"
    )


def _weather_bucket(value):
    weather = _weather_key(value)
    if weather == "good irradiation":
        return "Good Irradiation"
    if weather == "intermittent irradiation":
        return "Intermittent Irradiation"
    if weather == "cloudy rainy":
        return "Cloudy / Rainy"
    return "Unknown"


def _rds_system(code):
    code = _text(code).upper()
    if code.startswith("MSA"):
        return "MSA Inverter"
    if code.startswith("MSB"):
        return "MSB Substation / Transformer"
    if code.startswith("MXA"):
        return "MXA Grid / Feeder"
    return "Other / Unclassified"


def _event_date(row):
    return (
        _date(row.get("start_date"))
        or _date(row.get("gen_date"))
        or _date(row.get("date"))
    )


def _loss_mwh(row):
    value = _number(row.get("estimated_gen_loss_mwh"))
    if value is not None:
        return value
    value = _number(row.get("estimated_gen_loss_kwh"))
    return value / 1000 if value is not None else None


def _records(dataframe):
    if not isinstance(dataframe, pd.DataFrame) or dataframe.empty:
        return []
    return dataframe.to_dict("records")


def build_solar_breakdown_visualizations(episodes):
    weather_labels = [
        "Good Irradiation",
        "Intermittent Irradiation",
        "Cloudy / Rainy",
        "Unknown",
    ]
    system_labels = [
        "MSA Inverter",
        "MSB Substation / Transformer",
        "MXA Grid / Feeder",
        "Other / Unclassified",
    ]
    matrix = {
        (weather, system): {"fault_count": 0, "lost_mwh": 0.0}
        for weather in weather_labels
        for system in system_labels
    }
    component_groups = {}
    timeline = []
    for row in _records(episodes):
        weather = _weather_bucket(row.get("weather_condition"))
        system = _rds_system(row.get("rds_code"))
        group = matrix[(weather, system)]
        group["fault_count"] += 1
        loss_mwh = _loss_mwh(row)
        if loss_mwh is not None:
            group["lost_mwh"] += loss_mwh

        asset = _solar_asset(row)
        component = _solar_component(row)
        key = (asset, component, _text(row.get("rds_code")))
        component_group = component_groups.setdefault(key, {
            "asset": asset,
            "component": component,
            "rds_code": _text(row.get("rds_code")),
            "episodes": 0,
            "lost_mwh": 0.0,
            "equipment_downtime_hrs": 0.0,
        })
        component_group["episodes"] += 1
        component_group["lost_mwh"] += loss_mwh or 0
        component_group["equipment_downtime_hrs"] += (
            _number(row.get("actual_equipment_hrs")) or 0
        )

        start = _event_date(row)
        end = _date(row.get("end_date")) or start
        if start is not None:
            end = max(start, end or start)
            timeline.append({
                "asset": asset,
                "label": f"{asset} - {component}",
                "rds_code": _text(row.get("rds_code")),
                "event_category": (
                    _text(row.get("event_category")).upper()
                    or "UNSCHEDULED"
                ),
                "start_date": start.isoformat(),
                "end_date": end.isoformat(),
            })

    systems = []
    for system in system_labels:
        systems.append({
            "label": system,
            "fault_counts": [
                matrix[(weather, system)]["fault_count"]
                for weather in weather_labels
            ],
            "lost_mwh": [
                round(matrix[(weather, system)]["lost_mwh"], 4)
                for weather in weather_labels
            ],
        })
    pareto = sorted(
        component_groups.values(),
        key=lambda item: (
            -item["lost_mwh"],
            -item["equipment_downtime_hrs"],
            item["asset"].casefold(),
        ),
    )
    for item in pareto:
        item["lost_mwh"] = round(item["lost_mwh"], 4)
        item["equipment_downtime_hrs"] = round(
            item["equipment_downtime_hrs"],
            2,
        )
        item["label"] = f'{item["asset"]} - {item["component"]}'
    timeline.sort(key=lambda item: (item["start_date"], item["asset"]))
    return {
        "weather_fault_matrix": {
            "labels": weather_labels,
            "systems": systems,
        },
        "component_pareto": pareto,
        "outage_timeline": timeline,
    }


def _remark_start_minutes(row):
    for field in ("start_time", "breakdown_start", "start_datetime"):
        parsed = pd.to_datetime(row.get(field), errors="coerce")
        if pd.notna(parsed) and (parsed.hour or parsed.minute):
            return parsed.hour * 60 + parsed.minute
    remark = _row_remark(row)
    match = re.search(
        r"\bfrom\s+(\d{1,2})(?::(\d{2})|(\d{2}))?\s*(?:hrs?|hours?)?\b",
        remark,
        flags=re.IGNORECASE,
    )
    if not match:
        return None
    hour = int(match.group(1))
    minute = int(match.group(2) or match.group(3) or 0)
    if match.group(2) is None and match.group(3):
        packed = match.group(1) + match.group(3)
        if len(packed) == 3:
            hour, minute = int(packed[0]), int(packed[1:])
        elif len(packed) == 4:
            hour, minute = int(packed[:2]), int(packed[2:])
    if hour > 23 or minute > 59:
        return None
    return hour * 60 + minute


def build_solar_recurrence_visualizations(
    events,
    episodes,
    dataset_end_date=None,
):
    event_rows = _records(events)
    recurrence_episodes = filter_solar_repeated_episodes(
        filter_solar_reliability_episodes(episodes)
    )
    episode_rows = _records(recurrence_episodes)

    site_dates = {}
    all_dates = []
    for row in [*event_rows, *episode_rows]:
        event_date = _event_date(row)
        if event_date is not None:
            all_dates.append(event_date)
            site_dates.setdefault(_solar_site_key(row), []).append(event_date)
    fallback_date = max(all_dates) if all_dates else None

    def reference_date_for(row):
        if isinstance(dataset_end_date, dict):
            date_value = _date(
                dataset_end_date.get(_solar_site_key(row))
                or dataset_end_date.get("__default__")
            )
        else:
            date_value = _date(dataset_end_date)
        if date_value is not None:
            return date_value
        matching_dates = site_dates.get(_solar_site_key(row), [])
        return max(matching_dates) if matching_dates else fallback_date

    recurring_keys = {
        solar_episode_recurrence_key(row)
        for row in episode_rows
    }
    grouped = {}
    for row in episode_rows:
        asset = _solar_asset(row)
        code = _text(row.get("rds_code"))
        component = _solar_component(row)
        key = (
            asset,
            code,
            component,
            _text(row.get("fault_signature")),
            _text(row.get("downtime_source")),
        )
        group = grouped.setdefault(key, [])
        group.append(row)

    bubble_points = []
    recurrence_table = []
    for (asset, code, component, fault_signature, downtime_source), rows in grouped.items():
        reference_date = reference_date_for(rows[0])
        dates = sorted({
            _event_date(row)
            for row in rows
            if _event_date(row) is not None
        })
        intervals = [
            (later - earlier).days
            for earlier, later in zip(dates, dates[1:])
            if (later - earlier).days > 0
        ]
        mtbf = sum(intervals) / len(intervals) if intervals else None
        rolling_counts = {}
        for window_days in (30, 90, 365):
            cutoff = (
                reference_date - pd.Timedelta(days=window_days - 1)
                if reference_date is not None
                else None
            )
            rolling_counts[window_days] = sum(
                1
                for row in rows
                if cutoff is not None
                and _event_date(row) is not None
                and _event_date(row) >= cutoff
                and _event_date(row) <= reference_date
            )
        recent_count = rolling_counts[90]
        weather_counts = {}
        equipment_hours = []
        lost_mwh = 0.0
        for row in rows:
            weather = _weather_bucket(row.get("weather_condition"))
            weather_counts[weather] = weather_counts.get(weather, 0) + 1
            actual_hours = _number(row.get("actual_equipment_hrs"))
            if actual_hours is not None:
                equipment_hours.append(actual_hours)
            lost_mwh += _loss_mwh(row) or 0
        dominant_weather = (
            max(weather_counts, key=weather_counts.get)
            if weather_counts
            else "Unknown"
        )
        weather_class = (
            "rainy"
            if dominant_weather == "Cloudy / Rainy"
            else "dry"
            if dominant_weather in {
                "Good Irradiation",
                "Intermittent Irradiation",
            }
            else "unknown"
        )
        bubble_points.append({
            "asset": asset,
            "rds_code": code,
            "component": component,
            "fault_condition": fault_signature,
            "downtime_source": downtime_source,
            "episode_count": len(rows),
            "dataset_end_date": (
                reference_date.isoformat()
                if reference_date is not None
                else None
            ),
            "mtbf_days": round(mtbf, 2) if mtbf is not None else None,
            "failures_90d": recent_count,
            "lost_mwh": round(lost_mwh, 4),
            "weather": dominant_weather,
            "weather_class": weather_class,
        })
        if any(
            (_number(row.get("outage_days")) or 0) > 1
            for row in rows
        ):
            pattern = "Repeat fault with extended outage"
        elif weather_class == "rainy":
            pattern = "Weather-associated repeat trips"
        else:
            pattern = "Intermittent repeat fault"
        recurrence_table.append({
            "asset": asset,
            "rds_code": code,
            "component": component,
            "fault_condition": fault_signature,
            "downtime_source": downtime_source,
            "is_external_shutdown": any(
                bool(row.get("is_external_shutdown"))
                for row in rows
            ),
            "episode_count": len(rows),
            "repeat_count": len(rows),
            "failures_last_30d": rolling_counts[30],
            "failures_last_90d": rolling_counts[90],
            "failures_last_365d": rolling_counts[365],
            "avg_mttr_hrs": (
                round(sum(equipment_hours) / len(equipment_hours), 2)
                if equipment_hours
                else None
            ),
            "dominant_weather": dominant_weather,
            "failure_pattern": pattern,
        })

    recurrence_table.sort(
        key=lambda item: (
            -item["repeat_count"],
            item["asset"].casefold(),
        )
    )
    daylight_labels = [
        f"{hour:02d}:{minute:02d}"
        for hour in range(6, 19)
        for minute in (0, 30)
    ]
    daylight_counts = [0] * len(daylight_labels)
    for row in event_rows:
        if solar_episode_recurrence_key(row) not in recurring_keys:
            continue
        minute_of_day = _remark_start_minutes(row)
        if minute_of_day is None or not 360 <= minute_of_day < 1140:
            continue
        index = (minute_of_day - 360) // 30
        daylight_counts[index] += 1
    return {
        "bubble_matrix": bubble_points,
        "daylight_trip_histogram": {
            "labels": daylight_labels,
            "counts": daylight_counts,
            "colors": [
                "#45a4e8"
                if 360 <= 360 + index * 30 < 510
                else "#f0a43c"
                if 660 <= 360 + index * 30 < 840
                else "#8570d1"
                if 960 <= 360 + index * 30 < 1110
                else "#8a9aa8"
                for index in range(len(daylight_labels))
            ],
        },
        "recurrence_table": recurrence_table,
    }


def _failure_probability(prediction, matching_events):
    probability = _number(prediction.get("probability"))
    if probability is not None:
        return min(1.0, max(0.0, probability)), "Predictive model"
    failures = _number(prediction.get("failures_last_90d"))
    if failures is None:
        failures = float(len(matching_events))
    return 1 - exp(-max(0.0, failures) / 3), (
        "90-day event-rate estimate"
    )


def build_solar_predictive_visualizations(episodes, predictions):
    episode_rows = _records(
        filter_solar_reliability_episodes(episodes)
    )
    prediction_rows = predictions or []
    health_cards = []
    weather_counts = {"dry": 0, "rainy": 0}
    for row in episode_rows:
        bucket = _weather_bucket(row.get("weather_condition"))
        if bucket in {"Good Irradiation", "Intermittent Irradiation"}:
            weather_counts["dry"] += 1
        elif bucket == "Cloudy / Rainy":
            weather_counts["rainy"] += 1

    scenario_datasets = [
        {"label": "Clear / High Irradiation", "probabilities": []},
        {"label": "Rainy / Monsoon", "probabilities": []},
    ]
    driver_metrics = {
        "Rolling 90D Repeat Trips": {"value": 0.0, "unit": "trips", "score": 0},
        "Rainy-Day Fault Ratio": {"value": 0.0, "unit": "%", "score": 0},
        "Previous Episode MTTR": {"value": 0.0, "unit": "hrs", "score": 0},
    }
    replacement_dates = [
        _date(row.get("last_replacement_date"))
        for row in episode_rows
        if _date(row.get("last_replacement_date")) is not None
    ]
    if episode_rows:
        rainy_ratio = 100 * weather_counts["rainy"] / len(episode_rows)
        mean_mttr_values = [
            _number(row.get("actual_equipment_hrs"))
            for row in episode_rows
        ]
        mean_mttr_values = [value for value in mean_mttr_values if value is not None]
        mean_mttr = (
            sum(mean_mttr_values) / len(mean_mttr_values)
            if mean_mttr_values
            else 0.0
        )
        driver_metrics["Rainy-Day Fault Ratio"].update({
            "value": round(rainy_ratio, 1),
            "score": round(rainy_ratio),
        })
        driver_metrics["Previous Episode MTTR"].update({
            "value": round(mean_mttr, 1),
            "score": min(100, round(mean_mttr / 24 * 100)),
        })
    if replacement_dates:
        latest_event = max(
            (
                _event_date(row)
                for row in episode_rows
                if _event_date(row) is not None
            ),
            default=max(replacement_dates),
        )
        days_since_replacement = max(
            0,
            (latest_event - max(replacement_dates)).days,
        )
        driver_metrics["Days Since Last Component Replacement"] = {
            "value": days_since_replacement,
            "unit": "days",
            "score": min(100, round(days_since_replacement / 365 * 100)),
        }

    for prediction in prediction_rows:
        asset = _text(prediction.get("asset"))
        code = _text(prediction.get("rds_code"))
        matching = [
            row for row in episode_rows
            if _solar_asset(row) == asset
            and _text(row.get("rds_code")) == code
        ]
        probability, source = _failure_probability(prediction, matching)
        failures_90d = _number(prediction.get("failures_last_90d"))
        if failures_90d is None:
            failures_90d = len(matching)
        driver_metrics["Rolling 90D Repeat Trips"]["value"] = max(
            driver_metrics["Rolling 90D Repeat Trips"]["value"],
            failures_90d,
        )
        local_weather_counts = {"dry": 0, "rainy": 0}
        for row in matching:
            bucket = _weather_bucket(row.get("weather_condition"))
            if bucket in {"Good Irradiation", "Intermittent Irradiation"}:
                local_weather_counts["dry"] += 1
            elif bucket == "Cloudy / Rainy":
                local_weather_counts["rainy"] += 1
        local_total = sum(local_weather_counts.values())
        fleet_total = sum(weather_counts.values())
        for index, weather_class in enumerate(("dry", "rainy")):
            if local_total and fleet_total:
                local_share = (
                    local_weather_counts[weather_class] + 1
                ) / (local_total + 2)
                fleet_share = (
                    weather_counts[weather_class] + 1
                ) / (fleet_total + 2)
                sensitivity = min(5.0, max(0.2, local_share / fleet_share))
            else:
                sensitivity = 1.0
            scenario_probability = 1 - (1 - probability) ** sensitivity
            scenario_datasets[index]["probabilities"].append(
                round(scenario_probability * 100, 2)
            )
        component_name = _text(prediction.get("component"))
        if not component_name or component_name.casefold() == "unclassified component":
            component_name = next(
                (
                    name
                    for row in matching
                    for name in (_solar_component(row),)
                    if name.casefold() not in {
                        code.casefold(),
                        "unmapped remark",
                        "unclassified",
                    }
                ),
                "Unclassified component",
            )
        health_cards.append({
            "asset": asset or "Unknown asset",
            "rds_code": code,
            "component": component_name,
            "health_score": round((1 - probability) * 100, 1),
            "failure_prob_30d": round(probability * 100, 1),
            "probability_source": source,
        })

    rolling_trips = driver_metrics["Rolling 90D Repeat Trips"]["value"]
    driver_metrics["Rolling 90D Repeat Trips"]["value"] = int(rolling_trips)
    driver_metrics["Rolling 90D Repeat Trips"]["score"] = min(
        100,
        round(rolling_trips / 5 * 100),
    )
    driver_labels = list(driver_metrics)
    driver_data = [
        {
            "label": label,
            "score": driver_metrics[label]["score"],
            "display_value": (
                f'{driver_metrics[label]["value"]} '
                f'{driver_metrics[label]["unit"]}'
            ),
        }
        for label in driver_labels
    ]
    driver_data.sort(key=lambda item: -item["score"])
    return {
        "health_cards": health_cards,
        "weather_hazard_comparison": {
            "labels": [card["asset"] for card in health_cards],
            "datasets": scenario_datasets,
            "basis": (
                "Historical fault-share sensitivity. These scenario values "
                "are comparative estimates, not exposure-normalized hazards."
            ),
        },
        "risk_drivers": driver_data,
        "risk_driver_basis": (
            "Historical indicators normalized to 0-100 for display; "
            "not model feature attribution."
        ),
    }


def build_solar_prescriptive_visualizations(episodes, work_orders):
    rows = _records(episodes)
    action_queue = []
    exposure_chart = []
    workload_by_site = {}
    for work_order in work_orders or []:
        avoidable_loss = _number(work_order.get("avoidable_loss_inr"))
        estimated_downtime = _number(
            work_order.get("estimated_downtime_hours")
        )
        mwh_at_risk = _number(work_order.get("mwh_at_risk"))
        site = _text(work_order.get("site")) or "Unknown site"
        action_type = (
            _text(work_order.get("action_type"))
            or "Manual engineering review"
        )
        action = {
            "asset": _text(work_order.get("asset")) or "Unknown asset",
            "site": site,
            "rds_code": _text(work_order.get("rds_code")) or "Unclassified",
            "component": _text(work_order.get("component")) or "Unclassified",
            "weather_trigger": (
                _text(work_order.get("weather_trigger"))
                or "Not established"
            ),
            "recommendation": _text(work_order.get("recommendation")),
            "action_type": action_type,
            "risk_index": _number(work_order.get("risk_index")) or 0,
            "avoidable_loss_inr": avoidable_loss,
            "estimated_downtime_hours": estimated_downtime,
            "mwh_at_risk": mwh_at_risk,
            "target_sla": _text(work_order.get("target_sla")) or "30 days",
        }
        action_queue.append(action)
        workload_by_site.setdefault(site, {})
        workload_by_site[site][action_type] = (
            workload_by_site[site].get(action_type, 0) + 1
        )
        exposure_chart.append({
            "label": action["asset"],
            "avoidable_loss_inr": action["avoidable_loss_inr"],
            "risk_index": action["risk_index"],
        })
    action_queue.sort(
        key=lambda item: (
            -item["risk_index"],
            -(item["avoidable_loss_inr"] or 0),
        )
    )
    exposure_chart.sort(
        key=lambda item: -(item["avoidable_loss_inr"] or 0)
    )
    workload_labels = sorted(workload_by_site, key=str.casefold)
    action_types = sorted(
        {
            action_type
            for counts in workload_by_site.values()
            for action_type in counts
        },
        key=str.casefold,
    )

    bottleneck_groups = {}
    for row in rows:
        if (
            _text(row.get("event_category")).upper() != "FORCED_MAJOR"
            or (_number(row.get("outage_days")) or 0) <= 1
        ):
            continue
        code = _text(row.get("rds_code"))
        component = _solar_component(row)
        key = (code, component)
        item = bottleneck_groups.setdefault(key, {
            "rds_code": code or "Unclassified",
            "component": component,
            "outage_count": 0,
            "maximum_outage_days": 0,
        })
        item["outage_count"] += 1
        item["maximum_outage_days"] = max(
            item["maximum_outage_days"],
            int(_number(row.get("outage_days")) or 0),
        )
    bottlenecks = sorted(
        bottleneck_groups.values(),
        key=lambda item: (
            -item["maximum_outage_days"],
            -item["outage_count"],
        ),
    )
    for item in bottlenecks:
        item["safety_stock_recommendation"] = (
            "Verify supplier lead time; hold at least one critical spare "
            "or a documented equivalent."
        )
    playbooks = [
        {
            "title": "Pre-Monsoon / Rainy Window",
            "actions": [
                "Megger-test feeder and 33 kV isolator insulation.",
                "Inspect VCB condition, protection trips, and wildlife guards.",
                "Check drainage, sealing, and moisture ingress at junctions.",
            ],
        },
        {
            "title": "Peak Irradiation",
            "actions": [
                "Service inverter cooling fans and heatsinks.",
                "Inspect IGBT gate-drive boards and thermal alarms.",
                "Audit DC string balance and current-sensor calibration.",
            ],
        },
    ]
    return {
        "action_queue": action_queue,
        "spare_bottlenecks": bottlenecks,
        "seasonal_playbooks": playbooks,
        "preventive_exposure": exposure_chart,
        "workload_by_site": {
            "labels": workload_labels,
            "datasets": [
                {
                    "label": action_type,
                    "data": [
                        workload_by_site[site].get(action_type, 0)
                        for site in workload_labels
                    ],
                }
                for action_type in action_types
            ],
        },
    }


def build_solar_visualization_context(
    events,
    episodes,
    predictions=None,
    work_orders=None,
    dataset_end_date=None,
):
    return {
        "breakdown": build_solar_breakdown_visualizations(episodes),
        "recurrence": build_solar_recurrence_visualizations(
            events,
            episodes,
            dataset_end_date=dataset_end_date,
        ),
        "predictive": build_solar_predictive_visualizations(
            episodes,
            predictions or [],
        ),
        "prescriptive": build_solar_prescriptive_visualizations(
            episodes,
            work_orders or [],
        ),
    }


def summarize_solar_episodes(episodes):
    if episodes.empty:
        return {
            "kpis": {
                "episodes": 0,
                "outage_days": 0,
                "sub_assets": 0,
                "capacity_weighted_hrs": 0.0,
                "actual_equipment_hrs": 0.0,
                "estimated_gen_loss_kwh": None,
                "estimated_gen_loss_mwh": None,
                "revenue_loss_inr": None,
                "dsm_grid_penalty_inr": None,
                "net_billable_exposure_inr": None,
            },
            "component_pareto": [],
        }

    def numeric_total(column):
        if column not in episodes:
            return None
        values = pd.to_numeric(episodes[column], errors="coerce").dropna()
        return float(values.sum()) if not values.empty else None

    def distinct_count(column):
        if column not in episodes:
            return 0
        return int(
            episodes[column].dropna().astype(str).str.strip().replace("", pd.NA).nunique()
        )

    component_field = (
        "standard_component"
        if "standard_component" in episodes
        else "rds_code"
    )
    work = episodes.copy()
    if component_field not in work:
        work[component_field] = "Unclassified"
    work[component_field] = (
        work[component_field].fillna(work.get("rds_code", "Unclassified"))
    )
    pareto = []
    for component, group in work.groupby(component_field, dropna=False):
        pareto.append({
            "component": _text(component) or "Unclassified",
            "rds_code": _text(group.iloc[0].get("rds_code")),
            "episodes": int(len(group)),
            "outage_days": int(
                pd.to_numeric(group.get("outage_days"), errors="coerce")
                .fillna(0)
                .sum()
            ),
            "capacity_weighted_hrs": float(
                pd.to_numeric(
                    group.get("capacity_weighted_hrs"),
                    errors="coerce",
                ).fillna(0).sum()
            ),
            "actual_equipment_hrs": float(
                pd.to_numeric(
                    group.get("actual_equipment_hrs"),
                    errors="coerce",
                ).fillna(0).sum()
            ),
            "estimated_gen_loss_kwh": numeric_total_from(
                group,
                "estimated_gen_loss_kwh",
            ),
            "revenue_loss_inr": numeric_total_from(group, "revenue_loss_inr"),
            "dsm_grid_penalty_inr": numeric_total_from(
                group,
                "dsm_grid_penalty_inr",
            ),
        })
    pareto.sort(
        key=lambda item: (
            -(item["estimated_gen_loss_kwh"] or 0),
            -item["episodes"],
            item["component"].casefold(),
        )
    )

    net_exposure = None
    revenue_values = pd.to_numeric(
        episodes.get("revenue_loss_inr", pd.Series(index=episodes.index)),
        errors="coerce",
    )
    penalty_values = pd.to_numeric(
        episodes.get("dsm_grid_penalty_inr", pd.Series(index=episodes.index)),
        errors="coerce",
    )
    categories = episodes.get(
        "event_category",
        pd.Series(index=episodes.index, dtype=object),
    ).fillna("").astype(str).str.upper()
    billable_events = categories.isin(SOLAR_FINANCIAL_EVENT_CATEGORIES)
    forced_events = categories.eq("FORCED_MAJOR")
    exposure_is_complete = (
        (not billable_events.any() or revenue_values[billable_events].notna().all())
        and (not forced_events.any() or penalty_values[forced_events].notna().all())
    )
    if exposure_is_complete and {
        "revenue_loss_inr",
        "dsm_grid_penalty_inr",
    }.issubset(episodes.columns):
        net_exposure = float(revenue_values.fillna(0).sum() + penalty_values.fillna(0).sum())

    return {
        "kpis": {
            "episodes": int(len(episodes)),
            "outage_days": int(
                pd.to_numeric(episodes.get("outage_days"), errors="coerce")
                .fillna(0)
                .sum()
            ),
            "sub_assets": distinct_count("sub_asset_id"),
            "capacity_weighted_hrs": numeric_total("capacity_weighted_hrs"),
            "actual_equipment_hrs": numeric_total("actual_equipment_hrs"),
            "estimated_gen_loss_kwh": numeric_total("estimated_gen_loss_kwh"),
            "estimated_gen_loss_mwh": numeric_total("estimated_gen_loss_mwh"),
            "revenue_loss_inr": numeric_total("revenue_loss_inr"),
            "dsm_grid_penalty_inr": numeric_total("dsm_grid_penalty_inr"),
            "net_billable_exposure_inr": net_exposure,
        },
        "component_pareto": pareto,
    }


def numeric_total_from(dataframe, column):
    if column not in dataframe:
        return None
    values = pd.to_numeric(dataframe[column], errors="coerce").dropna()
    return float(values.sum()) if not values.empty else None
