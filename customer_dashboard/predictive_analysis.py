import calendar
import math
import os
import re
from bisect import bisect_left
from collections import defaultdict
from datetime import date, time

import numpy as np
import pandas as pd


CLASSIFIER_MINIMUM_SAMPLES = 10
REGRESSOR_MINIMUM_SAMPLES = 5
FORECAST_HORIZON_DAYS = 30
HIGH_RISK_THRESHOLD = 0.7
MEDIUM_RISK_THRESHOLD = 0.4
MAX_TRAINING_ROWS = 30000
_TIME_ONLY_RE = re.compile(r"\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?")

REGRESSION_TARGETS = {
    "next_tbf_days": {
        "label": "Expected time to next failure",
        "unit": "days",
    },
    "predicted_mttr_hrs": {
        "label": "Expected repair downtime",
        "unit": "hours",
    },
}


def _text_identifier(value):
    if value is None or pd.isna(value):
        return ""
    return str(value).strip()


def _component_display_name(*values):
    unavailable_names = {
        "uncategorized",
        "uncategorised",
        "unknown",
        "unmapped",
        "unmapped remark",
        "unclassified",
    }
    for value in values:
        name = _text_identifier(value)
        if name and name.casefold() not in unavailable_names:
            return name
    return "Unclassified component"


def _event_datetime(value, fallback_date=None):
    if value is None or pd.isna(value):
        return None
    time_string = isinstance(value, str) and re.fullmatch(
        r"\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?",
        value.strip(),
    )
    if isinstance(value, time) or time_string:
        event_date = _event_datetime(fallback_date)
        if event_date is None:
            return None
        time_value = (
            value.isoformat()
            if isinstance(value, time)
            else value.strip()
        )
        parsed_time = pd.to_datetime(
            f"1970-01-01 {time_value}",
            errors="coerce",
            utc=True,
        )
        if pd.isna(parsed_time):
            return None
        return event_date.normalize() + (
            parsed_time - pd.Timestamp("1970-01-01", tz="UTC")
        )
    parsed = pd.to_datetime(value, errors="coerce", utc=True)
    return None if pd.isna(parsed) else parsed


def _nonnegative_number(value):
    parsed = pd.to_numeric(value, errors="coerce")
    if pd.isna(parsed) or not math.isfinite(float(parsed)) or float(parsed) < 0:
        return None
    return float(parsed)


def _event_features(event, group, offset, ordered_starts):
    start = event["start"]
    preceding_events = group[:offset]
    prior_end = preceding_events[-1]["end"] if preceding_events else None
    tbf_days = (
        (start - prior_end).total_seconds() / 86400
        if prior_end is not None
        else None
    )
    month = start.month
    first_30d = bisect_left(
        ordered_starts,
        start - pd.Timedelta(days=30),
        0,
        offset + 1,
    )
    first_90d = bisect_left(
        ordered_starts,
        start - pd.Timedelta(days=90),
        0,
        offset + 1,
    )
    return {
        "rds_code": event["rds_code"],
        "tbf_days": tbf_days,
        "failures_last_30d": offset + 1 - first_30d,
        "failures_last_90d": offset + 1 - first_90d,
        "month_sin": math.sin(2 * math.pi * month / 12),
        "month_cos": math.cos(2 * math.pi * month / 12),
        "is_monsoon_month": int(month in (6, 7, 8, 9)),
    }


