import pandas as pd
from bisect import bisect_left, insort
from collections import Counter
from datetime import timedelta
from math import log, sqrt
from sklearn.feature_extraction.text import TfidfVectorizer


EXTENDED_BREAKDOWN_THRESHOLDS = (
    {
        "value": "p90",
        "label": "Component P90",
        "display": "P90",
        "minimum_duration_hours": None,
    },
    {
        "value": "1_week",
        "label": "1 Week",
        "display": "1 Week",
        "minimum_duration_hours": 7 * 24,
    },
    {
        "value": "1_month",
        "label": "1 Month",
        "display": "1 Month",
        "minimum_duration_hours": 30 * 24,
    },
    {
        "value": "1_year",
        "label": "1 Year",
        "display": "1 Year",
        "minimum_duration_hours": 365 * 24,
    },
)


def _window_tfidf_similarities(previous_documents, current_document):
    documents = previous_documents + [current_document]
    document_frequencies = Counter(
        token for document in documents for token in set(document)
    )
    if not document_frequencies:
        return []

    document_count = len(documents)
    inverse_document_frequencies = {
        token: log((1 + document_count) / (1 + frequency)) + 1
        for token, frequency in document_frequencies.items()
    }

    weighted_documents = []
    norms = []
    for document in documents:
        weighted_document = {
            token: count * inverse_document_frequencies[token]
            for token, count in Counter(document).items()
        }
        weighted_documents.append(weighted_document)
        norms.append(sqrt(sum(value * value for value in weighted_document.values())))

    current = weighted_documents[-1]
    current_norm = norms[-1]
    if current_norm == 0:
        return [0.0] * len(previous_documents)

    similarities = []
    for previous, previous_norm in zip(
        weighted_documents[:-1],
        norms[:-1],
    ):
        if previous_norm == 0:
            similarities.append(0.0)
            continue
        dot_product = sum(
            weight * previous.get(token, 0.0)
            for token, weight in current.items()
        )
        similarities.append(dot_product / (current_norm * previous_norm))
    return similarities


def _linear_quantile(sorted_values, quantile):
    position = (len(sorted_values) - 1) * quantile
    lower_index = int(position)
    upper_index = min(lower_index + 1, len(sorted_values) - 1)
    fraction = position - lower_index
    return (
        sorted_values[lower_index]
        + (sorted_values[upper_index] - sorted_values[lower_index]) * fraction
    )


def build_consecutive_breakdown_episodes(events):
    """Combine consecutive daily rows for the same wind asset and reason."""
    if events is None or events.empty:
        return events.copy() if events is not None else pd.DataFrame()
    if "breakdown_remarks" not in events:
        raise KeyError("Missing columns: {'breakdown_remarks'}")

    identity_fields = (
        "source_table",
        "provider",
        "site",
        "state",
        "loc_no",
    )

    def normalized_value(value):
        if value is None or pd.isna(value):
            return ""
        return " ".join(str(value).casefold().split())

    grouped = {}
    standalone = []
    for row_index, row in enumerate(events.to_dict("records")):
        event_date = pd.to_datetime(row.get("gen_date"), errors="coerce")
        reason = normalized_value(row.get("breakdown_remarks"))
        if pd.isna(event_date) or not reason:
            standalone.append((row_index, row, event_date))
            continue
        key = tuple(normalized_value(row.get(field)) for field in identity_fields)
        key += (reason,)
        grouped.setdefault(key, []).append((row_index, row, event_date))

    episodes = []

    def make_episode(rows):
        first_date = min(entry[2].normalize() for entry in rows)
        last_date = max(entry[2].normalize() for entry in rows)
        episode = dict(rows[0][1])
        duration_values = pd.Series(
            pd.to_numeric(
                [entry[1].get("duration_hours") for entry in rows],
                errors="coerce",
            ),
            dtype=float,
        )
        episode["gen_date"] = first_date
        episode["start_date"] = first_date
        episode["end_date"] = last_date
        episode["episode_end_date"] = last_date
        episode["outage_days"] = len({
            entry[2].date() for entry in rows
        })
        episode["duration_hours"] = float(
            duration_values.fillna(0).clip(lower=0).sum()
        )
        if "duration_hrs" in episode:
            episode["duration_hrs"] = episode["duration_hours"]
        if "start_time" in episode:
            episode["start_time"] = rows[0][1].get("start_time")
        if "end_time" in episode:
            episode["end_time"] = rows[-1][1].get("end_time")
        return episode

    for group_rows in grouped.values():
        group_rows.sort(key=lambda entry: (entry[2], entry[0]))
        current = []
        prior_date = None
        for entry in group_rows:
            event_date = entry[2].normalize()
            if (
                prior_date is not None
                and (event_date - prior_date).days > 1
            ):
                episodes.append(make_episode(current))
                current = []
            current.append(entry)
            prior_date = event_date
        if current:
            episodes.append(make_episode(current))

    for _, row, event_date in standalone:
        if pd.isna(event_date):
            episode = dict(row)
            episode["episode_end_date"] = pd.NaT
            episode["outage_days"] = 0
            episodes.append(episode)
        else:
            episodes.append(make_episode([(0, row, event_date)]))

    episodes.sort(
        key=lambda episode: (
            pd.isna(episode.get("gen_date")),
            (
                episode.get("gen_date")
                if not pd.isna(episode.get("gen_date"))
                else pd.Timestamp.max
            ),
            normalized_value(episode.get("loc_no")),
        )
    )
    return pd.DataFrame(episodes).reset_index(drop=True)


