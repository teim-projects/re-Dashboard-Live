import json
import unittest
from datetime import date, timedelta
from unittest.mock import MagicMock, patch

import pandas as pd
from django.contrib.auth.models import User
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.test import RequestFactory

from core.energy_context import get_base_template, resolve_energy_context
from core.solar_excel import extract_solar_dataframe, find_data_start
from customer_dashboard import pm_views, scada_views, views as cust_views
from open_access import views as oa_views
from solardashboard.data_service import (
    _fetch_solar_rows,
    clean_num,
    get_solar_filter_context,
    get_solar_filter_options,
    get_solar_generation_by_day_data,
    get_solar_generation_data,
    get_solar_generation_report_data,
    get_solar_grid_availability_data,
    get_solar_overall_breakdown_data,
    get_solar_plf_data,
    get_solar_summary_dashboard_data,
    get_solar_trend_analysis_data,
    get_solar_weather_breakdown_data,
    get_user_solar_tables,
    parse_date_like,
    to_hours,
)
from solardashboard import views as solar_views


class SolarExcelParsingTests(unittest.TestCase):
    def test_extracts_multi_row_solar_headers_and_drops_empty_columns(self):
        raw = pd.DataFrame([
            [None, None, "Generation KWH", None, None, None, "PLF", None, None, None, "Plant Availability", "Breakdown Hours", None, None, None, "Generation Hours"],
            [None] * 16,
            [None] * 16,
            ["Date", "Total Generation", None, "Monthly Generation", "Yearly Generation", None, None, "Monthly", "Yearly", None, None, None, "FM", "S ", "U", None],
            ["2024-04-01", 4784, None, 4784, 4784, None, None, 0.0066, 0.0005, None, 99.5, None, "00:00:00", "00:00:00", "00:00:00", 11.5],
        ])

        self.assertEqual(find_data_start(raw, is_solar=True), 3)
        df = extract_solar_dataframe(raw)

        self.assertIn("date", df.columns)
        self.assertIn("total_generation", df.columns)
        self.assertIn("generation_kwh", df.columns)
        self.assertIn("monthly_generation", df.columns)
        self.assertIn("yearly_generation", df.columns)
        self.assertIn("plf", df.columns)
        self.assertIn("monthly_plf", df.columns)
        self.assertIn("yearly_plf", df.columns)
        self.assertIn("plant_availability", df.columns)
        self.assertIn("breakdown_hours", df.columns)
        self.assertIn("fm", df.columns)
        self.assertIn("s", df.columns)
        self.assertIn("u", df.columns)
        self.assertIn("generation_hours", df.columns)
        self.assertEqual(len(df), 1)
        self.assertEqual(df.iloc[0]["total_generation"], 4784)


class SolarAccessAndParsingTests(unittest.TestCase):
    def test_table_isolation_and_admin_fallback(self):
        all_tables = [
            "json_suzlon_solar",
            "json_suzlon_wind",
            "other_wes_solar",
            "json_suzlon_solar_breakdowndata",
            "installation_summary_solar",
        ]
        mock_cursor = MagicMock()
        mock_cursor.fetchall.return_value = [(t,) for t in all_tables]
        mock_cm = MagicMock()
        mock_cm.__enter__.return_value = mock_cursor

        with patch("solardashboard.data_service.connection.cursor", return_value=mock_cm):
            regular = User(username="json", is_staff=False, is_superuser=False)
            self.assertEqual(get_user_solar_tables(regular), ["json_suzlon_solar"])

            admin = User(username="admin", is_staff=True, is_superuser=True)
            self.assertEqual(
                get_user_solar_tables(admin),
                ["json_suzlon_solar", "other_wes_solar"],
            )

    def test_parse_helpers(self):
        self.assertEqual(parse_date_like("2024-04-01 00:00:00"), date(2024, 4, 1))
        self.assertEqual(parse_date_like("01-Apr-24"), date(2024, 4, 1))
        self.assertIsNone(parse_date_like("Apr Total"))
        self.assertEqual(clean_num("4,784.5%"), 4784.5)
        self.assertEqual(clean_num(None), 0.0)
        self.assertAlmostEqual(to_hours("02:30:00"), 2.5)