def _parse_datetime_series(values, fallback_dates=None):
    """Parse a column of dates/datetimes/time-only strings in one batched pass."""
    n = len(values)
    result = [None] * n
    unique_to_parsed = {}
    str_raws = []
    str_texts = []
    time_only_positions = []

    for i, val in enumerate(values):
        if val is None:
            continue
        if isinstance(val, float) and math.isnan(val):
            continue
        try:
            if pd.isna(val):
                continue
        except (TypeError, ValueError):
            pass

        if isinstance(val, time):
            time_only_positions.append((i, val.isoformat()))
            continue
        if isinstance(val, str):
            stripped = val.strip()
            if not stripped:
                continue
            if _TIME_ONLY_RE.fullmatch(stripped):
                time_only_positions.append((i, stripped))
                continue
            if stripped in unique_to_parsed:
                result[i] = unique_to_parsed[stripped]
            else:
                str_raws.append((i, stripped))
                str_texts.append(stripped)
            continue
        if isinstance(val, pd.Timestamp):
            ts = val.tz_localize("UTC") if val.tzinfo is None else val.tz_convert("UTC")
            result[i] = ts
            continue
        try:
            parsed = unique_to_parsed.get(val)
            if parsed is None and val not in unique_to_parsed:
                p = pd.to_datetime(val, errors="coerce", utc=True)
                parsed = None if pd.isna(p) else p
                unique_to_parsed[val] = parsed
            result[i] = parsed
        except (TypeError, ValueError):
            p = pd.to_datetime(val, errors="coerce", utc=True)
            result[i] = None if pd.isna(p) else p

    if str_texts:
        deduped = list(dict.fromkeys(str_texts))
        try:
            parsed_arr = pd.to_datetime(deduped, errors="coerce", format="mixed", utc=True)
        except (TypeError, ValueError):
            parsed_arr = pd.to_datetime(deduped, errors="coerce", utc=True)
        for text, ts in zip(deduped, parsed_arr):
            unique_to_parsed[text] = None if pd.isna(ts) else ts
        for i, text in str_raws:
            result[i] = unique_to_parsed[text]

    if time_only_positions and fallback_dates is not None:
        time_offsets = {}
        unique_times = list(dict.fromkeys(t for _, t in time_only_positions))
        parsed_times = pd.to_datetime(
            [f"1970-01-01 {t}" for t in unique_times],
            errors="coerce",
            format="mixed",
            utc=True,
        )
        epoch = pd.Timestamp("1970-01-01", tz="UTC")
        for t, pt in zip(unique_times, parsed_times):
            time_offsets[t] = None if pd.isna(pt) else (pt - epoch)
        for i, t in time_only_positions:
            fb = fallback_dates[i]
            offset = time_offsets.get(t)
            if fb is not None and offset is not None:
                result[i] = fb.normalize() + offset

    return result