class BreakdownMLAnalyzer:
    def __init__(self, similarity_threshold=0.60, days_window=8):
        """
        ML module for repetitive breakdown detection using TF-IDF.
        Includes severity classification using similarity + day gap.
        """
        self.similarity_threshold = similarity_threshold
        self.days_window = days_window
        self.vectorizer = TfidfVectorizer(stop_words="english")
        self.data = None

    # ---------------------------------------------------------
    # LOAD & CLEAN DATA
    # ---------------------------------------------------------
    def load_dataframe(self, df: pd.DataFrame):
        """Normalize and clean dataframe."""
        if df is None or df.empty:
            raise ValueError("Input DataFrame is empty.")

        df.columns = [
            str(column).strip().lower().replace(" ", "_")
            for column in df.columns
        ]

        header_aliases = {
            "gen_date": ("gen_date", "date", "generation_date", "breakdown_date"),
            "loc_no": ("loc_no", "location_no", "wtg", "wtg_no", "wec", "machine"),
            "breakdown_remarks": (
                "breakdown_remarks",
                "remarks",
                "remark",
                "breakdown_details",
                "description",
            ),
        }
        for canonical, aliases in header_aliases.items():
            if canonical not in df.columns:
                source = next((alias for alias in aliases if alias in df.columns), None)
                if source:
                    df = df.rename(columns={source: canonical})

        required = {"gen_date", "loc_no", "breakdown_remarks"}
        if not required.issubset(df.columns):
            raise KeyError(f"Missing columns: {required - set(df.columns)}")

        df["gen_date"] = pd.to_datetime(df["gen_date"], errors="coerce")
        df = df.dropna(subset=["gen_date", "loc_no", "breakdown_remarks"])
        df = df.sort_values(by=["loc_no", "gen_date"]).reset_index(drop=True)

        self.data = df
        return df

    # ---------------------------------------------------------
    # SEVERITY LOGIC (Improved)
    # ---------------------------------------------------------
    def classify_severity(self, similarity, day_gap):
        """
        Severity based on similarity + time gap.
        More realistic and avoids everything becoming Critical.
        """

        # CRITICAL: very high similarity within 2 days
        if similarity >= 0.85 and day_gap <= 2:
            return "Critical"

        # HIGH: very high similarity but not immediate
        if similarity >= 0.85 and day_gap > 2:
            return "High"

        # MEDIUM
        if similarity >= 0.70:
            return "Medium"

        # LOW
        return "Low"

    # ---------------------------------------------------------
    # DETECTION ENGINE
    # ---------------------------------------------------------
    def detect_repetitions(self):
        """
        Detect repetitive breakdowns using TF-IDF + Cosine Similarity.
        Returns list of alerts with message + severity.
        """

        if self.data is None:
            raise ValueError("Call load_dataframe() first.")

        alerts = []
        tokenize = self.vectorizer.build_analyzer()

        if "provider" in self.data or "source_table" in self.data:
            source_groups = self.data.get(
                "source_table",
                pd.Series("", index=self.data.index),
            )
            provider_groups = self.data.get(
                "provider",
                pd.Series("", index=self.data.index),
            )
            has_provider = (
                provider_groups.notna()
                & provider_groups.astype(str).str.strip().ne("")
            )
            provider_groups = provider_groups.where(
                has_provider,
                source_groups,
            ).fillna("").astype(str).str.strip().str.casefold()
            grouped = self.data.assign(
                _provider_group=provider_groups
            ).groupby(
                ["_provider_group", "loc_no"],
                sort=False,
                dropna=False,
            )
        else:
            grouped = self.data.groupby("loc_no", sort=False, dropna=False)

        for _, machine_events in grouped:
            mdf = machine_events.reset_index(drop=True)
            records = mdf.to_dict("records")
            machine = records[0]["loc_no"]
            event_dates = [row["gen_date"] for row in records]
            tokenized_remarks = [
                tokenize(row["breakdown_remarks"])
                for row in records
            ]

            for i, row in enumerate(records):
                cur_date = row["gen_date"]
                cur_remark = row["breakdown_remarks"]
                current_rds_code = row.get("rds_code")
                if pd.isna(current_rds_code):
                    current_rds_code = None

                # Locate only prior events in the time window.
                window_end = bisect_left(event_dates, cur_date)
                window_start = bisect_left(
                    event_dates,
                    cur_date - timedelta(days=self.days_window),
                    0,
                    window_end,
                )
                if window_start == window_end:
                    continue

                previous_documents = tokenized_remarks[window_start:window_end]
                similarities = _window_tfidf_similarities(
                    previous_documents,
                    tokenized_remarks[i],
                )
                if not similarities:
                    continue

                # Evaluate each match
                for j, sim in enumerate(similarities):
                    if sim >= self.similarity_threshold:

                        previous_index = window_start + j
                        prev_date = event_dates[previous_index]
                        day_gap = abs((cur_date - prev_date).days)
                        severity = self.classify_severity(sim, day_gap)
                        rds_code = current_rds_code
                        system_name = row.get("system_name")
                        subsystem_name = row.get("subsystem_name")
                        standard_component = row.get("standard_component")
                        system_name = None if pd.isna(system_name) else system_name
                        subsystem_name = None if pd.isna(subsystem_name) else subsystem_name
                        standard_component = (
                            None if pd.isna(standard_component) else standard_component
                        )

                        alerts.append({
                            "machine": str(machine),
                            "provider_label": self._provider_label(row),
                            "severity": severity,
                            "similarity": round(float(sim), 2),
                            "date": str(cur_date.date()),
                            "previous_date": str(prev_date.date()),
                            "rds_code": rds_code,
                            "system_name": system_name,
                            "subsystem_name": subsystem_name,
                            "standard_component": standard_component,
                            "day_gap": day_gap,
                            "duration_hours": row.get("duration_hours"),
                            "message": (
                                f"⚠️ WTG {machine}: '{cur_remark}' repeated within last "
                                f"{self.days_window} days (previous on {prev_date.date()}, "
                                f"similarity={sim:.2f})"
                            ),
                        })

        return alerts

    @staticmethod
    def _provider_label(row):
        provider = row.get("provider")
        if provider is not None and not pd.isna(provider):
            provider = str(provider).strip()
            if provider:
                return provider
        source_table = row.get("source_table")
        if source_table is not None and not pd.isna(source_table):
            return str(source_table).strip()
        return None