class SolarDataServiceTests(unittest.TestCase):
    def test_all_dashboard_apis_handle_sparse_columns_safely(self):
        user = User(username="json", is_staff=False, is_superuser=False)
        sample_rows = [
            {
                "dt": date(2024, 4, 1),
                "site": "Site 1",
                "site_clean": "Site 1",
                "daily_gen": 4784,
                "monthly_gen": 4784,
                "yearly_gen": 4784,
                "daily_plf": None,
                "monthly_plf": 12.5,
                "yearly_plf": 10.2,
                "gen_hours": None,
                "op_hours": None,
                "avail": None,
                "grid_ok": None,
                "gf": None,
                "fm": "00:30:00",
                "s": "00:00:00",
                "u": "00:30:00",
                "weather": "Sunny",
                "breakdown": None,
                "radiation": 5.8,
            }
        ]

        with patch("solardashboard.data_service._fetch_solar_rows", return_value=sample_rows), \
             patch("solardashboard.data_service._load_solar_capacity_lookup", return_value=({}, {})):
            gen = get_solar_generation_data(user)
            self.assertEqual(gen["kpis"]["daily"], 4784.0)
            self.assertEqual(gen["sites"], ["Site 1"])

            plf = get_solar_plf_data(user)
            self.assertEqual(plf["kpis"]["monthly"], 12.5)
            self.assertEqual(plf["plf_quarterly"][0]["quarter"], "Qtr 2")

            summary = get_solar_summary_dashboard_data(user)
            self.assertEqual(summary["status"], "ok")
            self.assertEqual(summary["kpis"]["plf_daily"], 12.5)
            self.assertEqual(len(summary["pie"]), 4)

            wb = get_solar_weather_breakdown_data(user)
            self.assertEqual(wb["kpis"]["fm"], 0.5)
            self.assertEqual(wb["weather_data"][0]["label"], "Sunny")

            by_day = get_solar_generation_by_day_data(user)
            self.assertEqual(by_day["status"], "ok")
            self.assertEqual(by_day["gen_series"], [4784.0])

            trend = get_solar_trend_analysis_data(user)
            self.assertEqual(trend["years"], [2024])
            self.assertEqual(len(trend["radiation_points"]), 1)

            rep = get_solar_generation_report_data(user)
            self.assertEqual(rep["kpis"]["daily_avg"], 4784.0)

            bd = get_solar_overall_breakdown_data(user)
            self.assertEqual(bd["status"], "ok")
            self.assertEqual(bd["weather_table"][0]["condition"], "Sunny")

            grid = get_solar_grid_availability_data(user)
            self.assertEqual(grid["status"], "ok")
            self.assertEqual(grid["kpis"]["plf"], 12.5)
            self.assertEqual(grid["sites"], ["Site 1"])

            factory = RequestFactory()
            req = factory.get("/solar/api/solar-data/")
            req.user = user
            resp = solar_views.api_solar_data(req)
            self.assertEqual(resp.status_code, 200)
            payload = json.loads(resp.content)
            self.assertEqual(payload["kpis"]["daily"], 4784.0)


def _attach_session(req):
    req.session = SessionStore()
    return req