def build_predictive_training_data(events):
    """Create chronological labels, regression targets, and current component states."""
    if events is None or events.empty:
        return {
            "classifier_rows": [],
            "regression_rows": [],
            "current_states": [],
        }

    data = events
    if "loc_no" not in data and "asset_id" in data:
        data = data.copy()
        data["loc_no"] = data["asset_id"]
    if "rds_code" not in data:
        return {
            "classifier_rows": [],
            "regression_rows": [],
            "current_states": [],
        }

    n_rows = len(data)
    gen_dates = (
        _parse_datetime_series(data["gen_date"].tolist())
        if "gen_date" in data
        else [None] * n_rows
    )
    starts = (
        _parse_datetime_series(data["start_time"].tolist(), fallback_dates=gen_dates)
        if "start_time" in data
        else [None] * n_rows
    )
    ends = (
        _parse_datetime_series(data["end_time"].tolist(), fallback_dates=gen_dates)
        if "end_time" in data
        else [None] * n_rows
    )
    dur_col = (
        "duration_hours"
        if "duration_hours" in data
        else ("duration_hrs" if "duration_hrs" in data else None)
    )
    if dur_col is not None:
        dur_num = pd.to_numeric(data[dur_col], errors="coerce").tolist()
        durations = [
            float(v) if (v is not None and not math.isnan(v) and math.isfinite(v) and v >= 0) else None
            for v in dur_num
        ]
    else:
        durations = [None] * n_rows

    providers = data["provider"].tolist() if "provider" in data else [None] * n_rows
    assets = data["loc_no"].tolist() if "loc_no" in data else [None] * n_rows
    rds_codes = data["rds_code"].tolist()
    sites = data["site"].tolist() if "site" in data else [None] * n_rows
    parent_sites = data["parent_site"].tolist() if "parent_site" in data else [None] * n_rows
    std_comps = data["standard_component"].tolist() if "standard_component" in data else [None] * n_rows
    subsys_names = data["subsystem_name"].tolist() if "subsystem_name" in data else [None] * n_rows
    sys_names = data["system_name"].tolist() if "system_name" in data else [None] * n_rows

    grouped_events = {}
    valid_count = 0
    observation_date_by_provider = {}
    unusable_rds = {"uncategorized", "uncategorised", "unknown", "unmapped"}

    for position in range(n_rows):
        provider = _text_identifier(providers[position]) or "Unknown"
        start = starts[position]
        if start is None:
            start = gen_dates[position]
        if start is not None:
            prev_max = observation_date_by_provider.get(provider)
            if prev_max is None or start > prev_max:
                observation_date_by_provider[provider] = start

        asset = _text_identifier(assets[position])
        rds_code = _text_identifier(rds_codes[position])
        if not asset or not rds_code or rds_code.casefold() in unusable_rds:
            continue
        if start is None:
            continue

        duration = durations[position]
        end = ends[position]
        if end is None or end < start:
            end = start + pd.Timedelta(hours=duration or 0)

        event = {
            "asset": asset,
            "provider": provider,
            "site": (
                _text_identifier(sites[position])
                or _text_identifier(parent_sites[position])
                or None
            ),
            "rds_code": rds_code,
            "component": _component_display_name(
                std_comps[position],
                subsys_names[position],
                sys_names[position],
            ),
            "subsystem": _component_display_name(
                subsys_names[position],
                sys_names[position],
                std_comps[position],
            ),
            "start": start,
            "end": end,
            "duration_hours": duration,
            "position": position,
        }
        valid_count += 1
        grouped_events.setdefault((provider, asset, rds_code), []).append(event)

    if not valid_count:
        return {
            "classifier_rows": [],
            "regression_rows": [],
            "current_states": [],
        }

    classifier_rows = []
    regression_rows = []
    current_states = []
    horizon_delta = pd.Timedelta(days=FORECAST_HORIZON_DAYS)
    for (provider, asset, rds_code), group in grouped_events.items():
        group.sort(key=lambda event: (event["start"], event["position"]))
        observation_date = observation_date_by_provider.get(provider)
        if observation_date is None:
            observation_date = group[-1]["start"]
        ordered_starts = [event["start"] for event in group]
        last_idx = len(group) - 1
        for offset, event in enumerate(group):
            features = _event_features(event, group, offset, ordered_starts)
            if offset < last_idx:
                next_event = group[offset + 1]
                gap_days = (
                    next_event["start"] - event["start"]
                ).total_seconds() / 86400
                if gap_days >= 0:
                    classifier_rows.append({
                        **features,
                        "target": int(gap_days <= FORECAST_HORIZON_DAYS),
                    })
                    regression_rows.append({
                        **features,
                        "next_tbf_days": gap_days,
                        "predicted_mttr_hrs": next_event["duration_hours"],
                    })
            else:
                if observation_date - event["start"] >= horizon_delta:
                    classifier_rows.append({**features, "target": 0})
                current_states.append({
                    **features,
                    "asset": asset,
                    "provider": provider,
                    "site": event["site"],
                    "rds_code": rds_code,
                    "component": event["component"],
                    "subsystem": event["subsystem"],
                    "date": event["start"].strftime("%Y-%m-%d"),
                })

    return {
        "classifier_rows": classifier_rows,
        "regression_rows": regression_rows,
        "current_states": current_states,
    }


