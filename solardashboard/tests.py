import json
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase

from solardashboard.views import (
    api_overall_breakdown_analysis,
    api_weather_breakdown,
)


class SolarOverallBreakdownApiTests(SimpleTestCase):
    def test_api_uses_mapped_category_hours_for_grid_failure_share(self):
        table_columns = {
            "solar_tester_provider_solar_breakdowndata": [
                "gen_date",
                "parent_site",
                "weather",
                "breakdown_remarks",
                "event_category",
                "event_category_source",
                "event_category_gf",
                "event_category_fm",
                "event_category_u",
                "event_category_s",
                "capacity_weighted_hrs",
            ],
            "solar_tester_provider_solar": [
                "date",
                "location",
                "generation_hours",
                "weather_condition",
            ],
        }
        table_rows = {
            "solar_tester_provider_solar_breakdowndata": (
                [
                    "dt", "bd", "event_category", "event_category_source",
                    "category_gf", "category_fm", "category_u", "category_s",
                    "event_duration",
                    "weather", "weather_site",
                ],
                [(
                    date(2025, 2, 3), "Grid failure", "EXTERNAL_FORCE_MAJEURE",
                    None, 13.67, 0, 0, 0, 0, "Clear", "Z-17",
                ), (
                    date(2025, 2, 3), "Inverter fault", "UNSCHEDULED",
                    "U", 0, 0, 296.6, 0, 296.6, "Clear", "Z-17",
                )],
            ),
            "solar_tester_provider_solar": (
                ["dt", "genh", "weather", "weather_site"],
                [(date(2025, 2, 3), "10:00:00", None, "Z 17")],
            ),
        }

        class FakeCursor:
            description = []
            rows = []

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc_value, traceback):
                return False

            def execute(self, query, params=None):
                if query == "SHOW TABLES;":
                    self.rows = [
                        (name,) for name in table_columns
                    ] + [("another_user_provider_solar",)]
                    return

                if query.startswith("SHOW COLUMNS FROM"):
                    table = query.split("`")[1]
                    self.rows = [(name,) for name in table_columns[table]]
                    return

                table = query.split("FROM `")[1].split("`")[0]
                names, self.rows = table_rows[table]
                self.description = [(name,) for name in names]

            def fetchall(self):
                return self.rows

        request = RequestFactory().get("/solar/api/overall-breakdown-analysis/")
        request.user = SimpleNamespace(username="solar_tester", is_authenticated=True)
        request.session = {}

        with patch(
            "solardashboard.views.connection",
            SimpleNamespace(cursor=FakeCursor),
        ):
            response = api_overall_breakdown_analysis(request)

        payload = json.loads(response.content)
        self.assertEqual(
            payload["kpis"]["grid_failure_share_percentage"],
            4.41,
        )
        self.assertEqual(
            payload["breakdown_table"],
            [
                {"label": "Grid Failure", "count": 1},
                {"label": "Inverter Fault", "count": 1},
            ],
        )
        self.assertEqual(
            payload["weather_table"],
            [{"condition": "Clear", "count": 1}],
        )