def detect_extended_breakdowns(
    events,
    history=None,
    minimum_duration_hours=None,
    threshold_label=None,
):
    """Flag events that exceed a historical component P90 or fixed duration."""
    if events is None or events.empty:
        return []
    if history is None:
        history = events

    required = {"gen_date", "loc_no", "duration_hours"}
    missing_columns = required - set(events.columns)
    if minimum_duration_hours is None:
        missing_columns |= required - set(history.columns)
    if missing_columns:
        raise KeyError(f"Missing columns: {missing_columns}")

    def component_for(row):
        rds_value = row.get("rds_code")
        component_value = row.get("standard_component")
        rds_code = "" if pd.isna(rds_value) else str(rds_value).strip()
        component = (
            "" if pd.isna(component_value) else str(component_value).strip()
        )
        unusable = {"", "uncategorized", "unmapped", "unmapped remark", "unknown"}
        if rds_code.casefold() not in unusable:
            display_component = (
                component if component.casefold() not in unusable else rds_code
            )
            return ("rds", rds_code.casefold()), display_component, rds_code
        if component.casefold() not in unusable:
            return ("component", component.casefold()), component, ""
        return None, "", ""

    def outage_days_for(row):
        days = pd.to_numeric(row.get("outage_days"), errors="coerce")
        return max(1, int(days)) if pd.notna(days) else 1

    if minimum_duration_hours is not None:
        alerts = []
        for row in events.to_dict("records"):
            event_date = pd.to_datetime(row["gen_date"], errors="coerce")
            duration = pd.to_numeric(row["duration_hours"], errors="coerce")
            if (
                pd.isna(event_date)
                or pd.isna(duration)
                or duration < minimum_duration_hours
            ):
                continue

            _, component, rds_code = component_for(row)
            event_end_date = pd.to_datetime(
                row.get("episode_end_date"),
                errors="coerce",
            )
            if pd.isna(event_end_date):
                event_end_date = event_date
            provider = row.get("provider")
            if provider is None or pd.isna(provider) or not str(provider).strip():
                provider = row.get("source_table")
            duration_hours = float(duration)
            component = component or "Unclassified component"
            alerts.append({
                "machine": str(row.get("loc_no", "Unknown")),
                "provider_label": (
                    str(provider).strip()
                    if provider is not None and not pd.isna(provider)
                    else None
                ),
                "date": str(event_date.date()),
                "end_date": str(event_end_date.date()),
                "outage_days": outage_days_for(row),
                "severity": "Extended",
                "is_extended": True,
                "component": component,
                "rds_code": rds_code,
                "duration_hours": round(duration_hours, 2),
                "threshold_mode": "duration",
                "threshold_label": threshold_label or "Duration",
                "threshold_hours": minimum_duration_hours,
                "p90_hours": None,
                "excess_hours": round(
                    duration_hours - minimum_duration_hours,
                    2,
                ),
                "message": (
                    f"{component} breakdown from {event_date.date()} to "
                    f"{event_end_date.date()} accumulated {duration_hours:.2f} hours, "
                    f"meeting the {threshold_label or 'duration'} threshold of "
                    f"{minimum_duration_hours:g} hours."
                ),
            })
        return alerts

    history_rows = []
    for row_index, row in zip(history.index, history.to_dict("records")):
        component_key, component, rds_code = component_for(row)
        event_date = pd.to_datetime(row["gen_date"], errors="coerce")
        duration = pd.to_numeric(row["duration_hours"], errors="coerce")
        if (
            component_key is None
            or pd.isna(event_date)
            or pd.isna(duration)
            or duration <= 0
        ):
            continue
        history_rows.append({
            "row": row,
            "row_index": row_index,
            "component_key": component_key,
            "component": component,
            "rds_code": rds_code,
            "event_date": event_date,
            "duration": float(duration),
        })

    selected_indices = set(events.index)
    history_rows.sort(key=lambda item: item["event_date"])
    prior_durations = {}
    alerts = []
    index = 0

    while index < len(history_rows):
        event_date = history_rows[index]["event_date"]
        end_index = index
        while (
            end_index < len(history_rows)
            and history_rows[end_index]["event_date"] == event_date
        ):
            end_index += 1

        same_day_rows = history_rows[index:end_index]
        for item in same_day_rows:
            row = item["row"]
            if item["row_index"] not in selected_indices:
                continue
            component_key = item["component_key"]
            previous_durations = prior_durations.get(component_key, [])
            if not previous_durations:
                continue

            p90_hours = float(_linear_quantile(previous_durations, 0.9))
            if item["duration"] <= p90_hours:
                continue

            machine = str(row.get("loc_no", "Unknown"))
            provider = row.get("provider")
            if provider is None or pd.isna(provider) or not str(provider).strip():
                provider = row.get("source_table")
            duration_hours = item["duration"]
            event_end_date = pd.to_datetime(
                row.get("episode_end_date"),
                errors="coerce",
            )
            if pd.isna(event_end_date):
                event_end_date = item["event_date"]
            alerts.append({
                "machine": machine,
                "provider_label": (
                    str(provider).strip()
                    if provider is not None and not pd.isna(provider)
                    else None
                ),
                "date": str(item["event_date"].date()),
                "end_date": str(event_end_date.date()),
                "outage_days": outage_days_for(row),
                "severity": "Extended",
                "is_extended": True,
                "component": item["component"],
                "rds_code": item["rds_code"],
                "duration_hours": round(duration_hours, 2),
                "threshold_mode": "p90",
                "threshold_label": "Component P90",
                "threshold_hours": round(p90_hours, 2),
                "p90_hours": round(p90_hours, 2),
                "excess_hours": round(duration_hours - p90_hours, 2),
                "message": (
                    f"{item['component']} breakdown from "
                    f"{item['event_date'].date()} to {event_end_date.date()} "
                    f"accumulated {duration_hours:.2f} hours, "
                    f"exceeding its historical component P90 of "
                    f"{p90_hours:.2f} hours."
                ),
            })

        for item in same_day_rows:
            component_key = item["component_key"]
            component_durations = prior_durations.setdefault(component_key, [])
            insort(component_durations, item["duration"])
        index = end_index

    return alerts





import numpy as np
from sklearn.ensemble import RandomForestRegressor

def train_dsm_model(X, y):
    """
    Train RandomForest model for DSM deviation prediction
    """
    model = RandomForestRegressor(
        n_estimators=100,
        random_state=42
    )
    model.fit(X, y)
    return model


def predict_deviation(model, X_future):
    """
    Predict deviation using trained model
    """
    return model.predict(X_future)