def _encode_features(training_rows, inference_rows):
    numeric_names = (
        "tbf_days",
        "failures_last_30d",
        "failures_last_90d",
        "month_sin",
        "month_cos",
        "is_monsoon_month",
    )
    n_train = len(training_rows)
    n_inf = len(inference_rows)
    n_total = n_train + n_inf
    n_num = len(numeric_names)

    codes_seen = {}
    for row in training_rows:
        code = row.get("rds_code")
        if code not in codes_seen:
            codes_seen[code] = len(codes_seen)
    for row in inference_rows:
        code = row.get("rds_code")
        if code not in codes_seen:
            codes_seen[code] = len(codes_seen)
    n_codes = len(codes_seen)

    matrix = np.zeros((n_total, n_num + n_codes), dtype=np.float32)
    tbf_vals = np.full(n_train, np.nan, dtype=np.float32)

    for i, row in enumerate(training_rows):
        tbf = row.get("tbf_days")
        if tbf is not None:
            v = float(tbf)
            if math.isfinite(v):
                tbf_vals[i] = v
                matrix[i, 0] = v
        else:
            matrix[i, 0] = np.nan
        matrix[i, 1] = row.get("failures_last_30d") or 0.0
        matrix[i, 2] = row.get("failures_last_90d") or 0.0
        matrix[i, 3] = row.get("month_sin") or 0.0
        matrix[i, 4] = row.get("month_cos") or 0.0
        matrix[i, 5] = row.get("is_monsoon_month") or 0.0
        matrix[i, n_num + codes_seen[row.get("rds_code")]] = 1.0

    for j, row in enumerate(inference_rows):
        i = n_train + j
        tbf = row.get("tbf_days")
        if tbf is not None:
            v = float(tbf)
            matrix[i, 0] = v if math.isfinite(v) else np.nan
        else:
            matrix[i, 0] = np.nan
        matrix[i, 1] = row.get("failures_last_30d") or 0.0
        matrix[i, 2] = row.get("failures_last_90d") or 0.0
        matrix[i, 3] = row.get("month_sin") or 0.0
        matrix[i, 4] = row.get("month_cos") or 0.0
        matrix[i, 5] = row.get("is_monsoon_month") or 0.0
        matrix[i, n_num + codes_seen[row.get("rds_code")]] = 1.0

    finite_tbf = tbf_vals[~np.isnan(tbf_vals)]
    tbf_median = float(np.median(finite_tbf)) if finite_tbf.size else 0.0
    col0 = matrix[:, 0]
    col0[np.isnan(col0)] = tbf_median

    return matrix[:n_train], matrix[n_train:]


def _subsample_training(rows, targets):
    n = len(rows)
    if n <= MAX_TRAINING_ROWS:
        return rows, targets
    step = n / MAX_TRAINING_ROWS
    indices = [int(i * step) for i in range(MAX_TRAINING_ROWS)]
    return [rows[i] for i in indices], [targets[i] for i in indices]


def _management_kpis(predictions, regression_label, regression_unit):
    scored_probabilities = [
        prediction["probability"]
        for prediction in predictions
        if prediction["probability"] is not None
    ]
    scored_regression_values = [
        prediction["predicted_value"]
        for prediction in predictions
        if prediction["predicted_value"] is not None
    ]
    expected_repeats = (
        round(sum(scored_probabilities), 1)
        if scored_probabilities
        else "Not available"
    )
    average_regression_value = (
        round(sum(scored_regression_values) / len(scored_regression_values), 1)
        if scored_regression_values
        else "Not available"
    )
    recurrent_component_count = sum(
        (prediction.get("failures_last_90d") or 0) >= 3
        for prediction in predictions
    )
    return [
        {
            "label": "High-risk components",
            "value": sum(
                probability >= HIGH_RISK_THRESHOLD
                for probability in scored_probabilities
            ) if scored_probabilities else "Not available",
            "unit": "components",
            "caption": "Prioritize for inspection",
            "border_style": "danger",
            "value_style": "danger",
        },
        {
            "label": "Expected repeat breakdowns",
            "value": expected_repeats,
            "unit": "",
            "caption": "Expected component events in the next 30 days",
            "border_style": "warning",
            "value_style": "dark",
        },
        {
            "label": f"Average {regression_label.lower()}",
            "value": average_regression_value,
            "unit": regression_unit,
            "caption": "Mean across current component predictions",
            "border_style": "primary",
            "value_style": "primary",
        },
        {
            "label": "3+ failures in 90 days",
            "value": recurrent_component_count,
            "unit": "components",
            "caption": "Recent repeat-failure pattern",
            "border_style": "danger",
            "value_style": "danger",
        },
    ]