class SolarWeatherBreakdownApiTests(SimpleTestCase):
    def test_api_joins_mapped_weather_to_daily_generation_and_event_metrics(self):
        main_table = "solar_tester_provider_solar"
        breakdown_table = "solar_tester_provider_solar_breakdowndata"
        table_columns = {
            main_table: [
                "date",
                "site",
                "location",
                "generation_hours",
                "weather",
            ],
            breakdown_table: [
                "gen_date",
                "site",
                "parent_site",
                "weather",
                "breakdown_remarks",
                "event_category",
                "event_category_source",
                "capacity_weighted_hrs",
                "duration_hrs",
                "actual_equipment_hrs",
            ],
        }
        table_rows = {
            main_table: (
                [
                    "dt", "site", "weather_site", "gen", "weather",
                    "breakdown", "gf", "fm", "s", "u", "event_category",
                    "event_category_source", "event_duration",
                ],
                [(
                    date(2025, 2, 3), "Plant A", "Z 17", "10:00:00", None,
                    None, None, None, None, None, None, None, None,
                )],
            ),
            breakdown_table: (
                [
                    "dt", "site", "weather_site", "gen", "weather",
                    "breakdown", "gf", "fm", "s", "u", "event_category",
                    "event_category_source", "event_duration",
                ],
                [(
                    date(2025, 2, 3), "Z-17", "Z-17", None, "Clear",
                    "Inverter fault", None, None, None, None,
                    "UNSCHEDULED", "U", 2.5,
                )],
            ),
        }

        select_queries = []

        class FakeCursor:
            description = []
            rows = []

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc_value, traceback):
                return False

            def execute(self, query, params=None):
                if query == "SHOW TABLES;":
                    self.rows = [(main_table,), (breakdown_table,)]
                    return

                if query.startswith("SHOW COLUMNS FROM"):
                    table = query.split("`")[1]
                    self.rows = [(name,) for name in table_columns[table]]
                    return

                table = query.split("FROM `")[1].split("`")[0]
                select_queries.append(query)
                names, self.rows = table_rows[table]
                self.description = [(name,) for name in names]

            def fetchall(self):
                return self.rows

        request = RequestFactory().get(
            "/solar/api/weather_breakdown/", {"site": "Plant A"}
        )
        request.user = SimpleNamespace(username="solar_tester", is_authenticated=True)
        request.session = {}

        with patch(
            "solardashboard.views.connection",
            SimpleNamespace(cursor=FakeCursor),
        ):
            response = api_weather_breakdown(request)

        payload = json.loads(response.content)
        self.assertEqual(
            payload["weather_data"],
            [{"label": "Clear", "value": 10.0}],
        )
        self.assertEqual(
            payload["breakdown_data"],
            [{"label": "Inverter Fault", "count": 1}],
        )
        self.assertEqual(payload["kpis"]["u"], 2.5)
        self.assertTrue(any("COALESCE(" in query for query in select_queries))

    def test_api_uses_mapped_weather_and_breakdown_hours_without_generation_rows(self):
        main_table = "solar_tester_provider_solar"
        breakdown_table = "solar_tester_provider_solar_breakdowndata"
        table_columns = {
            main_table: [
                "date",
                "site",
                "location",
                "generation_hours",
                "weather",
            ],
            breakdown_table: [
                "gen_date",
                "site",
                "parent_site",
                "loc_no",
                "weather",
                "breakdown_remarks",
                "event_category",
                "event_category_source",
                "capacity_weighted_hrs",
                "duration_hrs",
                "actual_equipment_hrs",
            ],
        }
        table_rows = {
            main_table: (
                [
                    "dt", "site", "weather_site", "gen", "weather",
                    "breakdown", "gf", "fm", "s", "u", "event_category",
                    "event_category_source", "event_duration",
                ],
                [],
            ),
            breakdown_table: (
                [
                    "dt", "site", "weather_site", "gen", "weather",
                    "breakdown", "gf", "fm", "s", "u", "event_category",
                    "event_category_source", "event_duration",
                ],
                [(
                    date(2025, 2, 3), None, "Z-17", None, "Cloudy",
                    "Inverter fault", None, None, None, None,
                    "UNSCHEDULED", "U", 3.25,
                )],
            ),
        }

        select_queries = []

        class FakeCursor:
            description = []
            rows = []

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc_value, traceback):
                return False

            def execute(self, query, params=None):
                if query == "SHOW TABLES;":
                    self.rows = [(main_table,), (breakdown_table,)]
                    return

                if query.startswith("SHOW COLUMNS FROM"):
                    table = query.split("`")[1]
                    self.rows = [(name,) for name in table_columns[table]]
                    return

                table = query.split("FROM `")[1].split("`")[0]
                select_queries.append(query)
                names, self.rows = table_rows[table]
                self.description = [(name,) for name in names]

            def fetchall(self):
                return self.rows

        request = RequestFactory().get("/solar/api/weather_breakdown/")
        request.user = SimpleNamespace(username="solar_tester", is_authenticated=True)
        request.session = {}

        with patch(
            "solardashboard.views.connection",
            SimpleNamespace(cursor=FakeCursor),
        ):
            response = api_weather_breakdown(request)

        payload = json.loads(response.content)
        self.assertEqual(payload["weather_metric"], "breakdown_hours")
        self.assertEqual(
            payload["weather_data"],
            [{"label": "Cloudy", "value": 3.25}],
        )
        self.assertEqual(payload["kpis"]["u"], 3.25)
        self.assertEqual(payload["sites"], ["Z-17"])
        self.assertTrue(any("NULLIF(TRIM(`loc_no`), '')" in query for query in select_queries))

        selected_request = RequestFactory().get(
            "/solar/api/weather_breakdown/", {"site": "Z-17"}
        )
        selected_request.user = SimpleNamespace(
            username="solar_tester", is_authenticated=True
        )
        selected_request.session = {}
        with patch(
            "solardashboard.views.connection",
            SimpleNamespace(cursor=FakeCursor),
        ):
            selected_response = api_weather_breakdown(selected_request)

        selected_payload = json.loads(selected_response.content)
        self.assertEqual(
            selected_payload["weather_data"],
            [{"label": "Cloudy", "value": 3.25}],
        )