class SolarUnifiedWindFiltersTests(unittest.TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.user = User(username="admin", is_staff=True, is_superuser=True)
        self.opts = {
            "providers": ["Adani", "Tata"],
            "customers": ["Acme", "Beta"],
            "states": ["Gujarat", "Maharashtra"],
            "sites": ["Site A", "Site B"],
            "locations": ["INV-1", "INV-2"],
        }

    def test_filter_context_persists_in_session_and_resets(self):
        with patch("solardashboard.data_service.get_solar_filter_options", return_value=self.opts):
            req = _attach_session(
                self.factory.get(
                    "/solar/solar/",
                    {
                        "date_from": "2024-01-01",
                        "date_to": "2024-12-31",
                        "provider": ["Adani"],
                        "customer": ["Acme"],
                        "state": ["Gujarat"],
                        "site": ["Site A"],
                        "location": ["INV-1"],
                    },
                )
            )
            ctx = get_solar_filter_context(self.user, req)
            self.assertEqual(ctx["date_from"], "2024-01-01")
            self.assertEqual(ctx["date_to"], "2024-12-31")
            self.assertEqual(ctx["selected_providers"], ["Adani"])
            self.assertEqual(ctx["selected_customers"], ["Acme"])
            self.assertEqual(ctx["selected_states"], ["Gujarat"])
            self.assertEqual(ctx["selected_sites"], ["Site A"])
            self.assertEqual(ctx["selected_locations"], ["INV-1"])

            # Navigating to another page with no GET params retains session filters
            req2 = self.factory.get("/solar/solar_plf_dashboard/")
            req2.session = req.session
            ctx2 = get_solar_filter_context(self.user, req2)
            self.assertEqual(ctx2["selected_providers"], ["Adani"])
            self.assertEqual(ctx2["selected_locations"], ["INV-1"])

            # Unchecking all checkboxes in a submitted modal clears only that filter
            req3 = self.factory.get(
                "/solar/solar_plf_dashboard/",
                {"_filter_field": "provider", "customer": ["Acme"]},
            )
            req3.session = req.session
            ctx3 = get_solar_filter_context(self.user, req3)
            self.assertEqual(ctx3["selected_providers"], [])
            self.assertEqual(ctx3["selected_customers"], ["Acme"])

            # clear_filters=1 wipes all session filters
            req4 = self.factory.get("/solar/solar_plf_dashboard/", {"clear_filters": "1"})
            req4.session = req.session
            ctx4 = get_solar_filter_context(self.user, req4)
            self.assertEqual(ctx4["date_from"], "")
            self.assertEqual(ctx4["selected_customers"], [])
            self.assertEqual(ctx4["selected_locations"], [])

    def test_generation_data_does_not_truncate_at_1000_rows(self):
        start = date(2021, 1, 1)
        many_rows = [
            {
                "dt": start + timedelta(days=i),
                "site_clean": "Site A",
                "location_clean": "INV-1",
                "provider_clean": "Adani",
                "customer_clean": "Acme",
                "state_clean": "Gujarat",
                "daily_gen": 100.0,
                "monthly_gen": 0.0,
                "yearly_gen": 0.0,
            }
            for i in range(1200)
        ]
        with patch("solardashboard.data_service._fetch_solar_rows", return_value=many_rows), \
             patch("solardashboard.data_service._load_solar_capacity_lookup", return_value=({}, {})):
            data = get_solar_generation_data(self.user)
            self.assertEqual(data["kpis"]["daily"], 120000.0)
            self.assertEqual(len(data["years"]), 4)
            self.assertEqual(len(data["table_rows"]), 1200)

    def test_fetch_solar_rows_applies_all_wind_style_filters(self):
        mock_cursor = MagicMock()
        mock_cursor.fetchall.return_value = [
            ("2024-01-10", "Site A", "INV-1", "Gujarat", "Acme", "Acme", "Adani", 100.0),
            ("2024-06-15", "Site B", "INV-2", "Maharashtra", "Beta", "Beta", "Tata", 250.0),
        ]
        mock_cursor.description = [
            ("dt",), ("site",), ("location",), ("state",), ("customer",), ("uploaded_by",), ("provider",), ("daily_gen",),
        ]
        mock_cm = MagicMock()
        mock_cm.__enter__.return_value = mock_cursor

        cols = {
            "date": "date",
            "site": "site",
            "location": "location",
            "state": "state",
            "customer": "customer",
            "uploaded_by": "uploaded_by",
            "provider": "provider",
            "daily_gen": "daily_gen",
        }
        with patch("solardashboard.data_service.get_user_solar_tables", return_value=["acme_adani_solar"]), \
             patch("solardashboard.data_service.inspect_solar_table_cols", return_value=cols), \
             patch("solardashboard.data_service._load_solar_state_lookup", return_value=({}, {}, set())), \
             patch("solardashboard.data_service.connection.cursor", return_value=mock_cm):
            rows = _fetch_solar_rows(
                self.user,
                ["daily_gen"],
                date_from="2024-05-01",
                date_to="2024-12-31",
                providers=["Tata"],
                customers=["Beta"],
                states=["Maharashtra"],
                sites=["Site B"],
                locations=["INV-2"],
            )
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["site_clean"], "Site B")
            self.assertEqual(rows[0]["daily_gen"], 250.0)

    def test_all_solar_pages_render_with_unified_wind_filter_bar(self):
        views_to_check = [
            solar_views.solar_dashboard,
            solar_views.solar_summary1,
            solar_views.solar_installation_summary2,
            solar_views.solar_dashboard_genration,
            solar_views.solar_plf_dashboard,
            solar_views.solar_generation_operating,
            solar_views.solar_weather_breakdown_dashboard,
            solar_views.solar_brekdown_genration_whether_dashboard,
            solar_views.solar_generation_by_day,
            solar_views.solar_trend_analysis,
            solar_views.solar_summary_dashboard,
            solar_views.solar_generation_report,
            solar_views.solar_overall_breakdown_analysis,
            solar_views.solar_grid_and_plant,
            solar_views.solar_plant_availability,
            solar_views.solar_grid_availability,
        ]
        empty_summary = {
            "data": {"capacity_by_state": [], "land_type_by_state": [], "solar_generation": [], "power_sale": []},
            "table_exists": False,
            "table_name": "installation_summary_solar",
        }
        empty_summary2 = {
            "data": json.dumps({"power_sale_labels": [], "power_sale_counts": [], "land_labels": [], "land_counts": []}),
            "solar_locations": [],
            "oem_breakup": [],
            "no_data": True,
            "no_data_msg": "No data",
        }
        with patch("solardashboard.data_service.get_solar_filter_options", return_value=self.opts), \
             patch("solardashboard.data_service._fetch_solar_rows", return_value=[]), \
             patch("solardashboard.views.get_solar_summary1_data", return_value=empty_summary), \
             patch("solardashboard.views.get_solar_installation_summary2_data", return_value=empty_summary2):
            for view_fn in views_to_check:
                req = _attach_session(self.factory.get("/solar/"))
                req.user = self.user
                resp = view_fn(req)
                self.assertEqual(resp.status_code, 200, f"{view_fn.__name__} failed")
                html = resp.content.decode("utf-8")
                for modal_id in (
                    "solarDateRangeModal",
                    "solarProviderModal",
                    "solarCustomerModal",
                    "solarStateModal",
                    "solarSiteModal",
                    "solarLocationModal",
                ):
                    self.assertIn(modal_id, html, f"{modal_id} missing in {view_fn.__name__}")

    def test_filter_options_deduplicate_case_and_skip_empty_tables(self):
        mock_cursor = MagicMock()

        def fake_execute(sql, params=None):
            if "json_wes_solar" in sql and "LIMIT 1" in sql:
                mock_cursor.fetchone.return_value = None
                mock_cursor.fetchall.return_value = []
            elif "json_suzlon_solar" in sql and "LIMIT 1" in sql:
                mock_cursor.fetchone.return_value = (1,)
            elif "DISTINCT `provider`" in sql:
                mock_cursor.fetchall.return_value = [("suzlon",), ("Suzlon",)]
            elif "DISTINCT `site`" in sql:
                mock_cursor.fetchall.return_value = [("site alpha",), ("Site Alpha",)]
            elif "DISTINCT `location`" in sql:
                mock_cursor.fetchall.return_value = [("inv-1",), ("INV-1",)]
            elif "DISTINCT `state`" in sql:
                mock_cursor.fetchall.return_value = [("gujarat",), ("Gujarat",)]
            elif "DISTINCT `uploaded_by`" in sql:
                mock_cursor.fetchall.return_value = [("json",), ("Json",)]
            else:
                mock_cursor.fetchall.return_value = []

        mock_cursor.execute.side_effect = fake_execute
        mock_cm = MagicMock()
        mock_cm.__enter__.return_value = mock_cursor

        cols = {
            "date": "date",
            "site": "site",
            "location": "location",
            "state": "state",
            "customer": None,
            "uploaded_by": "uploaded_by",
            "provider": "provider",
        }
        with patch("solardashboard.data_service.get_user_solar_tables", return_value=["json_suzlon_solar", "json_wes_solar"]), \
             patch("solardashboard.data_service.inspect_solar_table_cols", return_value=cols), \
             patch("solardashboard.data_service._load_solar_state_lookup", return_value=({}, {}, set())), \
             patch("solardashboard.data_service.connection.cursor", return_value=mock_cm):
            opts = get_solar_filter_options(self.user)
            self.assertEqual(opts["providers"], ["Suzlon"])
            self.assertEqual(opts["customers"], ["Json"])
            self.assertEqual(opts["sites"], ["Site Alpha"])
            self.assertEqual(opts["states"], ["Gujarat"])
            self.assertEqual(opts["locations"], ["INV-1"])