def build_prescriptive_visualizations(predictions):
    """Prepare risk, provider workload, downtime exposure, and action aggregates."""
    tiers = (
        ("High", HIGH_RISK_THRESHOLD, "#dc3545"),
        ("Medium", MEDIUM_RISK_THRESHOLD, "#f0ad00"),
        ("Low", 0.0, "#198754"),
        ("Unscored", None, "#6c757d"),
    )
    action_colors = {
        "Immediate inspection": "#dc3545",
        "Preventive inspection": "#f0ad00",
        "Routine monitoring": "#198754",
        "Manual review": "#6c757d",
    }
    providers = defaultdict(lambda: {label: 0 for label, _, _ in tiers})
    action_counts = defaultdict(int)
    downtime_exposure = defaultdict(float)
    urgency_points = []

    def finite_number(value):
        if value is None:
            return None
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        return number if math.isfinite(number) else None

    for prediction in predictions:
        probability = finite_number(prediction.get("probability"))
        provider = prediction.get("provider") or "Unknown"
        if probability is None:
            tier = "Unscored"
            action = "Manual review"
        elif probability >= HIGH_RISK_THRESHOLD:
            tier = "High"
            action = "Immediate inspection"
        elif probability >= MEDIUM_RISK_THRESHOLD:
            tier = "Medium"
            action = "Preventive inspection"
        else:
            tier = "Low"
            action = "Routine monitoring"

        providers[provider][tier] += 1
        action_counts[action] += 1

        days_until_failure = finite_number(
            prediction.get("predicted_days_until_failure")
        )
        downtime_hours = finite_number(prediction.get("predicted_mttr_hrs"))
        if days_until_failure is not None and downtime_hours is not None:
            urgency_points.append({
                "x": round(days_until_failure, 2),
                "y": round(downtime_hours, 2),
                "asset": prediction.get("asset") or "Unknown",
                "component": (
                    prediction.get("component")
                    or prediction.get("rds_code")
                    or "Unknown"
                ),
                "provider": provider,
                "probability": probability,
                "tier": tier,
            })

        if probability is not None and downtime_hours is not None:
            downtime_exposure[provider] += probability * downtime_hours

    provider_labels = sorted(providers, key=str.casefold)
    return {
        "urgency_matrix": {
            "points": urgency_points,
        },
        "provider_workload": {
            "labels": provider_labels,
            "datasets": [
                {
                    "label": label,
                    "color": color,
                    "data": [providers[provider][label] for provider in provider_labels],
                }
                for label, _, color in tiers
            ],
        },
        "downtime_exposure": {
            "labels": sorted(downtime_exposure, key=str.casefold),
            "values": [
                round(downtime_exposure[provider], 2)
                for provider in sorted(downtime_exposure, key=str.casefold)
            ],
            "effort_data_available": False,
        },
        "action_breakdown": [
            {
                "label": label,
                "count": count,
                "color": action_colors[label],
            }
            for label, count in sorted(action_counts.items())
        ],
    }


def build_predictive_visualizations(predictions, today=None):
    """Aggregate component scores for fleet, subsystem, site, and downtime views."""
    scored = [
        prediction for prediction in predictions
        if prediction.get("probability") is not None
    ]
    tiers = (
        ("High", HIGH_RISK_THRESHOLD, 1.0, "#dc3545"),
        ("Medium", MEDIUM_RISK_THRESHOLD, HIGH_RISK_THRESHOLD, "#f0ad00"),
        ("Low", 0.0, MEDIUM_RISK_THRESHOLD, "#198754"),
    )
    risk_distribution = []
    for label, lower_bound, upper_bound, color in tiers:
        count = sum(
            lower_bound <= prediction["probability"] < upper_bound
            or (upper_bound == 1.0 and prediction["probability"] == 1.0)
            for prediction in scored
        )
        risk_distribution.append({
            "label": label,
            "count": count,
            "color": color,
        })

    subsystem_totals = defaultdict(float)
    subsystem_labels = {}
    site_counts = defaultdict(lambda: {label: 0 for label, *_ in tiers})
    site_labels = {}
    for prediction in scored:
        probability = prediction["probability"]
        subsystem_label = (
            prediction.get("subsystem")
            or "Unclassified subsystem"
        )
        subsystem_key = subsystem_label.casefold()
        subsystem_labels.setdefault(subsystem_key, subsystem_label)
        subsystem_totals[subsystem_key] += probability
        site = prediction.get("site")
        if not site or site.casefold() == "unknown":
            continue
        site_key = site.casefold()
        site_labels.setdefault(site_key, site)
        if probability >= HIGH_RISK_THRESHOLD:
            tier = "High"
        elif probability >= MEDIUM_RISK_THRESHOLD:
            tier = "Medium"
        else:
            tier = "Low"
        site_counts[site_key][tier] += 1

    subsystem_ranking = [
        {
            "label": subsystem_labels[key],
            "expected_failures": round(expected_failures, 2),
        }
        for key, expected_failures in sorted(
            subsystem_totals.items(),
            key=lambda item: (-item[1], subsystem_labels[item[0]].casefold()),
        )[:None]
    ]

    max_site_count = max(
        (max(counts.values()) for counts in site_counts.values()),
        default=0,
    )

    def heatmap_color(color, count):
        if not count or not max_site_count:
            return "#f8fafc"
        mix = 0.18 + 0.62 * count / max_site_count
        channels = tuple(
            int(int(color[index:index + 2], 16) * mix + 255 * (1 - mix))
            for index in (1, 3, 5)
        )
        return "#{:02x}{:02x}{:02x}".format(*channels)

    site_heatmap = []
    for site_key, counts in sorted(
        site_counts.items(),
        key=lambda item: (
            -item[1]["High"],
            -(item[1]["High"] + item[1]["Medium"]),
            site_labels[item[0]].casefold(),
        ),
    )[:None]:
        site_heatmap.append({
            "site": site_labels[site_key],
            "tiers": [
                {
                    "label": label,
                    "count": counts[label],
                    "background": heatmap_color(color, counts[label]),
                    "color": color,
                }
                for label, _, _, color in tiers
            ],
        })

    if today is None:
        today = date.today()
    month_starts = []
    for offset in range(3):
        month_index = today.month - 1 + offset
        year = today.year + month_index // 12
        month = month_index % 12 + 1
        month_starts.append(date(year, month, 1))
    month_labels = [
        calendar.month_name[month.month] + f" {month.year}"
        for month in month_starts
    ]
    monthly_downtime = sum(
        prediction["probability"] * prediction["predicted_mttr_hrs"]
        for prediction in scored
        if prediction.get("predicted_mttr_hrs") is not None
    )
    has_downtime_estimates = bool(scored) and any(
        prediction.get("predicted_mttr_hrs") is not None
        for prediction in scored
    )

    return {
        "risk_distribution": risk_distribution,
        "risk_scored_count": len(scored),
        "subsystem_ranking": subsystem_ranking,
        "site_heatmap": site_heatmap,
        "downtime_timeline": {
            "labels": month_labels,
            "values": (
                [round(monthly_downtime, 1)] * len(month_labels)
                if has_downtime_estimates
                else []
            ),
            "available": has_downtime_estimates,
        },
        "downtime_basis": (
            "Run-rate scenario: repeats each 30-day risk and predicted repair "
            "duration across the quarter. This is not a quarter-specific "
            "generation-loss forecast."
        ),
    }