class SolarWindSeparationTests(unittest.TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.user = User(username="json", is_staff=False, is_superuser=False)

    def test_energy_context_persists_across_shared_routes(self):
        req = _attach_session(self.factory.get("/solar/solar/"))
        self.assertEqual(resolve_energy_context(req), "solar")
        self.assertEqual(get_base_template("solar"), "basesolar.html")

        # Shared route with no ?energy= param inherits solar from session
        req_shared = self.factory.get("/customer/scada-data/")
        req_shared.session = req.session
        self.assertEqual(resolve_energy_context(req_shared), "solar")

        # Explicit ?energy=wind switches back to wind
        req_wind = self.factory.get("/customer/scada-data/", {"energy": "wind"})
        req_wind.session = req.session
        self.assertEqual(resolve_energy_context(req_wind), "wind")
        self.assertEqual(get_base_template("wind"), "basewind.html")

    def test_scada_and_pm_isolate_solar_ui_and_history(self):
        empty_page = MagicMock()
        empty_page.object_list = []
        empty_page.paginator = MagicMock(count=0, num_pages=1, ELLIPSIS="...")
        empty_page.number = 1
        empty_page.start_index = 0
        empty_page.end_index = 0
        empty_page.has_previous = False
        empty_page.has_next = False
        empty_page.page_range_elided = []
        empty_page.per_page_value = 10

        with patch("customer_dashboard.scada_views.ScadaProvider.objects.all", return_value=[]), \
             patch("customer_dashboard.scada_views.history_page", return_value=empty_page) as mock_scada_hist:
            req_s = _attach_session(self.factory.get("/customer/scada-data/", {"energy": "solar"}))
            req_s.user = self.user
            resp_s = scada_views.scada_data(req_s)
            self.assertEqual(resp_s.status_code, 200)
            mock_scada_hist.assert_called_with(req_s, "s_scada")
            html_s = resp_s.content.decode("utf-8")
            self.assertIn("Solar SCADA Intelligence", html_s)
            self.assertIn("Solar Plant SCADA (Auto-Detect)", html_s)
            self.assertIn("solar_dashboard_genration", html_s)

            req_w = _attach_session(self.factory.get("/customer/scada-data/", {"energy": "wind"}))
            req_w.user = self.user
            resp_w = scada_views.scada_data(req_w)
            self.assertEqual(resp_w.status_code, 200)
            mock_scada_hist.assert_called_with(req_w, "scada")
            html_w = resp_w.content.decode("utf-8")
            self.assertIn("INOX - Sadla", html_w)
            self.assertIn("wind_generation_kwh", html_w)

        with patch("customer_dashboard.pm_views.history_page", return_value=empty_page) as mock_pm_hist:
            req_pm_s = _attach_session(self.factory.get("/customer/pm-intelligence/", {"energy": "solar"}))
            req_pm_s.user = self.user
            resp_pm_s = pm_views.pm_data(req_pm_s)
            self.assertEqual(resp_pm_s.status_code, 200)
            mock_pm_hist.assert_called_with(req_pm_s, "s_pm")
            html_pm_s = resp_pm_s.content.decode("utf-8")
            self.assertIn("Solar Preventive Maintenance Intelligence", html_pm_s)
            self.assertIn("solar_dashboard_genration", html_pm_s)

    def test_open_access_pm_report_and_breakdown_stay_in_solar(self):
        req_calc = _attach_session(self.factory.get("/open_access/calculator/", {"energy": "solar"}))
        req_calc.user = self.user
        resp_calc = oa_views.calculator_view(req_calc)
        self.assertEqual(resp_calc.status_code, 200)
        html_calc = resp_calc.content.decode("utf-8")
        self.assertIn("solar_dashboard_genration", html_calc)
        self.assertIn('id="btn-type-solar"', html_calc)

        mock_qs = MagicMock()
        mock_qs.count.return_value = 0
        mock_qs.filter.return_value = mock_qs
        mock_qs.order_by.return_value = mock_qs
        mock_qs.__len__.return_value = 0
        mock_qs.__getitem__.return_value = []
        mock_qs.aggregate.return_value = {"avg_saving": 0.0, "total_savings": 0.0}
        with patch("open_access.views.CalculationRecord.objects.filter", return_value=mock_qs):
            req_hist = _attach_session(self.factory.get("/open_access/history/", {"energy": "solar"}))
            req_hist.user = self.user
            resp_hist = oa_views.calculation_history(req_hist)
            self.assertEqual(resp_hist.status_code, 200)
            html_hist = resp_hist.content.decode("utf-8")
            self.assertIn("solar_dashboard_genration", html_hist)
            mock_qs.filter.assert_any_call(plant_type="solar")

        mock_cursor = MagicMock()
        mock_cursor.fetchall.return_value = []
        mock_cm = MagicMock()
        mock_cm.__enter__.return_value = mock_cursor
        with patch("customer_dashboard.views.connection.cursor", return_value=mock_cm):
            req_pm_rep = _attach_session(self.factory.get("/customer/user_pm_report_dashboard", {"energy": "solar"}))
            req_pm_rep.user = self.user
            resp_pm_rep = cust_views.user_pm_report_dashboard(req_pm_rep)
            self.assertEqual(resp_pm_rep.status_code, 200)
            self.assertIn("solar_dashboard_genration", resp_pm_rep.content.decode("utf-8"))

        mock_bd_cursor = MagicMock()
        mock_bd_cursor.fetchall.return_value = []
        mock_bd_cm = MagicMock()
        mock_bd_cm.__enter__.return_value = mock_bd_cursor
        with patch("customer_dashboard.views.connection.cursor", return_value=mock_bd_cm):
            req_bd = _attach_session(self.factory.get("/customer/solar-breakdown-analysis/"))
            req_bd.user = self.user
            resp_bd = cust_views.solar_breakdown_analysis(req_bd)
            self.assertEqual(resp_bd.status_code, 200)
            html_bd = resp_bd.content.decode("utf-8")
            self.assertIn("solar_dashboard_genration", html_bd)

    def test_solar_all_tables_unrestricted_and_paginated(self):
        import json
        from datetime import date, timedelta
        from solardashboard import data_service, views as solar_views

        fake_rows = [
            {
                "dt": date(2025, 1, 1) + timedelta(days=i),
                "site_clean": f"Site_{i % 3}",
                "daily_gen": 100.0 + i,
                "monthly_gen": 3000.0,
                "yearly_gen": 36000.0,
                "daily_plf": 22.5,
                "monthly_plf": 21.0,
                "plant_avail": 98.5,
                "grid_ok": 99.1,
                "gen_hours": 11.5,
                "op_hours": 12.5,
                "gf": 0,
                "fm": 0,
                "s": 0,
                "u": 0,
            }
            for i in range(600)
        ]

        with patch("solardashboard.data_service._fetch_solar_rows", return_value=fake_rows), \
             patch("solardashboard.data_service._load_solar_capacity_lookup", return_value=({}, {})):
            exec_data = data_service.get_solar_executive_dashboard_data(self.user)
            self.assertEqual(len(exec_data["recent_rows"]), 600)
            self.assertIn("recent_rows_json", exec_data)
            self.assertEqual(len(json.loads(exec_data["recent_rows_json"])), 600)

            avail_data = data_service.get_solar_grid_availability_data(self.user)
            self.assertEqual(len(avail_data["table_rows"]), 600)

            op_data = data_service.get_solar_generation_operating_data(self.user)
            self.assertEqual(len(op_data["table_rows"]), 600)
            self.assertGreater(op_data["kpis"]["utilization_pct"], 0)
            self.assertEqual(len(op_data["site_summary"]), 3)

            sum_data = data_service.get_solar_summary_dashboard_data(self.user)
            self.assertEqual(len(sum_data["table_rows"]), 600)
            self.assertEqual(len(sum_data["site_summary"]), 3)
            self.assertGreater(sum_data["kpis"]["total_gen_hours"], 0)

            plf_data = data_service.get_solar_plf_data(self.user)
            self.assertEqual(len(plf_data["table_rows"]), 600)
            self.assertEqual(len(plf_data["site_summary"]), 3)
            self.assertEqual(plf_data["kpis"]["peak_daily"], 22.5)

            rep_data = data_service.get_solar_generation_report_data(self.user)
            self.assertGreater(rep_data["kpis"]["total_generation"], 0)
            self.assertEqual(rep_data["kpis"]["total_records"], 600)

            day_data = data_service.get_solar_generation_by_day_data(self.user)
            self.assertEqual(day_data["status"], "ok")
            self.assertGreater(day_data["kpis"]["avg_daily_gen"], 0)

        mock_cursor = MagicMock()
        mock_cursor.fetchall.return_value = []
        mock_cm = MagicMock()
        mock_cm.__enter__.return_value = mock_cursor

        with patch("solardashboard.views.get_solar_filter_context", return_value={}), \
             patch("solardashboard.data_service._fetch_solar_rows", return_value=fake_rows), \
             patch("solardashboard.data_service.connection.cursor", return_value=mock_cm):
            for view_fn, path, markers in [
                (solar_views.solar_dashboard, "/solar/", ["recentPagination", "SolarTablePaginator"]),
                (solar_views.solar_dashboard_genration, "/solar_dashboard_genration", ["genPagination", "SolarTablePaginator"]),
                (solar_views.solar_grid_availability, "/solar_grid_availability/", ["availPagination", "kpi-healthy-days", "bar-avail", "SolarTablePaginator"]),
                (solar_views.solar_generation_operating, "/solar_generation_operating/", ["hoursLogPagination", "siteHoursChart", "kpi-util", "SolarTablePaginator"]),
                (solar_views.solar_summary_dashboard, "/solar_summary_dashboard/", ["sumLogPagination", "siteHealthChart", "kpi-downtime", "SolarTablePaginator"]),
                (solar_views.solar_plf_dashboard, "/solar_plf_dashboard/", ["plfLogPagination", "plfSiteChart", "kpiPeak", "SolarTablePaginator"]),
                (solar_views.solar_generation_report, "/solar_generation_report/", ["kpi-total", "yoyBadge", "pivotPagButtons"]),
                (solar_views.solar_generation_by_day, "/solar_generation_by_day/", ["dayLogPagination", "kpi-forecast-gen", "SolarTablePaginator"]),
                (solar_views.solar_summary1, "/solar_summary1", ["lengthChange: true", "simple_numbers"]),
                (solar_views.solar_installation_summary2, "/solar_installation_summary2/", ["lengthChange: true", "simple_numbers"]),
            ]:
                req = _attach_session(self.factory.get(path))
                req.user = self.user
                resp = view_fn(req)
                self.assertEqual(resp.status_code, 200)
                html = resp.content.decode("utf-8")
                for marker in markers:
                    self.assertIn(marker, html)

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


class SolarPRSpecificYieldCUFTests(unittest.TestCase):
    def setUp(self):
        self.user = User(username="solar_user", is_staff=False, is_superuser=False)
        self.factory = RequestFactory()

    def test_pr_specific_yield_and_cuf_with_derived_capacity(self):
        rows = [
            {
                "dt": date(2025, 11, 10),
                "site_clean": "Zaheerabad",
                "location_clean": "Z17",
                "daily_gen": 11990.0,
                "monthly_gen": 11990.0,
                "yearly_gen": 11990.0,
                "daily_plf": 16.6528,
                "monthly_plf": 15.0,
                "yearly_plf": 14.0,
                "tilted_radiation": "6.82",
                "horizontal_radiation": "5.72",
                "radiation": "5.72",
            },
            {
                "dt": date(2025, 11, 9),
                "site_clean": "Zaheerabad",
                "location_clean": "Z17",
                "daily_gen": 6210.0,
                "monthly_gen": 18200.0,
                "yearly_gen": 18200.0,
                "daily_plf": 8.625,
                "monthly_plf": 12.0,
                "yearly_plf": 13.5,
                "tilted_radiation": "3,44",  # comma decimal typo -> 3.44
                "horizontal_radiation": "3.11",
                "radiation": "3.11",
            },
            {
                "dt": date(2025, 11, 8),
                "site_clean": "Zaheerabad",
                "location_clean": "Z17",
                "daily_gen": 9000.0,
                "monthly_gen": 27200.0,
                "yearly_gen": 27200.0,
                "daily_plf": 12.5,
                "monthly_plf": 12.5,
                "yearly_plf": 13.0,
                "tilted_radiation": "s",  # invalid -> falls back to horizontal 4.5
                "horizontal_radiation": "4.5",
                "radiation": "4.5",
            },
        ]

        with patch("solardashboard.data_service._fetch_solar_rows", return_value=rows), \
             patch("solardashboard.data_service._load_solar_capacity_lookup", return_value=({}, {})):
            gen = get_solar_generation_data(self.user)
            k = gen["kpis"]
            self.assertAlmostEqual(k["installed_capacity_kwp"], 3000.0, places=1)
            self.assertEqual(k["capacity_source"], "derived_from_plf")
            # Specific Yield = (11990 + 6210 + 9000) / 3000 = 27200 / 3000 = 9.07
            self.assertAlmostEqual(k["specific_yield"], 9.07, places=2)
            # Energy-weighted PR = 27200 / (3000 * (6.82 + 3.44 + 4.5)) * 100 = 61.43%
            self.assertAlmostEqual(k["pr"], 61.43, places=1)
            self.assertEqual(k["pr_source"], "Tilted (POA)")
            self.assertEqual(k["pr_records"], 3)
            self.assertAlmostEqual(gen["table_rows"][0]["pr"], 58.60, places=1)
            self.assertAlmostEqual(gen["table_rows"][1]["pr"], 60.17, places=1)
            self.assertAlmostEqual(gen["table_rows"][2]["pr"], 66.67, places=1)

            plf = get_solar_plf_data(self.user)
            pk = plf["kpis"]
            # CUF = 27200 / (3000 * 3 * 24) * 100 = 12.59%
            self.assertAlmostEqual(pk["cuf"], 12.59, places=2)
            self.assertEqual(pk["cuf_total_hours"], 72)
            self.assertAlmostEqual(pk["cuf_capacity_kwp"], 3000.0, places=1)
            self.assertEqual(pk["capacity_source"], "derived_from_plf")
            self.assertAlmostEqual(plf["table_rows"][0]["cuf"], 16.65, places=2)

    def test_explicit_installation_summary_capacity_overrides_derivation(self):
        rows = [
            {
                "dt": date(2025, 11, 10),
                "site_clean": "Site A",
                "location_clean": "INV-1",
                "daily_gen": 1000.0,
                "monthly_gen": 1000.0,
                "yearly_gen": 1000.0,
                "daily_plf": 20.0,
                "tilted_radiation": 5.0,
            }
        ]
        # Explicit 0.5 MW = 500 kWp
        with patch("solardashboard.data_service._fetch_solar_rows", return_value=rows), \
             patch("solardashboard.data_service._load_solar_capacity_lookup", return_value=({"inv-1": 500.0}, {})):
            gen = get_solar_generation_data(self.user)
            self.assertEqual(gen["kpis"]["capacity_source"], "installation_summary")
            self.assertEqual(gen["kpis"]["installed_capacity_kwp"], 500.0)
            self.assertEqual(gen["kpis"]["specific_yield"], 2.0)  # 1000 / 500
            self.assertEqual(gen["kpis"]["pr"], 40.0)  # 1000 / (500 * 5) * 100

            plf = get_solar_plf_data(self.user)
            self.assertAlmostEqual(plf["kpis"]["cuf"], 8.33, places=2)  # 1000 / (500 * 24) * 100

    def test_energy_and_plf_templates_render_new_kpi_cards(self):
        opts = {
            "providers": [],
            "customers": [],
            "states": [],
            "sites": [],
            "locations": [],
        }
        with patch("solardashboard.data_service.get_solar_filter_options", return_value=opts):
            req_energy = _attach_session(self.factory.get("/solar_dashboard_genration"))
            req_energy.user = self.user
            html_energy = solar_views.solar_dashboard_genration(req_energy).content.decode("utf-8")
            self.assertIn("kpiPR", html_energy)
            self.assertIn("kpiSpecificYield", html_energy)
            self.assertIn("Performance Ratio (PR)", html_energy)
            self.assertIn("Specific Yield", html_energy)

            req_plf = _attach_session(self.factory.get("/solar_plf_dashboard/"))
            req_plf.user = self.user
            html_plf = solar_views.solar_plf_dashboard(req_plf).content.decode("utf-8")
            self.assertIn("kpiCUF", html_plf)
            self.assertIn("CUF (%)", html_plf)