def analyze_predictive_failures(
    events,
    regression_target="next_tbf_days",
    dataset_end_dates=None,
):
    """Train XGBoost models on historical component failures and score current states."""
    if regression_target not in REGRESSION_TARGETS:
        raise ValueError("Unsupported predictive-analysis regression target.")

    from xgboost import XGBClassifier, XGBRegressor

    training_data = build_predictive_training_data(events)
    classifier_rows = training_data["classifier_rows"]
    regression_rows = training_data["regression_rows"]
    current_states = training_data["current_states"]
    if dataset_end_dates is not None:
        recent_states = []
        for state in current_states:
            site_key = re.sub(
                r"[^a-z0-9]+",
                "",
                str(state.get("site") or "").casefold(),
            )
            reference_date = _event_datetime(
                dataset_end_dates.get(site_key)
                or dataset_end_dates.get("__default__")
            )
            event_date = _event_datetime(state.get("date"))
            if (
                reference_date is not None
                and event_date is not None
                and reference_date - pd.Timedelta(days=29)
                <= event_date
                <= reference_date
            ):
                recent_states.append(state)
        current_states = recent_states
    predictions = [
        {
            "asset": state["asset"],
            "provider": state["provider"],
            "site": state["site"],
            "rds_code": state["rds_code"],
            "component": state["component"],
            "subsystem": state["subsystem"],
            "date": state["date"],
            "failures_last_90d": state["failures_last_90d"],
            "tbf_days": state["tbf_days"],
            "probability": None,
            "probability_percent": None,
            "predicted_value": None,
            "predicted_days_until_failure": None,
            "predicted_mttr_hrs": None,
        }
        for state in current_states
    ]

    result = {
        "predictions": predictions,
        "training_samples": len(classifier_rows),
        "positive_samples": sum(row["target"] for row in classifier_rows),
        "regression_samples": 0,
        "classifier_status": "",
        "regression_status": "",
        "regression_target": regression_target,
        "regression_label": REGRESSION_TARGETS[regression_target]["label"],
        "regression_unit": REGRESSION_TARGETS[regression_target]["unit"],
        "forecast_horizon_days": FORECAST_HORIZON_DAYS,
        "high_risk_threshold": HIGH_RISK_THRESHOLD,
    }

    if not current_states:
        result["classifier_status"] = (
            "No solar assets have a classified failure record in the latest "
            "30 days of the uploaded site history."
            if dataset_end_dates is not None
            else "No events have both a valid asset ID and a classified RDS component."
        )
        result["regression_status"] = "No eligible component history is available."
        result["management_kpis"] = _management_kpis(
            predictions,
            result["regression_label"],
            result["regression_unit"],
        )
        result["predictive_visualizations"] = build_predictive_visualizations(
            predictions
        )
        return result

    labels = [row["target"] for row in classifier_rows]
    positive_count = sum(labels)
    negative_count = len(labels) - positive_count
    can_train_classifier = (
        len(classifier_rows) >= CLASSIFIER_MINIMUM_SAMPLES
        and positive_count >= 2
        and negative_count >= 2
    )
    if not can_train_classifier:
        result["classifier_status"] = (
            f"Need at least {CLASSIFIER_MINIMUM_SAMPLES} labeled events, "
            "including at least two positive and two negative examples."
        )

    target_rows = [
        row for row in regression_rows
        if row.get(regression_target) is not None
        and math.isfinite(float(row[regression_target]))
        and float(row[regression_target]) >= 0
    ]
    result["regression_samples"] = len(target_rows)
    target_values = [float(row[regression_target]) for row in target_rows]
    can_train_regressor = (
        len(target_rows) >= REGRESSOR_MINIMUM_SAMPLES
        and len(set(target_values)) >= 2
    )
    if not can_train_regressor:
        result["regression_status"] = (
            f"Need at least {REGRESSOR_MINIMUM_SAMPLES} paired failures with "
            "at least two different target values."
        )

    xgb_jobs = max(1, min(4, os.cpu_count() or 1))
    if can_train_classifier:
        clf_rows, clf_labels = _subsample_training(classifier_rows, labels)
        model = XGBClassifier(
            n_estimators=100,
            max_depth=3,
            learning_rate=0.05,
            subsample=0.9,
            colsample_bytree=0.9,
            objective="binary:logistic",
            eval_metric="logloss",
            tree_method="hist",
            max_bin=64,
            random_state=42,
            n_jobs=xgb_jobs,
            verbosity=0,
        )
        classifier_features, inference_features = _encode_features(
            clf_rows, current_states
        )
        model.fit(classifier_features, clf_labels)
        probabilities = model.predict_proba(inference_features)[:, 1]
        for prediction, probability in zip(predictions, probabilities):
            prediction["probability"] = round(float(probability), 4)
            prediction["probability_percent"] = round(float(probability) * 100, 1)
        result["classifier_status"] = "Trained"

    if can_train_regressor:
        reg_rows, reg_vals = _subsample_training(target_rows, target_values)
        model = XGBRegressor(
            n_estimators=100,
            max_depth=3,
            learning_rate=0.05,
            subsample=0.9,
            colsample_bytree=0.9,
            objective="reg:squarederror",
            tree_method="hist",
            max_bin=64,
            random_state=42,
            n_jobs=xgb_jobs,
            verbosity=0,
        )
        regression_features, inference_features = _encode_features(
            reg_rows, current_states
        )
        model.fit(
            regression_features,
            reg_vals,
        )
        predicted_values = model.predict(inference_features)
        for prediction, value in zip(predictions, predicted_values):
            prediction["predicted_value"] = round(max(0.0, float(value)), 2)
            if regression_target == "next_tbf_days":
                prediction["predicted_days_until_failure"] = prediction[
                    "predicted_value"
                ]
            else:
                prediction["predicted_mttr_hrs"] = prediction["predicted_value"]
        result["regression_status"] = "Trained"

    alternate_target = (
        "predicted_mttr_hrs"
        if regression_target == "next_tbf_days"
        else "next_tbf_days"
    )
    alternate_rows = [
        row for row in regression_rows
        if row.get(alternate_target) is not None
        and math.isfinite(float(row[alternate_target]))
        and float(row[alternate_target]) >= 0
    ]
    alternate_values = [
        float(row[alternate_target]) for row in alternate_rows
    ]
    if (
        len(alternate_rows) >= REGRESSOR_MINIMUM_SAMPLES
        and len(set(alternate_values)) >= 2
    ):
        alt_rows, alt_vals = _subsample_training(alternate_rows, alternate_values)
        model = XGBRegressor(
            n_estimators=100,
            max_depth=3,
            learning_rate=0.05,
            subsample=0.9,
            colsample_bytree=0.9,
            objective="reg:squarederror",
            tree_method="hist",
            max_bin=64,
            random_state=42,
            n_jobs=xgb_jobs,
            verbosity=0,
        )
        training_features, inference_features = _encode_features(
            alt_rows, current_states
        )
        model.fit(training_features, alt_vals)
        alternate_predictions = model.predict(inference_features)
        prediction_field = (
            "predicted_mttr_hrs"
            if alternate_target == "predicted_mttr_hrs"
            else "predicted_days_until_failure"
        )
        for prediction, value in zip(predictions, alternate_predictions):
            prediction[prediction_field] = round(
                max(0.0, float(value)),
                2,
            )

    predictions.sort(
        key=lambda prediction: (
            prediction["probability"] is None,
            -(prediction["probability"] or 0),
            prediction["asset"],
            prediction["rds_code"],
        )
    )
    result["management_kpis"] = _management_kpis(
        predictions,
        result["regression_label"],
        result["regression_unit"],
    )
    result["predictive_visualizations"] = build_predictive_visualizations(
        predictions
    )
    return result
