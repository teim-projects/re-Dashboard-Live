import json
import warnings
from datetime import date
import pandas as pd
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from django.contrib.auth.models import AnonymousUser, User
from django.http import Http404
from django.test import RequestFactory
from django.template.loader import render_to_string

from customer_dashboard.views import (
    _build_breakdown_management_visuals,
    _build_breakdown_hours_dashboard_data,
    _breakdown_analysis,
    _breakdown_provider_from_table,
    _canonical_overall_breakdown_context,
    _breakdown_column,
    _build_analysis_scope_filters,
    _duration_hours_from_bounds,
    _duration_hours_until_now,
    _fill_missing_solar_scope_column,
    _latest_breakdown_table,
    _paginate_breakdown_alerts,
    _apply_analysis_scope_filters,
    _predictive_analysis_cache_key,
    _attach_predictive_component_names,
    _prescriptive_analysis_csv_response,
    _predictive_analysis_csv_response,
    _recurrence_analysis_cache_key,
    _selected_energy_type,
    _user_breakdown_tables,
    _user_breakdown_tables_for_energy_type,
    _user_wind_breakdown_tables,
    breakdown_classification_results,
    parse_time_to_hours,
)
from customer_dashboard.ml_utils import (
    BreakdownMLAnalyzer,
    _window_tfidf_similarities,
    build_consecutive_breakdown_episodes,
    detect_extended_breakdowns,
)
from customer_dashboard.predictive_analysis import (
    analyze_predictive_failures,
    build_prescriptive_visualizations,
    build_predictive_visualizations,
    build_predictive_training_data,
)
from customer_dashboard.solar_analysis import (
    build_solar_breakdown_episodes,
    build_solar_recurrence_visualizations,
    build_solar_prescriptive_visualizations,
    build_solar_prescriptions,
    build_solar_visualization_context,
    calculate_solar_financial_exposure,
    filter_solar_reliability_episodes,
    filter_solar_repeated_episodes,
    solar_dataset_end_dates,
    summarize_solar_episodes,
)
from customer_dashboard.recurrence_risk import (
    analyze_recurrence_risk,
    filter_recurrence_events,
    summarize_recurrence_details,
    summarize_risk_groups,
    summarize_wtg_risk,
)


class BreakdownClassificationResultsAccessTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_customer_cannot_access_classification_summary(self):
        request = self.factory.get(
            "/customer/breakdown-classification/",
            {"table": "customer_provider_wind_breakdowndata"},
        )
        request.user = User(username="customer", is_staff=False)

        with self.assertRaises(Http404):
            breakdown_classification_results(request)

    def test_anonymous_user_is_redirected_to_login(self):
        request = self.factory.get(
            "/customer/breakdown-classification/",
            {"table": "customer_provider_wind_breakdowndata"},
        )
        request.user = AnonymousUser()

        response = breakdown_classification_results(request)

        self.assertEqual(response.status_code, 302)


class BreakdownTableSelectionTests(SimpleTestCase):
    def test_selected_energy_session_is_authoritative_for_breakdown_context(self):
        query_request = RequestFactory().get(
            "/customer/breakdown_analysis",
            {"energy_type": "solar"},
        )
        query_request.session = {"selected_energy_type": "wind"}
        session_request = RequestFactory().get("/customer/breakdown_analysis")
        session_request.session = {"selected_energy_type": "solar"}
        query_only_request = RequestFactory().get(
            "/customer/breakdown_analysis",
            {"energy_type": "solar"},
        )

        self.assertEqual(_selected_energy_type(query_request), "wind")
        self.assertEqual(query_request.session["selected_energy_type"], "wind")
        self.assertEqual(_selected_energy_type(session_request), "solar")
        self.assertEqual(_selected_energy_type(query_only_request), "solar")

    def test_solar_analysis_variants_use_independent_templates_and_override_wind_session(self):
        cases = (
            (False, None, "solar_breakdown_analysis.html"),
            (True, None, "solar_recurrence_risk.html"),
            (False, "predictive", "solar_predictive_analysis.html"),
            (False, "prescriptive", "solar_prescriptive_analysis.html"),
        )

        for recurrence_only, default_btype, expected_template in cases:
            with self.subTest(template=expected_template):
                request = RequestFactory().get("/solar-analysis/")
                request.user = SimpleNamespace(username="test_user")
                request.session = {"selected_energy_type": "wind"}
                cursor_context = MagicMock()
                cursor_context.__enter__.return_value.fetchall.return_value = []
                response = object()

                with patch(
                    "customer_dashboard.views.connection",
                    SimpleNamespace(
                        cursor=MagicMock(return_value=cursor_context),
                    ),
                ), patch(
                    "customer_dashboard.views.render",
                    return_value=response,
                ) as render:
                    result = _breakdown_analysis(
                        request,
                        recurrence_only=recurrence_only,
                        default_btype=default_btype,
                        energy_type_override="solar",
                    )

                self.assertIs(result, response)
                self.assertEqual(render.call_args.args[1], expected_template)
                self.assertEqual(render.call_args.args[2]["energy_type"], "solar")
                self.assertEqual(request.session["selected_energy_type"], "solar")

    def test_selects_breakdown_tables_for_all_providers_of_only_the_user(self):
        table_names = [
            "test_user_provider_a_wind_breakdowndata",
            "test_user_provider_b_solar_breakdowndata",
            "other_user_provider_a_wind_breakdowndata",
            "test_user_wind",
        ]

        self.assertEqual(
            [
                table for table in _user_breakdown_tables(table_names, "TEST_USER")
                if table.lower().endswith("_breakdowndata")
            ],
            table_names[:2],
        )

    def test_selects_table_with_most_recent_upload_metadata(self):
        table_names = [
            "test_user_provider_a_wind_breakdowndata",
            "test_user_provider_z_wind_breakdowndata",
        ]
        latest_table = table_names[0]

        with patch(
            "customer_dashboard.views.UploadMetadata.objects.filter"
        ) as filter_metadata:
            filter_metadata.return_value.order_by.return_value.first.return_value = (
                SimpleNamespace(table_name=latest_table)
            )

            selected = _latest_breakdown_table(table_names)

        self.assertEqual(selected, latest_table)
        filter_metadata.assert_called_once_with(table_name__in=table_names)

    def test_falls_back_to_sorted_table_when_no_upload_metadata_exists(self):
        table_names = [
            "test_user_provider_a_wind_breakdowndata",
            "test_user_provider_z_wind_breakdowndata",
        ]

        with patch(
            "customer_dashboard.views.UploadMetadata.objects.filter"
        ) as filter_metadata:
            filter_metadata.return_value.order_by.return_value.first.return_value = None

            selected = _latest_breakdown_table(table_names)

        self.assertEqual(selected, table_names[-1])


class BreakdownAlertPaginationTests(SimpleTestCase):
    def test_paginates_alerts_and_preserves_analysis_filters(self):
        request = RequestFactory().get(
            "/customer/breakdown_analysis",
            {
                "btype": "extended",
                "threshold": "1_week",
                "alert_page": "3",
            },
        )
        request.resolver_match = SimpleNamespace(url_name="breakdown_analysis")
        alerts = [{"date": f"event-{index}"} for index in range(123)]

        page_alerts, page_obj, query = _paginate_breakdown_alerts(request, alerts)

        self.assertEqual(len(page_alerts), 10)
        self.assertEqual(page_obj.number, 3)
        self.assertEqual(page_alerts[0]["date"], "event-20")
        self.assertIn("btype=extended", query)
        self.assertIn("threshold=1_week", query)
        self.assertNotIn("alert_page", query)

        for template_name in (
            "breakdown_analysis.html",
            "solar_breakdown_analysis.html",
        ):
            rendered = render_to_string(
                template_name,
                {
                    "request": request,
                    "btype": "extended",
                    "energy_type": "wind",
                    "alerts": page_alerts,
                    "alert_page_obj": page_obj,
                    "alert_page_query": query,
                    "threshold_options": [],
                    "threshold_display": "1 Week",
                },
            )
            self.assertIn("<th>Duration (h)</th>", rendered)
            self.assertIn("<td>21</td>", rendered)
            self.assertIn("alert_page=2", rendered)
            self.assertIn("alert_page=4", rendered)
            self.assertIn("Showing 21", rendered)

        repetitive_request = RequestFactory().get(
            "/customer/breakdown_analysis",
            {"btype": "repetitive", "alert_page": "1"},
        )
        repetitive_request.resolver_match = SimpleNamespace(
            url_name="breakdown_analysis"
        )
        repetitive_alerts = [
            {
                "machine": "WTG-1",
                "provider_label": "OEM A",
                "message": "Bearing failure repeated",
                "date": f"2025-01-{index:02d}",
                "previous_date": "2025-01-01",
                "day_gap": index - 1,
                "similarity": 0.9,
                "severity": "High",
            }
            for index in range(1, 12)
        ]
        repetitive_page, repetitive_page_obj, repetitive_query = (
            _paginate_breakdown_alerts(repetitive_request, repetitive_alerts)
        )
        repetitive_rendered = render_to_string(
            "breakdown_analysis.html",
            {
                "request": repetitive_request,
                "btype": "repetitive",
                "energy_type": "wind",
                "alerts": repetitive_page,
                "alert_page_obj": repetitive_page_obj,
                "alert_page_query": repetitive_query,
            },
        )
        self.assertIn("<th>Breakdown details</th>", repetitive_rendered)
        self.assertIn("<th>Severity</th>", repetitive_rendered)
        self.assertIn("alert_page=2", repetitive_rendered)


class BreakdownDashboardCacheTests(SimpleTestCase):
    @patch("customer_dashboard.views._load_breakdown_analysis_table")
    @patch("customer_dashboard.views._breakdown_analysis_cache_key")
    @patch("customer_dashboard.views.cache.get")
    @patch("customer_dashboard.views.render")
    @patch("customer_dashboard.views._latest_breakdown_table")
    def test_cached_repetitive_and_extended_pages_skip_data_loading(
        self,
        latest_table,
        render,
        cache_get,
        cache_key,
        load_table,
    ):
        table_name = "test_user_provider_wind_breakdowndata"
        cursor_context = MagicMock()
        cursor_context.__enter__.return_value.fetchall.return_value = [
            (table_name,),
        ]
        latest_table.return_value = table_name
        response = object()
        render.return_value = response
        cached_alerts = [{"machine": "WTG-1", "date": "2025-01-01"}]

        for btype, query in (
            ("repetitive", {"btype": "repetitive"}),
            ("repetitive", {"btype": "repetitive", "from": "2025-01-01"}),
            ("extended", {"btype": "extended", "threshold": "p90"}),
        ):
            with self.subTest(btype=btype):
                context = {"alerts": cached_alerts, "btype": btype}
                cache_get.return_value = {
                    "context": context,
                    "all_alerts": cached_alerts,
                }
                request = RequestFactory().get(
                    "/customer/breakdown_analysis/",
                    query,
                )
                request.user = SimpleNamespace(username="test_user")
                request.session = {}

                with patch(
                    "customer_dashboard.views.connection",
                    SimpleNamespace(
                        cursor=MagicMock(return_value=cursor_context)
                    ),
                ):
                    result = _breakdown_analysis(request)

                self.assertIs(result, response)
                self.assertEqual(request.session["bd_alerts"], cached_alerts)
                self.assertEqual(render.call_args.args[2], context)

        load_table.assert_not_called()
        self.assertEqual(cache_get.call_count, 3)
        variants = [
            call.args[2]
            for call in cache_key.call_args_list
        ]
        self.assertEqual(len(set(variants)), 3)


class BreakdownManagementVisualsTests(SimpleTestCase):
    def test_repetitive_overview_aggregates_months_components_and_severity(self):
        visuals = _build_breakdown_management_visuals([
            {
                "machine": "WTG-1",
                "date": "2025-01-03",
                "severity": "Critical",
                "day_gap": 2,
                "duration_hours": 2,
                "standard_component": "Gearbox",
            },
            {
                "machine": "WTG-1",
                "date": "2025-02-04",
                "severity": "High",
                "day_gap": 4,
                "duration_hours": 4,
                "standard_component": "Gearbox",
                "rds_code": "MDK20",
            },
            {
                "machine": "WTG-2",
                "date": "invalid",
                "severity": "Low",
            },
        ], "repetitive")

        self.assertEqual(
            visuals["management_monthly_data"],
            [
                {"label": "Jan 2025", "count": 1},
                {"label": "Feb 2025", "count": 1},
            ],
        )
        self.assertEqual(visuals["management_asset_data"][0]["label"], "WTG-1")
        self.assertEqual(visuals["management_component_data"][0]["label"], "Gearbox")
        self.assertEqual(
            visuals["management_component_data"][0]["dates"],
            ["2025-01-03", "2025-02-04"],
        )
        self.assertEqual(
            visuals["management_kpis"]["average_repeat_gap_days"],
            3.0,
        )
        self.assertEqual(
            visuals["management_kpis"]["mean_time_to_repair_hours"],
            3.0,
        )
        self.assertEqual(
            visuals["management_kpis"]["mean_time_between_failures_days"],
            3.0,
        )
        self.assertEqual(
            [row["label"] for row in visuals["management_severity_data"]],
            ["Critical", "High", "Low"],
        )

    def test_extended_overview_uses_recorded_alert_hours_and_duration_bands(self):
        visuals = _build_breakdown_management_visuals([
            {
                "machine": "WTG-1",
                "date": "2025-01-03",
                "duration_hours": 24,
                "component": "Gearbox",
            },
            {
                "machine": "WTG-1",
                "date": "2025-01-10",
                "duration_hours": 168,
                "component": "Gearbox",
            },
            {
                "machine": "WTG-2",
                "date": "2025-02-04",
                "duration_hours": 800,
                "component": "Pitch",
            },
        ], "extended")

        self.assertEqual(
            visuals["management_kpis"]["recorded_duration_hours"],
            992.0,
        )
        self.assertEqual(
            visuals["management_kpis"]["average_duration_hours"],
            330.7,
        )
        self.assertEqual(
            visuals["management_kpis"]["mean_time_to_repair_hours"],
            330.7,
        )
        self.assertEqual(visuals["management_asset_data"][0]["label"], "WTG-2")
        self.assertEqual(
            visuals["management_duration_data"],
            [
                {"label": "1-7 days", "count": 1},
                {"label": "7-30 days", "count": 1},
                {"label": "Over 30 days", "count": 1},
            ],
        )

    def test_extended_mtbf_uses_uptime_between_same_asset_events(self):
        visuals = _build_breakdown_management_visuals([
            {
                "machine": "WTG-1",
                "provider_label": "OEM A",
                "date": "2025-01-01",
                "end_date": "2025-01-02",
                "duration_hours": 24,
            },
            {
                "machine": "WTG-1",
                "provider_label": "OEM A",
                "date": "2025-01-10",
                "end_date": "2025-01-10",
                "duration_hours": 8,
            },
            {
                "machine": "WTG-2",
                "provider_label": "OEM A",
                "date": "2025-01-01",
                "end_date": "2025-01-01",
                "duration_hours": 10,
            },
        ], "extended")

        self.assertEqual(
            visuals["management_kpis"]["mean_time_between_failures_days"],
            8.0,
        )


class BreakdownMLAnalyzerSchemaTests(SimpleTestCase):
    def test_optimized_similarity_matches_window_local_tfidf(self):
        remarks = [
            "gearbox oil temperature high",
            "gearbox oil pressure",
            "brake failure",
            "a the",
        ]
        vectorizer = BreakdownMLAnalyzer().vectorizer
        tokenized = [vectorizer.build_analyzer()(remark) for remark in remarks]
        expected_matrix = vectorizer.fit_transform(remarks)
        from sklearn.metrics.pairwise import cosine_similarity

        expected = cosine_similarity(expected_matrix[-1], expected_matrix[:-1])[0]
        actual = _window_tfidf_similarities(tokenized[:-1], tokenized[-1])

        self.assertEqual(len(actual), len(expected))
        for actual_similarity, expected_similarity in zip(actual, expected):
            self.assertAlmostEqual(actual_similarity, expected_similarity)

    def test_stopword_only_remarks_do_not_crash_repetition_analysis(self):
        analyzer = BreakdownMLAnalyzer(similarity_threshold=0.6, days_window=8)
        analyzer.load_dataframe(pd.DataFrame([
            {
                "gen_date": "2025-01-01",
                "loc_no": "WTG-1",
                "breakdown_remarks": "a the in",
            },
            {
                "gen_date": "2025-01-03",
                "loc_no": "WTG-1",
                "breakdown_remarks": "or as if",
            },
        ]))

        self.assertEqual(analyzer.detect_repetitions(), [])

    def test_repetitions_are_scoped_to_provider_when_wtg_numbers_overlap(self):
        analyzer = BreakdownMLAnalyzer(similarity_threshold=0.6, days_window=8)
        analyzer.load_dataframe(pd.DataFrame([
            {
                "gen_date": "2025-01-01",
                "loc_no": "WTG-1",
                "provider": "OEM A",
                "breakdown_remarks": "gearbox oil temperature high",
                "duration_hours": 2,
            },
            {
                "gen_date": "2025-01-02",
                "loc_no": "WTG-1",
                "provider": "OEM B",
                "breakdown_remarks": "gearbox oil temperature high",
            },
            {
                "gen_date": "2025-01-03",
                "loc_no": "WTG-1",
                "provider": "OEM A",
                "breakdown_remarks": "gearbox oil temperature high",
                "duration_hours": 6,
            },
        ]))

        alerts = analyzer.detect_repetitions()

        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["provider_label"], "OEM A")
        self.assertEqual(alerts[0]["date"], "2025-01-03")
        self.assertEqual(alerts[0]["duration_hours"], 6)

    def test_analysis_uses_canonical_headers_and_attaches_taxonomy(self):
        analyzer = BreakdownMLAnalyzer(similarity_threshold=0.6, days_window=8)
        analyzer.load_dataframe(pd.DataFrame([
            {
                "gen_date": "2025-01-01",
                "loc_no": "WTG-1",
                "breakdown_remarks": "gearbox oil temperature high",
                "rds_code": "MDK20",
                "system_name": "Drivetrain",
                "subsystem_name": "Gearbox",
                "standard_component": "Gearbox",
                "classification_processed_at": "2025-02-01",
            },
            {
                "gen_date": "2025-01-03",
                "loc_no": "WTG-1",
                "breakdown_remarks": "gearbox oil temperature high",
                "rds_code": "MDK20",
                "system_name": "Drivetrain",
                "subsystem_name": "Gearbox",
                "standard_component": "Gearbox",
                "classification_processed_at": "2025-02-03",
            },
        ]))

        alerts = analyzer.detect_repetitions()

        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["date"], "2025-01-03")
        self.assertEqual(alerts[0]["rds_code"], "MDK20")
        self.assertEqual(alerts[0]["subsystem_name"], "Gearbox")

    def test_taxonomy_metadata_does_not_change_remark_similarity(self):
        analyzer = BreakdownMLAnalyzer(similarity_threshold=0.6, days_window=8)
        analyzer.load_dataframe(pd.DataFrame([
            {
                "gen_date": "2025-01-01",
                "loc_no": "WTG-1",
                "breakdown_remarks": "component failure repeated",
                "rds_code": "MDK20",
            },
            {
                "gen_date": "2025-01-03",
                "loc_no": "WTG-1",
                "breakdown_remarks": "component failure repeated",
                "rds_code": "MDA20",
            },
        ]))

        alerts = analyzer.detect_repetitions()

        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["rds_code"], "MDA20")


class ExtendedBreakdownDetectionTests(SimpleTestCase):
    def test_consecutive_same_reason_rows_are_one_episode_with_summed_hours(self):
        events = pd.DataFrame([
            {
                "gen_date": f"2025-01-0{day}",
                "loc_no": "WTG-1",
                "provider": "OEM A",
                "breakdown_remarks": reason,
                "duration_hours": 24,
            }
            for day, reason in (
                (1, "Generator bearing failure"),
                (2, " GENERATOR   BEARING FAILURE "),
                (3, "Generator bearing failure"),
                (5, "Generator bearing failure"),
                (6, "Generator cooling failure"),
            )
        ] + [{
            "gen_date": "2025-01-02",
            "loc_no": "WTG-2",
            "provider": "OEM A",
            "breakdown_remarks": "Generator bearing failure",
            "duration_hours": 24,
        }])

        episodes = build_consecutive_breakdown_episodes(events)
        combined = episodes[
            (episodes["loc_no"] == "WTG-1")
            & (episodes["gen_date"] == pd.Timestamp("2025-01-01"))
        ].iloc[0]
        self.assertEqual(combined["duration_hours"], 72)
        self.assertEqual(combined["outage_days"], 3)
        self.assertEqual(combined["episode_end_date"], pd.Timestamp("2025-01-03"))

        alerts = detect_extended_breakdowns(
            episodes[episodes["duration_hours"] >= 48],
            minimum_duration_hours=48,
            threshold_label="2 Days",
        )
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["duration_hours"], 72)
        self.assertEqual(alerts[0]["date"], "2025-01-01")
        self.assertEqual(alerts[0]["end_date"], "2025-01-03")

    def test_duration_filters_match_week_month_and_year_thresholds(self):
        history = pd.DataFrame([
            {
                "gen_date": "2025-01-01",
                "loc_no": "WTG-1",
                "duration_hours": 167,
            },
            {
                "gen_date": "2025-01-10",
                "loc_no": "WTG-1",
                "duration_hours": 168,
            },
            {
                "gen_date": "2025-01-15",
                "loc_no": "WTG-1",
                "duration_hours": 720,
            },
            {
                "gen_date": "2025-01-20",
                "loc_no": "WTG-1",
                "duration_hours": 8760,
            },
        ])

        week_alerts = detect_extended_breakdowns(
            history.iloc[[0, 1]],
            history,
            minimum_duration_hours=168,
            threshold_label="1 Week",
        )
        month_alerts = detect_extended_breakdowns(
            history.iloc[[2]],
            history,
            minimum_duration_hours=30 * 24,
            threshold_label="1 Month",
        )
        year_alerts = detect_extended_breakdowns(
            history.iloc[[3]],
            history,
            minimum_duration_hours=365 * 24,
            threshold_label="1 Year",
        )

        self.assertEqual(len(week_alerts), 1)
        self.assertEqual(week_alerts[0]["duration_hours"], 168)
        self.assertEqual(week_alerts[0]["threshold_hours"], 168)
        self.assertEqual(week_alerts[0]["threshold_label"], "1 Week")
        self.assertEqual(month_alerts[0]["duration_hours"], 720)
        self.assertEqual(month_alerts[0]["threshold_hours"], 720)
        self.assertEqual(year_alerts[0]["duration_hours"], 8760)
        self.assertEqual(year_alerts[0]["threshold_hours"], 8760)

    def test_flags_duration_above_prior_component_p90(self):
        history = pd.DataFrame([
            {
                "gen_date": f"2025-01-{day:02d}",
                "loc_no": "WTG-1",
                "duration_hours": duration,
                "rds_code": "MDK20",
                "standard_component": "Gearbox",
            }
            for day, duration in enumerate(range(1, 11), start=1)
        ] + [
            {
                "gen_date": "2025-02-01",
                "loc_no": "WTG-1",
                "duration_hours": 11,
                "rds_code": "MDK20",
                "standard_component": "Gearbox",
            },
            {
                "gen_date": "2025-02-02",
                "loc_no": "WTG-2",
                "duration_hours": 100,
                "rds_code": "MDK20",
                "standard_component": "Gearbox",
            },
        ])

        alerts = detect_extended_breakdowns(history.iloc[10:11], history)

        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["component"], "Gearbox")
        self.assertEqual(alerts[0]["duration_hours"], 11)
        self.assertEqual(alerts[0]["p90_hours"], 9.1)
        self.assertEqual(alerts[0]["excess_hours"], 1.9)

    def test_uses_component_specific_history_and_ignores_first_event(self):
        history = pd.DataFrame([
            {
                "gen_date": "2025-01-01",
                "loc_no": "WTG-1",
                "duration_hours": 2,
                "standard_component": "Pitch Motor",
            },
            {
                "gen_date": "2025-01-02",
                "loc_no": "WTG-1",
                "duration_hours": 3,
                "standard_component": "Pitch Motor",
            },
            {
                "gen_date": "2025-01-03",
                "loc_no": "WTG-1",
                "duration_hours": 20,
                "standard_component": "Gearbox",
            },
            {
                "gen_date": "2025-01-04",
                "loc_no": "WTG-1",
                "duration_hours": 4,
                "standard_component": "Pitch Motor",
            },
        ])

        alerts = detect_extended_breakdowns(history.iloc[[0, 3]], history)

        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["date"], "2025-01-04")
        self.assertEqual(alerts[0]["component"], "Pitch Motor")


class RecurrenceRiskAnalysisTests(SimpleTestCase):
    def test_orders_events_imputes_missing_end_and_calculates_rolling_risk(self):
        events = pd.DataFrame([
            {
                "gen_date": "2025-01-20",
                "loc_no": "WTG-1",
                "provider": "OEM A",
                "site": "Site A",
                "state": "State A",
                "rds_code": "MDK20",
                "start_time": "2025-01-20 10:00",
                "duration_hours": 24,
                "breakdown_remarks": "second",
            },
            {
                "gen_date": "2025-01-01",
                "loc_no": "WTG-1",
                "provider": "OEM A",
                "site": "Site A",
                "state": "State A",
                "rds_code": "MDK20",
                "start_time": "2025-01-01 10:00",
                "end_time": "2025-01-02 10:00",
                "duration_hours": 24,
                "breakdown_remarks": "first",
            },
            {
                "gen_date": "2025-01-24",
                "loc_no": "WTG-1",
                "provider": "OEM A",
                "site": "Site A",
                "state": "State A",
                "rds_code": "MDK20",
                "start_time": "2025-01-24 10:00",
                "end_time": "2025-01-24 12:00",
                "duration_hours": 2,
                "breakdown_remarks": "third",
            },
        ])

        result = analyze_recurrence_risk(events)

        self.assertEqual(result.loc[0, "risk_tier"], "HIGH_RECURRENCE_RISK")
        self.assertEqual(result.loc[0, "tbf_days"], 18)
        self.assertEqual(result.loc[0, "event_end"].day, 21)
        self.assertEqual(result.loc[2, "failures_last_90d"], 3)
        self.assertEqual(result.loc[2, "risk_tier"], "CRITICAL_RECURRENCE")
        self.assertEqual(result.loc[2, "cumulative_failure_count"], 3)

    def test_long_term_and_uncategorized_risk_rules(self):
        events = pd.DataFrame([
            {
                "gen_date": f"2025-{month:02d}-01",
                "loc_no": "WTG-1",
                "rds_code": code,
                "breakdown_remarks": "failure",
            }
            for month, code in (
                (1, "MDA10"),
                (5, "MDA10"),
                (9, "MDA10"),
                (12, "MDA10"),
                (12, "UNCATEGORIZED"),
            )
        ])

        result = analyze_recurrence_risk(events)

        self.assertEqual(result.loc[3, "failures_last_365d"], 4)
        self.assertEqual(result.loc[3, "risk_tier"], "MODERATE_RECURRENCE")
        self.assertEqual(result.loc[4, "risk_tier"], "NORMAL")

    def test_same_code_on_different_assets_has_independent_history(self):
        events = pd.DataFrame([
            {
                "gen_date": f"2025-01-0{day}",
                "loc_no": machine,
                "rds_code": "MDK20",
                "breakdown_remarks": "failure",
            }
            for machine, day in (("WTG-1", 1), ("WTG-2", 2))
        ])

        result = analyze_recurrence_risk(events)

        self.assertEqual(result["cumulative_failure_count"].tolist(), [1, 1])
        self.assertEqual(result["failures_last_30d"].tolist(), [1, 1])

    def test_short_tbf_is_high_risk_even_when_failure_starts_are_over_30_days_apart(self):
        events = pd.DataFrame([
            {
                "gen_date": "2025-01-01",
                "loc_no": "WTG-1",
                "rds_code": "MDK20",
                "start_time": "2025-01-01 10:00",
                "duration_hours": 25 * 24,
                "breakdown_remarks": "first",
            },
            {
                "gen_date": "2025-02-01",
                "loc_no": "WTG-1",
                "rds_code": "MDK20",
                "start_time": "2025-02-01 10:00",
                "duration_hours": 1,
                "breakdown_remarks": "second",
            },
        ])

        result = analyze_recurrence_risk(events)

        self.assertEqual(result.loc[1, "failures_last_30d"], 1)
        self.assertEqual(result.loc[1, "tbf_days"], 6)
        self.assertEqual(result.loc[1, "risk_tier"], "HIGH_RECURRENCE_RISK")

    def test_summary_counts_each_wtg_once_at_its_highest_risk_tier(self):
        events = pd.DataFrame([
            {"loc_no": "WTG-1", "risk_tier": "NORMAL"},
            {"loc_no": "WTG-1", "risk_tier": "HIGH_RECURRENCE_RISK"},
            {"loc_no": "WTG-1", "risk_tier": "CRITICAL_RECURRENCE"},
            {"loc_no": "WTG-2", "risk_tier": "MODERATE_RECURRENCE"},
            {"loc_no": "WTG-3", "risk_tier": "NORMAL"},
        ])

        tier_counts, top_wtgs = summarize_wtg_risk(events)

        self.assertEqual(tier_counts, {
            "CRITICAL_RECURRENCE": 1,
            "HIGH_RECURRENCE_RISK": 0,
            "MODERATE_RECURRENCE": 1,
            "NORMAL": 1,
        })
        self.assertEqual(top_wtgs, [("WTG-1", 2), ("WTG-2", 1)])

    def test_group_summary_counts_each_asset_once_per_selected_group(self):
        events = pd.DataFrame([
            {
                "loc_no": "WTG-1",
                "provider": "OEM A",
                "risk_tier": "NORMAL",
            },
            {
                "loc_no": "WTG-1",
                "provider": "OEM A",
                "risk_tier": "CRITICAL_RECURRENCE",
            },
            {
                "loc_no": "WTG-2",
                "provider": "OEM A",
                "risk_tier": "HIGH_RECURRENCE_RISK",
            },
            {
                "loc_no": "WTG-3",
                "provider": "OEM B",
                "risk_tier": "MODERATE_RECURRENCE",
            },
        ])

        grouped = summarize_risk_groups(events, "provider")

        self.assertEqual(grouped, [
            {
                "label": "OEM A",
                "total": 2,
                "CRITICAL_RECURRENCE": 1,
                "HIGH_RECURRENCE_RISK": 1,
                "MODERATE_RECURRENCE": 0,
                "NORMAL": 0,
            },
            {
                "label": "OEM B",
                "total": 1,
                "CRITICAL_RECURRENCE": 0,
                "HIGH_RECURRENCE_RISK": 0,
                "MODERATE_RECURRENCE": 1,
                "NORMAL": 0,
            },
        ])

    def test_recurrence_details_rank_wtgs_and_summarize_subsystems_and_windows(self):
        events = pd.DataFrame([
            {
                "loc_no": "WTG-1",
                "site": "Site A",
                "event_start": pd.Timestamp("2025-03-01"),
                "risk_tier": "CRITICAL_RECURRENCE",
                "subsystem_name": "Gearbox",
                "system_name": "Drivetrain",
                "standard_component": "Bearing",
                "failures_last_30d": 2,
                "failures_last_90d": 3,
                "failures_last_365d": 4,
                "tbf_days": 5,
            },
            {
                "loc_no": "WTG-2",
                "site": "Site B",
                "event_start": pd.Timestamp("2024-11-01"),
                "risk_tier": "HIGH_RECURRENCE_RISK",
                "subsystem_name": "",
                "system_name": "Drivetrain",
                "standard_component": "Gearbox",
                "failures_last_30d": 0,
                "failures_last_90d": 2,
                "failures_last_365d": 2,
                "tbf_days": 8,
            },
            {
                "loc_no": "WTG-3",
                "site": "Site C",
                "event_start": pd.Timestamp("2025-02-28"),
                "risk_tier": "NORMAL",
                "subsystem_name": "Generator",
                "standard_component": "Generator",
                "failures_last_30d": 0,
                "failures_last_90d": 1,
                "failures_last_365d": 1,
                "tbf_days": None,
            },
        ])

        top_wtgs, subsystem_data, profile_data = summarize_recurrence_details(
            events, pd.Timestamp("2025-03-01")
        )

        self.assertEqual(top_wtgs, [{
            "wtg": "WTG-1",
            "site": "Site A",
            "breakdowns_90d": 1,
            "risk_tier": "CRITICAL_RECURRENCE",
            "component": "Bearing",
        }, {
            "wtg": "WTG-2",
            "site": "Site B",
            "breakdowns_90d": 0,
            "risk_tier": "HIGH_RECURRENCE_RISK",
            "component": "Gearbox",
        }])
        self.assertEqual(subsystem_data, [{
            "label": "Drivetrain",
            "total": 1,
            "CRITICAL_RECURRENCE": 0,
            "HIGH_RECURRENCE_RISK": 1,
            "MODERATE_RECURRENCE": 0,
        }, {
            "label": "Gearbox",
            "total": 1,
            "CRITICAL_RECURRENCE": 1,
            "HIGH_RECURRENCE_RISK": 0,
            "MODERATE_RECURRENCE": 0,
        }])
        self.assertEqual(
            [item["count"] for item in profile_data],
            [1, 1, 1, 1],
        )

    def test_multiple_recurrence_filters_combine_together(self):
        events = pd.DataFrame([
            {
                "provider": "OEM A",
                "site": "Site 1",
                "state": "State 1",
                "loc_no": "WTG-1",
            },
            {
                "provider": "OEM A",
                "site": "Site 2",
                "state": "State 1",
                "loc_no": "WTG-2",
            },
            {
                "provider": "OEM B",
                "site": "Site 1",
                "state": "State 2",
                "loc_no": "WTG-3",
            },
        ])

        filtered = filter_recurrence_events(events, {
            "provider": "OEM A",
            "site": "Site 1",
            "state": "State 1",
            "loc_no": "WTG-1",
        })

        self.assertEqual(filtered["loc_no"].tolist(), ["WTG-1"])

    def test_unknown_filter_includes_blank_and_missing_column_values(self):
        events = pd.DataFrame([
            {"provider": None, "loc_no": "WTG-1"},
            {"provider": "", "loc_no": "WTG-2"},
            {"provider": "OEM A", "loc_no": "WTG-3"},
        ])

        filtered = filter_recurrence_events(events, {"provider": "__missing__"})

        self.assertEqual(filtered["loc_no"].tolist(), ["WTG-1", "WTG-2"])
        self.assertEqual(
            filter_recurrence_events(
                events.drop(columns=["provider"]),
                {"state": "__missing__"},
            )["loc_no"].tolist(),
            ["WTG-1", "WTG-2", "WTG-3"],
        )


class PredictiveAnalysisTests(SimpleTestCase):
    def test_prescriptive_visualizations_aggregate_actionable_prediction_data(self):
        visualizations = build_prescriptive_visualizations([
            {
                "asset": "WTG-1",
                "component": "Gearbox",
                "provider": "OEM A",
                "probability": 0.9,
                "predicted_days_until_failure": 2,
                "predicted_mttr_hrs": 36,
            },
            {
                "asset": "WTG-2",
                "component": "Generator",
                "provider": "OEM A",
                "probability": 0.55,
                "predicted_days_until_failure": 12,
                "predicted_mttr_hrs": 4,
            },
            {
                "asset": "WTG-3",
                "component": "Inverter",
                "provider": "OEM B",
                "probability": 0.2,
                "predicted_days_until_failure": 50,
                "predicted_mttr_hrs": 3,
            },
            {
                "asset": "WTG-4",
                "provider": "OEM B",
                "probability": None,
            },
        ])

        self.assertEqual(len(visualizations["urgency_matrix"]["points"]), 3)
        self.assertEqual(
            visualizations["urgency_matrix"]["points"][0]["tier"],
            "High",
        )
        self.assertEqual(
            visualizations["provider_workload"]["labels"],
            ["OEM A", "OEM B"],
        )
        self.assertEqual(
            [dataset["data"] for dataset in visualizations["provider_workload"]["datasets"]],
            [[1, 0], [1, 0], [0, 1], [0, 1]],
        )
        self.assertEqual(
            visualizations["downtime_exposure"]["values"],
            [34.6, 0.6],
        )
        self.assertFalse(
            visualizations["downtime_exposure"]["effort_data_available"]
        )
        self.assertEqual(
            {action["label"]: action["count"] for action in visualizations["action_breakdown"]},
            {
                "Immediate inspection": 1,
                "Manual review": 1,
                "Preventive inspection": 1,
                "Routine monitoring": 1,
            },
        )

    def test_management_visualizations_aggregate_risk_and_quarter_run_rate(self):
        visualizations = build_predictive_visualizations([
            {
                "probability": 0.8,
                "subsystem": "Gearbox",
                "site": "North",
                "predicted_mttr_hrs": 10,
            },
            {
                "probability": 0.6,
                "subsystem": "Gearbox",
                "site": "North",
                "predicted_mttr_hrs": 5,
            },
            {
                "probability": 0.2,
                "subsystem": "Generator",
                "site": "South",
                "predicted_mttr_hrs": 20,
            },
        ], today=date(2026, 11, 30))

        self.assertEqual(
            [tier["count"] for tier in visualizations["risk_distribution"]],
            [1, 1, 1],
        )
        self.assertEqual(
            visualizations["subsystem_ranking"],
            [
                {"label": "Gearbox", "expected_failures": 1.4},
                {"label": "Generator", "expected_failures": 0.2},
            ],
        )
        self.assertEqual(
            [site["site"] for site in visualizations["site_heatmap"]],
            ["North", "South"],
        )
        self.assertEqual(
            visualizations["downtime_timeline"]["labels"],
            ["November 2026", "December 2026", "January 2027"],
        )
        self.assertEqual(
            visualizations["downtime_timeline"]["values"],
            [15.0, 15.0, 15.0],
        )

    def test_downtime_chart_is_unavailable_without_scored_probability(self):
        visualizations = build_predictive_visualizations([
            {
                "probability": None,
                "subsystem": "Gearbox",
                "site": "North",
                "predicted_mttr_hrs": 10,
            },
        ], today=date(2026, 11, 30))

        self.assertFalse(visualizations["downtime_timeline"]["available"])
        self.assertEqual(visualizations["downtime_timeline"]["values"], [])

    def test_training_labels_are_component_specific_and_use_inclusive_30_day_limit(self):
        events = pd.DataFrame([
            {
                "asset_id": asset,
                "rds_code": component,
                "gen_date": date,
                "start_time": "10:00:00",
                "duration_hours": 4,
            }
            for asset, component, date in (
                ("WTG-1", "MDK20", "2025-01-01"),
                ("WTG-1", "MDK20", "2025-01-31"),
                ("WTG-1", "MDK20", "2025-03-03"),
                ("WTG-2", "MDK20", "2025-01-02"),
                ("WTG-1", "MDA10", "2025-01-03"),
                ("WTG-3", "UNCATEGORIZED", "2025-05-01"),
            )
        ])

        training_data = build_predictive_training_data(events)

        labels_by_pair = [
            row["target"] for row in training_data["classifier_rows"]
        ]
        self.assertEqual(labels_by_pair, [1, 0, 0, 0, 0])
        self.assertEqual(len(training_data["regression_rows"]), 2)
        self.assertEqual(
            training_data["regression_rows"][0]["next_tbf_days"],
            30,
        )
        self.assertEqual(len(training_data["current_states"]), 3)

    def test_component_display_prefers_taxonomy_names_over_rds_codes(self):
        events = pd.DataFrame([{
            "loc_no": "WTG-1",
            "rds_code": "MDK20",
            "standard_component": "Unmapped Remark",
            "system_name": "Drivetrain",
            "gen_date": "2025-01-01",
        }])

        training_data = build_predictive_training_data(events)

        self.assertEqual(
            training_data["current_states"][0]["component"],
            "Drivetrain",
        )
        self.assertEqual(
            training_data["current_states"][0]["subsystem"],
            "Drivetrain",
        )

    def test_component_names_are_filled_from_energy_type_catalog(self):
        events = pd.DataFrame([{
            "rds_code": "MDK20",
            "standard_component": "Unmapped Remark",
            "subsystem_name": "Unknown",
            "system_name": None,
        }])
        catalog_query = MagicMock()
        catalog_query.values_list.return_value = [
            ("MDK20", "Gearbox", "Drivetrain", "Main Bearing"),
        ]

        with patch(
            "accounts.models.RDSCatalog.objects.filter",
            return_value=catalog_query,
        ) as catalog_filter:
            named_events = _attach_predictive_component_names(events, "wind")

        self.assertEqual(named_events.loc[0, "standard_component"], "Main Bearing")
        self.assertEqual(named_events.loc[0, "subsystem_name"], "Gearbox")
        catalog_filter.assert_called_once_with(
            energy_type="wind",
            rds_code__in=["MDK20"],
        )

    def test_predictive_csv_exports_names_without_rds_codes(self):
        response = _predictive_analysis_csv_response({
            "regression_label": "Expected time to next failure",
            "regression_unit": "days",
            "predictions": [{
                "asset": "WTG-1",
                "provider": "OEM A",
                "site": "North",
                "component": "Main Bearing",
                "date": "2025-01-01",
                "failures_last_90d": 3,
                "probability_percent": 82.4,
                "predicted_value": 18.5,
                "rds_code": "MDK20",
            }],
        }, "wind")
        content = response.content.decode("utf-8-sig")

        self.assertIn("Component / system", content)
        self.assertIn("Main Bearing", content)
        self.assertNotIn("MDK20", content)
        self.assertEqual(
            response["Content-Disposition"],
            'attachment; filename="predictive_analysis_wind.csv"',
        )

    def test_prescriptive_csv_exports_component_names_and_actions(self):
        response = _prescriptive_analysis_csv_response({
            "regression_label": "Expected time to next failure",
            "regression_unit": "days",
            "high_risk_threshold": 0.7,
            "predictions": [{
                "asset": "WTG-1",
                "provider": "OEM A",
                "component": "Main Bearing",
                "date": "2025-01-01",
                "probability": 0.82,
                "probability_percent": 82.0,
                "predicted_value": 18.5,
                "predicted_mttr_hrs": 7.25,
                "rds_code": "MDK20",
            }],
        }, "wind")
        content = response.content.decode("utf-8-sig")

        self.assertIn("Component", content)
        self.assertIn("Main Bearing", content)
        self.assertIn("Prioritize inspection and prepare corrective maintenance.", content)
        self.assertNotIn("MDK20", content)
        self.assertEqual(
            response["Content-Disposition"],
            'attachment; filename="prescriptive_analysis_wind.csv"',
        )

    def test_predictive_csv_download_works_from_cached_results(self):
        table_name = "test_user_provider_wind_breakdowndata"
        cursor_context = MagicMock()
        cursor_context.__enter__.return_value.fetchall.return_value = [(table_name,)]
        cached_analysis = {
            "predictions": [{
                "asset": "WTG-1",
                "component": "Gearbox",
                "probability_percent": 75.0,
            }],
            "regression_label": "Expected time to next failure",
            "regression_unit": "days",
        }
        request = RequestFactory().get(
            "/predictive-analysis/",
            {"target": "next_tbf_days", "download": "csv"},
        )
        request.user = SimpleNamespace(username="test_user")
        request.session = {}

        with patch(
            "customer_dashboard.views.connection",
            SimpleNamespace(cursor=MagicMock(return_value=cursor_context)),
        ), patch(
            "customer_dashboard.views._latest_breakdown_table",
            return_value=table_name,
        ), patch(
            "customer_dashboard.views._predictive_analysis_cache_key",
            return_value="cached-analysis-key",
        ), patch(
            "customer_dashboard.views.cache.get",
            return_value=cached_analysis,
        ), patch(
            "customer_dashboard.views._load_breakdown_analysis_table",
        ) as load_table:
            response = _breakdown_analysis(request, default_btype="predictive")

        self.assertEqual(response.status_code, 200)
        self.assertIn("Gearbox", response.content.decode("utf-8-sig"))
        load_table.assert_not_called()

    def test_xgboost_models_score_latest_component_states(self):
        events = []
        for asset_number in range(1, 5):
            date = pd.Timestamp("2024-01-01")
            for index in range(8):
                events.append({
                    "loc_no": f"WTG-{asset_number}",
                    "rds_code": "MDK20",
                    "gen_date": date,
                    "duration_hours": 4 if index % 2 else 8,
                })
                date += pd.Timedelta(days=10 if index % 2 == 0 else 45)

        result = analyze_predictive_failures(
            pd.DataFrame(events),
            regression_target="predicted_mttr_hrs",
        )

        self.assertEqual(result["classifier_status"], "Trained")
        self.assertEqual(result["regression_status"], "Trained")
        self.assertEqual(len(result["predictions"]), 4)
        self.assertEqual(
            result["management_kpis"][0]["value"],
            sum(
                prediction["probability"] >= 0.7
                for prediction in result["predictions"]
            ),
        )
        self.assertEqual(
            result["management_kpis"][3]["label"],
            "3+ failures in 90 days",
        )
        self.assertEqual(
            result["management_kpis"][3]["value"],
            sum(
                prediction["failures_last_90d"] >= 3
                for prediction in result["predictions"]
            ),
        )
        self.assertTrue(all(
            0 <= prediction["probability"] <= 1
            and prediction["predicted_value"] >= 0
            and prediction["predicted_days_until_failure"] >= 0
            for prediction in result["predictions"]
        ))

    def test_predictions_keep_same_component_separate_across_providers(self):
        events = pd.DataFrame([
            {
                "loc_no": "WTG-1",
                "rds_code": "MDK20",
                "gen_date": "2025-01-01",
                "provider": "OEM A",
            },
            {
                "loc_no": "WTG-1",
                "rds_code": "MDK20",
                "gen_date": "2025-02-01",
                "provider": "OEM B",
            },
        ])

        result = analyze_predictive_failures(events)

        self.assertEqual(
            {prediction["provider"] for prediction in result["predictions"]},
            {"OEM A", "OEM B"},
        )


class SolarBreakdownAnalysisTests(SimpleTestCase):
    def test_missing_scope_fallbacks_accept_object_values_without_dtype_warning(self):
        events = pd.DataFrame({
            "parent_site": pd.Series([float("nan")], dtype="float64"),
            "site": [None],
            "sub_asset_id": pd.Series([float("nan")], dtype="float64"),
            "loc_no": ["Z-17_INV-01"],
        })

        with warnings.catch_warnings():
            warnings.simplefilter("error", FutureWarning)
            _fill_missing_solar_scope_column(
                events,
                "parent_site",
                events["site"],
            )
            _fill_missing_solar_scope_column(
                events,
                "sub_asset_id",
                events["loc_no"],
            )

        self.assertIsNone(events.loc[0, "parent_site"])
        self.assertEqual(events.loc[0, "sub_asset_id"], "Z-17_INV-01")

    def test_collapses_consecutive_faults_and_upgrades_long_unscheduled_episode(self):
        events = pd.DataFrame([
            {
                "gen_date": "2024-07-01",
                "source_table": "user_other_provider_solar_breakdowndata",
                "provider": "Provider B",
                "parent_site": "Z-17",
                "sub_asset_id": "Z-17_INV-01",
                "loc_no": "Z-17_INV-01",
                "rds_code": "MSA11",
                "event_category": "UNSCHEDULED",
                "breakdown_remarks": "Inverter-01 IGBT failure From 09:00 to 10:00",
                "capacity_weighted_hrs": 1.0,
                "actual_equipment_hrs": 6.0,
            },
            {
                "gen_date": "2024-07-02",
                "source_table": "user_provider_solar_breakdowndata",
                "provider": "Provider A",
                "parent_site": "Z-17",
                "sub_asset_id": "Z-17_INV-01",
                "loc_no": "Z-17_INV-01",
                "rds_code": "MSA11",
                "event_category": "UNSCHEDULED",
                "breakdown_remarks": "Inverter-01 IGBT failure From 11:00 to 12:00",
                "capacity_weighted_hrs": 2.0,
                "actual_equipment_hrs": 6.0,
            },
            {
                "gen_date": "2024-07-04",
                "source_table": "user_provider_solar_breakdowndata",
                "provider": "Provider A",
                "parent_site": "Z-17",
                "sub_asset_id": "Z-17_INV-01",
                "loc_no": "Z-17_INV-01",
                "rds_code": "MSA11",
                "event_category": "UNSCHEDULED",
                "breakdown_remarks": "Inverter-01 IGBT failure",
                "capacity_weighted_hrs": 1.0,
                "actual_equipment_hrs": 2.0,
            },
        ])

        episodes = build_solar_breakdown_episodes(events)

        self.assertEqual(len(episodes), 2)
        self.assertEqual(episodes.loc[0, "outage_days"], 2)
        self.assertEqual(episodes.loc[0, "capacity_weighted_hrs"], 3.0)
        self.assertEqual(episodes.loc[0, "actual_equipment_hrs"], 12.0)
        self.assertEqual(episodes.loc[0, "event_category"], "FORCED_MAJOR")
        self.assertEqual(episodes.loc[1, "outage_days"], 1)

    def test_explicit_multiday_episode_span_preserves_allocated_duration(self):
        events = pd.DataFrame([{
            "gen_date": "2024-07-01",
            "start_date": "2024-07-01",
            "end_date": "2024-07-03",
            "sub_asset_id": "Z-17_INV-01",
            "loc_no": "Z-17_INV-01",
            "rds_code": "MSA11",
            "event_category": "UNSCHEDULED",
            "breakdown_remarks": "IGBT driver board failure",
            "capacity_weighted_hrs": 3.25,
            "actual_equipment_hrs": 13.0,
        }])

        episode = build_solar_breakdown_episodes(events).iloc[0]

        self.assertEqual(episode["outage_days"], 3)
        self.assertEqual(episode["start_date"].isoformat(), "2024-07-01")
        self.assertEqual(episode["end_date"].isoformat(), "2024-07-03")
        self.assertAlmostEqual(
            sum(day["hours"] for day in episode["daily_capacity_hours"]),
            3.25,
        )
        self.assertAlmostEqual(
            sum(day["hours"] for day in episode["daily_actual_hours"]),
            13.0,
        )
        self.assertEqual(episode["event_category"], "FORCED_MAJOR")

    def test_merges_adjacent_wording_variants_and_overlapping_feeder_trip(self):
        events = pd.DataFrame([
            {
                "gen_date": "2024-07-01",
                "parent_site": "Z-17",
                "sub_asset_id": "Z-17_INV-01",
                "loc_no": "Z-17_INV-01",
                "rds_code": "MSA11",
                "event_category": "UNSCHEDULED",
                "event_category_source": "U",
                "breakdown_remarks": "Inverter IGBT card failure",
                "capacity_weighted_hrs": 1.0,
                "actual_equipment_hrs": 2.0,
            },
            {
                "gen_date": "2024-07-02",
                "parent_site": "Z-17",
                "sub_asset_id": "Z-17_INV-01",
                "loc_no": "Z-17_INV-01",
                "rds_code": "MSA11",
                "event_category": "UNSCHEDULED",
                "event_category_source": "U",
                "breakdown_remarks": "IGBT card fault on inverter 01",
                "capacity_weighted_hrs": 1.0,
                "actual_equipment_hrs": 2.0,
            },
            {
                "gen_date": "2024-07-02",
                "parent_site": "Z-17",
                "sub_asset_id": "Z-17_INV-01",
                "loc_no": "Z-17_INV-01",
                "rds_code": "MXA10",
                "event_category": "EXTERNAL_FORCE_MAJEURE",
                "event_category_source": "GF",
                "breakdown_remarks": "Feeder tripped",
                "capacity_weighted_hrs": 0.25,
                "actual_equipment_hrs": 0.25,
            },
        ])

        episodes = build_solar_breakdown_episodes(events)

        self.assertEqual(len(episodes), 1)
        episode = episodes.iloc[0]
        self.assertEqual(episode["outage_days"], 2)
        self.assertEqual(episode["downtime_source"], "Unscheduled Maintenance")
        self.assertFalse(episode["is_external_shutdown"])
        self.assertTrue(episode["reliability_eligible"])

    def test_classifies_downtime_sources_and_external_reliability_eligibility(self):
        events = pd.DataFrame([
            {
                "gen_date": "2024-07-01",
                "sub_asset_id": "Z-17_INV-01",
                "loc_no": "Z-17_INV-01",
                "rds_code": "MSA11",
                "event_category": "UNSCHEDULED",
                "event_category_source": "U",
                "breakdown_remarks": "Inverter cooling fan failure",
                "actual_equipment_hrs": 1.0,
            },
            {
                "gen_date": "2024-07-10",
                "sub_asset_id": "Z-17_INV-01",
                "loc_no": "Z-17_INV-01",
                "rds_code": "MSA11",
                "event_category": "EXTERNAL_FORCE_MAJEURE",
                "event_category_source": "FM",
                "breakdown_remarks": "Inverter power-stage failure",
                "actual_equipment_hrs": 2.0,
            },
            {
                "gen_date": "2024-07-20",
                "sub_asset_id": "Z-17_INV-01",
                "loc_no": "Z-17_INV-01",
                "rds_code": "MXA10",
                "event_category": "EXTERNAL_FORCE_MAJEURE",
                "event_category_source": "GF",
                "breakdown_remarks": "Feeder tripped",
                "actual_equipment_hrs": 1.0,
            },
            {
                "gen_date": "2024-07-30",
                "sub_asset_id": "Z-17_INV-01",
                "loc_no": "Z-17_INV-01",
                "rds_code": "MSA11",
                "event_category": "SCHEDULED",
                "event_category_source": "S",
                "breakdown_remarks": "Scheduled inspection",
                "actual_equipment_hrs": 1.0,
            },
            {
                "gen_date": "2024-08-10",
                "sub_asset_id": "Z-17_INV-01",
                "loc_no": "Z-17_INV-01",
                "rds_code": "MSA11",
                "event_category": "UNSCHEDULED",
                "event_category_source": "U",
                "breakdown_remarks": "Rain precautionary shutdown",
                "actual_equipment_hrs": 1.0,
            },
        ])

        episodes = build_solar_breakdown_episodes(events).set_index("gen_date")

        self.assertEqual(
            episodes.loc[pd.Timestamp("2024-07-01"), "downtime_source"],
            "Unscheduled Maintenance",
        )
        self.assertEqual(
            episodes.loc[pd.Timestamp("2024-07-10"), "downtime_source"],
            "Forced Major",
        )
        self.assertEqual(
            episodes.loc[pd.Timestamp("2024-07-20"), "downtime_source"],
            "Grid Failure",
        )
        self.assertEqual(
            episodes.loc[pd.Timestamp("2024-07-30"), "downtime_source"],
            "Scheduled Maintenance",
        )
        self.assertEqual(
            episodes.loc[pd.Timestamp("2024-08-10"), "downtime_source"],
            "External Grid / Weather Shutdown",
        )
        self.assertEqual(len(filter_solar_reliability_episodes(episodes)), 3)

    def test_rolling_counts_use_site_generation_dataset_end_date(self):
        events = pd.DataFrame([
            {
                "gen_date": event_date,
                "site": "Z-17",
                "parent_site": "Z-17",
                "sub_asset_id": "Z-17_INV-01",
                "loc_no": "Z-17_INV-01",
                "rds_code": "MSA11",
                "event_category": "UNSCHEDULED",
                "event_category_source": "U",
                "breakdown_remarks": "Inverter IGBT failure",
                "actual_equipment_hrs": 1.0,
            }
            for event_date in (
                "2025-01-01",
                "2025-02-15",
                "2025-03-01",
            )
        ])
        generation = pd.DataFrame([
            {"date": "2025-03-10", "location": "Z 17"},
            {"date": "2025-02-28", "location": "Z-17"},
        ])
        end_dates = solar_dataset_end_dates(generation)
        episodes = build_solar_breakdown_episodes(events)
        scored = analyze_recurrence_risk(
            episodes,
            dataset_end_dates=end_dates,
        )

        self.assertEqual(end_dates["z17"], date(2025, 3, 10))
        self.assertEqual(scored["failures_last_30d"].tolist(), [2, 2, 2])
        self.assertEqual(scored["failures_last_90d"].tolist(), [3, 3, 3])
        self.assertEqual(scored["failures_last_365d"].tolist(), [3, 3, 3])
        self.assertEqual(
            summarize_recurrence_details(scored, end_dates)[0][0][
                "breakdowns_90d"
            ],
            3,
        )

    def test_repeat_visualizations_exclude_single_occurrence_faults(self):
        events = pd.DataFrame([
            {
                "gen_date": event_date,
                "parent_site": "Z-17",
                "sub_asset_id": "Z-17_INV-01",
                "loc_no": "Z-17_INV-01",
                "rds_code": "MSA11",
                "event_category": "UNSCHEDULED",
                "event_category_source": "U",
                "breakdown_remarks": remark,
                "actual_equipment_hrs": 1.0,
            }
            for event_date, remark in (
                ("2025-01-01", "Inverter IGBT card failure"),
                ("2025-01-10", "Inverter IGBT card failure"),
                ("2025-01-15", "Inverter cooling fan failure"),
            )
        ])
        episodes = build_solar_breakdown_episodes(events)
        repeats = filter_solar_repeated_episodes(episodes)
        visualizations = build_solar_recurrence_visualizations(
            events,
            episodes,
            dataset_end_date={"z17": date(2025, 1, 20)},
        )

        self.assertEqual(len(repeats), 2)
        self.assertTrue((repeats["episode_count"] >= 2).all())
        self.assertEqual(len(visualizations["recurrence_table"]), 1)
        self.assertEqual(
            visualizations["recurrence_table"][0]["episode_count"],
            2,
        )
        self.assertEqual(len(visualizations["bubble_matrix"]), 1)
        self.assertEqual(
            visualizations["recurrence_table"][0]["failures_last_30d"],
            2,
        )

    def test_solar_pages_render_distinct_visualization_sections(self):
        empty = pd.DataFrame()
        visualizations = build_solar_visualization_context(empty, empty)
        summary = summarize_solar_episodes(empty)
        expected_sections = {
            "repetitive": ("Solar breakdown details", 4),
            "recurrence": ("Solar repeat breakdowns and weather", 2),
            "predictive": ("Solar component health and breakdown risk", 2),
            "prescriptive": ("Prioritized solar maintenance tasks", 2),
        }

        for btype, (expected_section, chart_count) in expected_sections.items():
            with self.subTest(btype=btype):
                rendered = render_to_string(
                    "solar_analysis_summary.html",
                    {
                        "energy_type": "solar",
                        "btype": btype,
                        "solar_summary": summary,
                        "solar_visualizations": visualizations,
                    },
                )
                self.assertIn(expected_section, rendered)
                self.assertEqual(
                    rendered.count('class="solar-chart-frame'),
                    chart_count,
                )
                self.assertIn("animation: false", rendered)
                self.assertNotIn(
                    "element.parentElement.style.minHeight",
                    rendered,
                )
                self.assertEqual(
                    "Solar breakdown summary" in rendered,
                    btype == "repetitive",
                )

    def test_irradiance_adjusted_loss_and_forced_major_penalty(self):
        events = pd.DataFrame([{
            "gen_date": "2024-05-06",
            "source_table": "user_provider_solar_breakdowndata",
            "provider": "Provider A",
            "parent_site": "Z-17",
            "sub_asset_id": "Z-17_INV-01",
            "loc_no": "Z-17_INV-01",
            "rds_code": "MSA11",
            "event_category": "UNSCHEDULED",
            "breakdown_remarks": "Inverter IGBT failure",
            "capacity_weighted_hrs": 2.0,
            "actual_equipment_hrs": 13.0,
        }])
        episodes = build_solar_breakdown_episodes(events)
        generation = pd.DataFrame([
            {
                "date": "2024-05-01",
                "site": "Solar Plant",
                "location": "Z-17",
                "daily_generation": 1300,
                "plant_availability": 1.0,
                "weather_condition": "Good Irradiation",
            },
            {
                "date": "2024-05-06",
                "site": "Solar Plant",
                "location": "Z-17",
                "daily_generation": 650,
                "plant_availability": 0.5,
                "weather_condition": "Good Irradiation",
            },
        ])

        result = calculate_solar_financial_exposure(episodes, generation)

        self.assertEqual(result.loc[0, "event_category"], "FORCED_MAJOR")
        self.assertEqual(result.loc[0, "expected_hourly_kw"], 100)
        self.assertEqual(result.loc[0, "estimated_gen_loss_kwh"], 200)
        self.assertEqual(result.loc[0, "estimated_gen_loss_mwh"], 0.2)
        self.assertEqual(result.loc[0, "revenue_loss_inr"], 800)
        self.assertEqual(result.loc[0, "dsm_grid_penalty_inr"], 200)

    def test_financial_rules_only_charge_unscheduled_and_forced_major_events(self):
        events = pd.DataFrame([
            {
                "gen_date": "2024-05-06",
                "source_table": "user_provider_solar_breakdowndata",
                "provider": "Provider A",
                "parent_site": "Z-17",
                "sub_asset_id": f"Z-17_INV-{index:02d}",
                "loc_no": f"Z-17_INV-{index:02d}",
                "rds_code": "MSA11",
                "event_category": category,
                "breakdown_remarks": f"Inverter-{index:02d} IGBT failure",
                "capacity_weighted_hrs": 1.0,
                "actual_equipment_hrs": 1.0,
            }
            for index, category in enumerate(
                ("UNSCHEDULED", "FORCED_MAJOR", "SCHEDULED", "EXTERNAL_FORCE_MAJEURE"),
                start=1,
            )
        ])
        generation = pd.DataFrame([
            {
                "date": "2024-05-01",
                "site": "Solar Plant",
                "location": "Z-17",
                "daily_generation": 1300,
                "plant_availability": 1.0,
                "weather_condition": "Good Irradiation",
            },
            {
                "date": "2024-05-06",
                "site": "Solar Plant",
                "location": "Z-17",
                "daily_generation": 650,
                "plant_availability": 0.5,
                "weather_condition": "Good Irradiation",
            },
        ])

        result = calculate_solar_financial_exposure(
            build_solar_breakdown_episodes(events),
            generation,
        ).set_index("event_category")

        self.assertEqual(result.loc["UNSCHEDULED", "revenue_loss_inr"], 400)
        self.assertEqual(result.loc["FORCED_MAJOR", "revenue_loss_inr"], 400)
        self.assertEqual(result.loc["FORCED_MAJOR", "dsm_grid_penalty_inr"], 100)
        self.assertEqual(result.loc["SCHEDULED", "revenue_loss_inr"], 0)
        self.assertEqual(result.loc["SCHEDULED", "dsm_grid_penalty_inr"], 0)
        self.assertEqual(
            result.loc["EXTERNAL_FORCE_MAJEURE", "revenue_loss_inr"],
            0,
        )
        self.assertEqual(
            result.loc["EXTERNAL_FORCE_MAJEURE", "dsm_grid_penalty_inr"],
            0,
        )

    def test_creates_solar_work_order_with_risk_and_component_action(self):
        episodes = pd.DataFrame([{
            "gen_date": "2024-05-06",
            "loc_no": "Z-17_INV-01",
            "provider": "Provider A",
            "rds_code": "MSA11",
            "standard_component": "IGBT Stack & Gate Driver Board",
            "actual_equipment_hrs": 12,
            "estimated_gen_loss_mwh": 2,
            "failures_last_30d": 2,
            "failures_last_90d": 3,
        }])
        predictions = [{
            "asset": "Z-17_INV-01",
            "provider": "Provider A",
            "site": "Z-17",
            "rds_code": "MSA11",
            "probability": 0.5,
            "predicted_mttr_hrs": 6,
            "date": "2024-05-06",
        }]

        work_orders = build_solar_prescriptions(episodes, predictions)

        self.assertEqual(len(work_orders), 1)
        self.assertEqual(work_orders[0]["risk_index"], 69)
        self.assertIn("IGBT", work_orders[0]["recommendation"])
        self.assertIn("within 7 days", work_orders[0]["recommendation"])
        self.assertEqual(work_orders[0]["action_type"], "Preventive maintenance")
        self.assertEqual(work_orders[0]["estimated_downtime_hours"], 3)
        self.assertEqual(work_orders[0]["mwh_at_risk"], 1)
        self.assertEqual(work_orders[0]["last_event_date"], pd.Timestamp("2024-05-06").date())
        self.assertEqual(work_orders[0]["target_sla"], "7 days")
        visuals = build_solar_prescriptive_visualizations(
            episodes,
            work_orders,
        )
        self.assertEqual(visuals["workload_by_site"]["labels"], ["Z-17"])
        self.assertEqual(
            visuals["workload_by_site"]["datasets"][0]["data"],
            [1],
        )

    def test_solar_prescriptive_exposure_is_unavailable_without_model_probability(self):
        episodes = pd.DataFrame([{
            "gen_date": "2024-05-06",
            "loc_no": "Z-17_INV-01",
            "provider": "Provider A",
            "rds_code": "MSA11",
            "actual_equipment_hrs": 12,
            "estimated_gen_loss_mwh": 2,
        }])
        predictions = [{
            "asset": "Z-17_INV-01",
            "provider": "Provider A",
            "rds_code": "MSA11",
            "probability": None,
            "predicted_mttr_hrs": 6,
        }]

        work_orders = build_solar_prescriptions(episodes, predictions)

        self.assertIsNone(work_orders[0]["estimated_downtime_hours"])
        self.assertIsNone(work_orders[0]["mwh_at_risk"])

    def test_solar_equipment_unit_scope_filters_only_matching_unit(self):
        events = pd.DataFrame([
            {"site": "Z-17", "equipment_unit": "Inverter"},
            {"site": "Z-17", "equipment_unit": "Feeder"},
        ])

        filtered = _apply_analysis_scope_filters(
            events,
            {"provider": "", "site": "", "state": "", "equipment_unit": "Feeder"},
        )

        self.assertEqual(filtered["equipment_unit"].tolist(), ["Feeder"])

    @patch("accounts.models.RDSCatalog.objects.filter")
    def test_solar_component_names_accept_events_without_rds_code(self, catalog_filter):
        events = pd.DataFrame([{"standard_component": "Unknown"}])

        result = _attach_predictive_component_names(events, "solar")

        self.assertTrue(result["standard_component"].isna().all())
        catalog_filter.assert_not_called()


class SolarPredictiveWindowTests(SimpleTestCase):
    @patch("customer_dashboard.predictive_analysis.build_predictive_training_data")
    def test_solar_current_states_use_each_site_dataset_end_date(self, build_training):
        states = [
            {"asset": "recent", "provider": "P", "site": "Z-17", "rds_code": "MSA11", "component": "Inverter", "subsystem": "Inverter", "date": "2025-01-10", "failures_last_90d": 1, "tbf_days": 10},
            {"asset": "old", "provider": "P", "site": "Z-17", "rds_code": "MSA11", "component": "Inverter", "subsystem": "Inverter", "date": "2024-12-31", "failures_last_90d": 1, "tbf_days": 10},
            {"asset": "future", "provider": "P", "site": "Z-17", "rds_code": "MSA11", "component": "Inverter", "subsystem": "Inverter", "date": "2025-02-01", "failures_last_90d": 1, "tbf_days": 10},
        ]
        build_training.return_value = {
            "classifier_rows": [],
            "regression_rows": [],
            "current_states": states,
        }

        result = analyze_predictive_failures(
            pd.DataFrame(),
            dataset_end_dates={"z17": date(2025, 1, 31)},
        )

        self.assertEqual([item["asset"] for item in result["predictions"]], ["recent"])


class SolarDashboardPipelineIntegrationTests(SimpleTestCase):
    def test_solar_prescriptive_flow_collapses_scores_and_saves_work_orders(self):
        breakdown_table = "test_user_provider_solar_breakdowndata"
        generation_table = "test_user_provider_solar"
        breakdown_rows = pd.DataFrame([{
            "gen_date": "2024-05-06",
            "loc_no": "Z-17_INV-01",
            "breakdown_remarks": "Inverter-01 IGBT failure From 09:47 Hrs",
            "provider": "Provider A",
            "site": "Solar Plant",
            "parent_site": "Z-17",
            "sub_asset_id": "Z-17_INV-01",
            "rds_code": "MSA11",
            "standard_component": "IGBT Stack & Gate Driver Board",
            "event_category": "UNSCHEDULED",
            "duration_hrs": 2.0,
            "capacity_weighted_hrs": 2.0,
            "actual_equipment_hrs": 13.0,
        }])
        generation_history = pd.DataFrame([
            {
                "date": "2024-05-01",
                "site": "Solar Plant",
                "location": "Z-17",
                "daily_generation": 1300,
                "plant_availability": 1.0,
                "weather_condition": "Good Irradiation",
            },
            {
                "date": "2024-05-06",
                "site": "Solar Plant",
                "location": "Z-17",
                "daily_generation": 650,
                "plant_availability": 0.5,
                "weather_condition": "Good Irradiation",
            },
        ])
        cursor_context = MagicMock()
        cursor_context.__enter__.return_value.fetchall.return_value = [
            (breakdown_table,),
            (generation_table,),
        ]
        request = RequestFactory().get(
            "/prescriptive-analysis/",
            {"energy_type": "solar"},
        )
        request.user = SimpleNamespace(username="test_user")
        request.session = {"selected_energy_type": "wind"}
        response = object()
        prediction_result = {
            "predictions": [{
                "asset": "Z-17_INV-01",
                "provider": "provider",
                "rds_code": "MSA11",
                "probability": 0.6,
                "date": "2024-05-06",
            }],
            "classifier_status": "No data",
        }

        with patch(
            "customer_dashboard.views.connection",
            SimpleNamespace(cursor=MagicMock(return_value=cursor_context)),
        ), patch(
            "customer_dashboard.views._latest_breakdown_table",
            return_value=breakdown_table,
        ), patch(
            "customer_dashboard.views._load_breakdown_analysis_table",
            return_value=(breakdown_rows, set()),
        ), patch(
            "customer_dashboard.views._load_solar_generation_history",
            return_value=generation_history,
        ), patch(
            "customer_dashboard.views._predictive_analysis_cache_key",
            return_value="solar-cache",
        ), patch(
            "customer_dashboard.views.cache.get",
            return_value=None,
        ), patch(
            "customer_dashboard.views.cache.set",
        ) as cache_set, patch(
            "customer_dashboard.views.PrescriptiveWorkOrder.objects.update_or_create",
        ) as work_order_upsert, patch(
            "customer_dashboard.views.analyze_predictive_failures",
            return_value=prediction_result,
        ) as analyze, patch(
            "accounts.models.RDSCatalog.objects.filter",
            return_value=MagicMock(),
        ), patch(
            "customer_dashboard.views.render",
            return_value=response,
        ) as render:
            result = _breakdown_analysis(
                request,
                default_btype="prescriptive",
                energy_type_override="solar",
            )

        self.assertIs(result, response)
        self.assertEqual(render.call_args.args[1], "solar_prescriptive_analysis.html")
        self.assertEqual(request.session["selected_energy_type"], "solar")
        analyzed_events = analyze.call_args.args[0]
        self.assertEqual(len(analyzed_events), 1)
        provider_scope = next(
            scope_filter
            for scope_filter in render.call_args.args[2]["scope_filters"]
            if scope_filter["name"] == "provider"
        )
        self.assertEqual(
            [option["value"] for option in provider_scope["options"]],
            ["provider"],
        )
        self.assertEqual(
            analyzed_events.iloc[0]["event_category"],
            "FORCED_MAJOR",
        )
        self.assertEqual(
            analyzed_events.iloc[0]["estimated_gen_loss_kwh"],
            200.0,
        )
        self.assertEqual(analyzed_events.iloc[0]["failures_last_30d"], 1)
        self.assertEqual(work_order_upsert.call_count, 1)
        self.assertEqual(
            work_order_upsert.call_args.kwargs["defaults"]["risk_index"],
            58,
        )
        self.assertEqual(
            render.call_args.args[2]["work_orders"][0]["recommendation"],
            prediction_result["predictions"][0]["recommendation"],
        )
        self.assertEqual(
            cache_set.call_args.args[1]["solar_summary"]["kpis"]["episodes"],
            1,
        )
        visualizations = render.call_args.args[2]["solar_visualizations"]
        self.assertEqual(
            set(visualizations),
            {"breakdown", "recurrence", "predictive", "prescriptive"},
        )
        self.assertEqual(
            visualizations["breakdown"]["component_pareto"][0]["asset"],
            "Z-17_INV-01",
        )
        self.assertEqual(
            visualizations["prescriptive"]["action_queue"][0]["rds_code"],
            "MSA11",
        )
        self.assertEqual(
            visualizations["recurrence"]["daylight_trip_histogram"]["counts"][7],
            0,
        )
        self.assertEqual(visualizations["recurrence"]["recurrence_table"], [])
        json.dumps(visualizations)

class PredictiveAnalysisCacheKeyTests(SimpleTestCase):
    @patch("customer_dashboard.views.UploadMetadata.objects.filter")
    @patch("accounts.models.BreakdownClassificationJob.objects.filter")
    def test_cache_key_tracks_uploads_classification_and_target(
        self,
        classification_filter,
        upload_filter,
    ):
        upload_filter.return_value.order_by.return_value.values_list.return_value = [
            ("user_breakdowndata", "2026-01-01 10:00:00"),
        ]
        classification_filter.return_value.aggregate.return_value = {
            "latest": "2026-01-01 10:05:00",
        }

        key = _predictive_analysis_cache_key(
            "user",
            ["user_breakdowndata"],
            "next_tbf_days",
        )
        self.assertEqual(
            key,
            _predictive_analysis_cache_key(
                "user",
                ["user_breakdowndata"],
                "next_tbf_days",
            ),
        )

        upload_filter.return_value.order_by.return_value.values_list.return_value = [
            ("user_breakdowndata", "2026-01-01 10:10:00"),
        ]
        self.assertNotEqual(
            key,
            _predictive_analysis_cache_key(
                "user",
                ["user_breakdowndata"],
                "next_tbf_days",
            ),
        )

        upload_filter.return_value.order_by.return_value.values_list.return_value = [
            ("user_breakdowndata", "2026-01-01 10:00:00"),
        ]
        classification_filter.return_value.aggregate.return_value = {
            "latest": "2026-01-01 10:15:00",
        }
        self.assertNotEqual(
            key,
            _predictive_analysis_cache_key(
                "user",
                ["user_breakdowndata"],
                "next_tbf_days",
            ),
        )
        self.assertNotEqual(
            key,
            _predictive_analysis_cache_key(
                "user",
                ["user_breakdowndata"],
                "predicted_mttr_hrs",
            ),
        )
        self.assertNotEqual(
            key,
            _predictive_analysis_cache_key(
                "user",
                ["user_breakdowndata"],
                "next_tbf_days",
                energy_type="solar",
            ),
        )
        self.assertNotEqual(
            key,
            _predictive_analysis_cache_key(
                "user",
                ["user_breakdowndata"],
                "next_tbf_days",
                selected_filters={"provider": "Acme"},
            ),
        )


class AnalysisScopeFilterTests(SimpleTestCase):
    def test_scope_options_and_missing_value_filters(self):
        events = pd.DataFrame({
            "provider": ["Zen", None, "", "Acme"],
            "site": ["North", "North", "South", "North"],
            "state": ["CA", "CA", "CA", None],
        })

        filters = _build_analysis_scope_filters(
            events,
            {"provider": "__missing__", "site": "North", "state": ""},
            provider_options=["OEM B"],
        )
        provider_filter = next(
            scope_filter
            for scope_filter in filters
            if scope_filter["name"] == "provider"
        )
        self.assertEqual(provider_filter["selected"], "__missing__")
        self.assertEqual(
            [option["value"] for option in provider_filter["options"]],
            ["__missing__", "Acme", "OEM B", "Zen"],
        )

        filtered = _apply_analysis_scope_filters(events, {
            "provider": "__missing__",
            "site": "North",
        })
        self.assertEqual(filtered.index.tolist(), [1])

    @patch("customer_dashboard.views.UploadMetadata.objects.filter")
    @patch("accounts.models.BreakdownClassificationJob.objects.filter")
    def test_recurrence_cache_key_includes_selected_filters(
        self,
        classification_filter,
        upload_filter,
    ):
        upload_filter.return_value.order_by.return_value.values_list.return_value = [
            ("user_provider_wind_breakdowndata", "2026-01-01 10:00:00"),
        ]
        classification_filter.return_value.aggregate.return_value = {
            "latest": "2026-01-01 10:05:00",
        }

        provider_key = _recurrence_analysis_cache_key(
            "user",
            ["user_provider_wind_breakdowndata"],
            {"provider": "OEM A", "site": ""},
        )
        site_key = _recurrence_analysis_cache_key(
            "user",
            ["user_provider_wind_breakdowndata"],
            {"provider": "", "site": "Site 1"},
        )

        self.assertNotEqual(provider_key, site_key)
        self.assertTrue(provider_key.startswith("recurrence-analysis:"))

    @patch("customer_dashboard.views.analyze_predictive_failures")
    @patch("customer_dashboard.views._load_breakdown_analysis_table")
    @patch("customer_dashboard.views._predictive_analysis_cache_key")
    @patch("customer_dashboard.views.cache.get")
    @patch("customer_dashboard.views.render")
    @patch("customer_dashboard.views._latest_breakdown_table")
    def test_prescriptive_cache_hit_skips_table_loading_and_model_training(
        self,
        latest_table,
        render,
        cache_get,
        cache_key,
        load_table,
        analyze,
    ):
        table_name = "test_user_provider_wind_breakdowndata"
        cursor_context = MagicMock()
        cursor_context.__enter__.return_value.fetchall.return_value = [
            (table_name,),
        ]
        latest_table.return_value = table_name
        cache_key.return_value = "cached-analysis-key"
        cached_analysis = {
            "predictions": [{"asset": "WTG-1"}],
            "classifier_status": "Trained",
        }
        cache_get.return_value = cached_analysis
        response = object()
        render.return_value = response
        request = RequestFactory().get(
            "/prescriptive-analysis/",
            {"target": "next_tbf_days"},
        )
        request.user = SimpleNamespace(username="test_user")

        with patch(
            "customer_dashboard.views.connection",
            SimpleNamespace(cursor=MagicMock(return_value=cursor_context)),
        ):
            result = _breakdown_analysis(
                request,
                default_btype="prescriptive",
            )

        self.assertIs(result, response)
        load_table.assert_not_called()
        analyze.assert_not_called()
        render.assert_called_once()
        self.assertEqual(render.call_args.args[1], "prescriptive_analysis.html")
        self.assertEqual(
            render.call_args.args[2]["predictions"],
            cached_analysis["predictions"],
        )
        self.assertNotIn(
            "solar_visualizations",
            render.call_args.args[2],
        )

    def test_prescriptive_csv_download_uses_cached_predictions(self):
        table_name = "test_user_provider_wind_breakdowndata"
        cursor_context = MagicMock()
        cursor_context.__enter__.return_value.fetchall.return_value = [
            (table_name,),
        ]
        csv_response = object()
        request = RequestFactory().get(
            "/prescriptive-analysis/",
            {"target": "next_tbf_days", "download": "csv"},
        )
        request.user = SimpleNamespace(username="test_user")
        request.session = {}

        with patch(
            "customer_dashboard.views.connection",
            SimpleNamespace(
                cursor=MagicMock(return_value=cursor_context)
            ),
        ), patch(
            "customer_dashboard.views._latest_breakdown_table",
            return_value=table_name,
        ), patch(
            "customer_dashboard.views._predictive_analysis_cache_key",
            return_value="cached-analysis-key",
        ), patch(
            "customer_dashboard.views.cache.get",
            return_value={"predictions": [{"component": "Gearbox"}]},
        ), patch(
            "customer_dashboard.views._prescriptive_analysis_csv_response",
            return_value=csv_response,
        ) as csv_response_builder, patch(
            "customer_dashboard.views._load_breakdown_analysis_table",
        ) as load_table, patch(
            "customer_dashboard.views.render",
        ) as render:
            response = _breakdown_analysis(
                request,
                default_btype="prescriptive",
            )

        self.assertIs(response, csv_response)
        csv_response_builder.assert_called_once_with(
            {"predictions": [{"component": "Gearbox"}]},
            "wind",
        )
        load_table.assert_not_called()
        render.assert_not_called()

    @patch("customer_dashboard.views._load_breakdown_analysis_table")
    @patch("customer_dashboard.views._recurrence_analysis_cache_key")
    @patch("customer_dashboard.views.cache.get")
    @patch("customer_dashboard.views.render")
    @patch("customer_dashboard.views._latest_breakdown_table")
    def test_recurrence_cache_hit_skips_table_loading(
        self,
        latest_table,
        render,
        cache_get,
        cache_key,
        load_table,
    ):
        table_name = "test_user_provider_wind_breakdowndata"
        cursor_context = MagicMock()
        cursor_context.__enter__.return_value.fetchall.return_value = [
            (table_name,),
        ]
        latest_table.return_value = table_name
        cache_key.return_value = "cached-recurrence-key"
        cached_context = {
            "alerts": [{"machine": "WTG-1"}],
            "chart_data": {"WTG-1": 1},
            "btype": "recurrence",
        }
        cache_get.return_value = cached_context
        response = object()
        render.return_value = response
        request = RequestFactory().get(
            "/recurrence-risk/",
            {"provider": "OEM A"},
        )
        request.user = SimpleNamespace(username="test_user")
        request.session = {}

        with patch(
            "customer_dashboard.views.connection",
            SimpleNamespace(cursor=MagicMock(return_value=cursor_context)),
        ):
            result = _breakdown_analysis(request, recurrence_only=True)

        self.assertIs(result, response)
        load_table.assert_not_called()
        self.assertEqual(request.session["bd_alerts"], cached_context["alerts"])
        self.assertEqual(render.call_args.args[2], cached_context)


class BreakdownDashboardSchemaTests(SimpleTestCase):
    def test_infers_provider_only_from_matching_user_and_energy_table_name(self):
        self.assertEqual(
            _breakdown_provider_from_table(
                "test_user_provider_a_wind_breakdowndata",
                "TEST_USER",
                "wind",
            ),
            "provider_a",
        )
        self.assertEqual(
            _breakdown_provider_from_table(
                "test_user_provider_a_wind",
                "test_user",
                "wind",
            ),
            "provider_a",
        )
        self.assertIsNone(
            _breakdown_provider_from_table(
                "other_user_provider_a_wind_breakdowndata",
                "test_user",
                "wind",
            )
        )
        self.assertIsNone(
            _breakdown_provider_from_table(
                "test_user_provider_a_solar_breakdowndata",
                "test_user",
                "wind",
            )
        )

    def test_selects_canonical_and_legacy_user_tables(self):
        tables = [
            "test_user_provider_wind_breakdowndata",
            "test_user_wind",
            "other_user_provider_wind_breakdowndata",
            "test_user_provider_solar",
        ]

        self.assertEqual(
            _user_breakdown_tables(tables, "test_user"),
            [
                "test_user_provider_wind_breakdowndata",
                "test_user_wind",
            ],
        )

    def test_selects_all_user_tables_for_only_the_requested_energy_type(self):
        tables = [
            "test_user_provider_a_wind_breakdowndata",
            "test_user_provider_b_wind_breakdowndata",
            "test_user_provider_solar_breakdowndata",
            "other_user_provider_wind_breakdowndata",
        ]

        self.assertEqual(
            _user_breakdown_tables_for_energy_type(tables, "test_user", "wind"),
            [
                "test_user_provider_a_wind_breakdowndata",
                "test_user_provider_b_wind_breakdowndata",
            ],
        )

    def test_wind_only_views_exclude_solar_breakdown_tables(self):
        tables = [
            "test_user_provider_wind_breakdowndata",
            "test_user_provider_solar_breakdowndata",
            "test_user_wind",
        ]

        self.assertEqual(
            _user_wind_breakdown_tables(tables, "test_user"),
            [
                "test_user_provider_wind_breakdowndata",
                "test_user_wind",
            ],
        )

    def test_resolves_canonical_breakdown_columns_case_insensitively(self):
        columns = [
            "GEN_DATE",
            "LOC_NO",
            "DURATION_HRS",
            "BREAKDOWN_REMARKS",
            "PROVIDER",
            "UPLOADED_BY",
        ]

        self.assertEqual(_breakdown_column(columns, "gen_date", "date"), "GEN_DATE")
        self.assertEqual(
            _breakdown_column(columns, "duration_hrs", "breakdown_hours"),
            "DURATION_HRS",
        )
        self.assertEqual(
            _breakdown_column(columns, "breakdown_remarks", "remarks"),
            "BREAKDOWN_REMARKS",
        )
        self.assertEqual(
            _breakdown_column(columns, "uploaded_by", "uploader"),
            "UPLOADED_BY",
        )

    def test_duration_hours_parse_as_numeric_hours(self):
        self.assertEqual(parse_time_to_hours("2.5"), 2.5)
        self.assertEqual(parse_time_to_hours("02:30"), 2.5)
        self.assertAlmostEqual(parse_time_to_hours("1 day 02:30:00"), 26.5)
        self.assertIsNone(parse_time_to_hours(None))
        self.assertIsNone(parse_time_to_hours(""))
        self.assertIsNone(parse_time_to_hours("-"))

    def test_missing_duration_can_be_derived_from_start_and_end(self):
        self.assertEqual(
            _duration_hours_from_bounds(
                pd.Timestamp("2025-01-01 10:00"),
                pd.Timestamp("2025-01-01 12:30"),
            ),
            2.5,
        )

    def test_parse_date_like_parses_various_formats(self):
        from customer_dashboard.data_service import parse_date_like
        from datetime import date
        self.assertEqual(parse_date_like("2025-01-15"), date(2025, 1, 15))
        self.assertEqual(parse_date_like("15-01-2025"), date(2025, 1, 15))
        self.assertIsNone(parse_date_like(None))
        self.assertIsNone(parse_date_like(""))

    def test_breakdown_log_ajax_response_structure(self):
        from unittest.mock import patch
        from django.http import JsonResponse
        from customer_dashboard.views import wind_breakdown_log

        factory = RequestFactory()
        request = factory.get("/wind_breakdown_log/?draw=1&start=0&length=10")
        request.user = User(username="test_user", is_staff=False)
        request.session = {}

        mock_result = {
            "records": [
                {
                    "date": "15-01-2025",
                    "sort_date": pd.Timestamp("2025-01-15"),
                    "state": "Gujarat",
                    "site": "Site A",
                    "wtg": "WTG01",
                    "provider": "Suzlon",
                    "uploaded_by": "admin",
                    "customer": "Test Customer",
                    "remark": "Grid Trip",
                    "breakdown_hours": 3.5,
                }
            ],
            "total_records": 1,
            "total_hours": 3.5,
            "total_wtgs_affected": 1,
            "total_sites_count": 1,
            "total_states_count": 1,
        }

        mock_ctx = {
            "providers": ["Suzlon"],
            "customers": ["Test Customer"],
            "states": ["Gujarat"],
            "sites": ["Site A"],
            "wtgs": ["WTG01"],
            "selected_providers": [],
            "selected_customers": [],
            "selected_states": [],
            "selected_sites": [],
            "selected_wtgs": [],
            "date_from": "",
            "date_to": "",
        }

        with patch("customer_dashboard.data_service.get_filter_context", return_value=mock_ctx), \
             patch("customer_dashboard.data_service.get_breakdown_log_data", return_value=mock_result):
            response = wind_breakdown_log(request)
            self.assertIsInstance(response, JsonResponse)
            import json
            data = json.loads(response.content)
            self.assertEqual(data["draw"], 1)
            self.assertEqual(data["recordsTotal"], 1)
            self.assertEqual(data["recordsFiltered"], 1)
            self.assertEqual(len(data["data"]), 1)
            self.assertEqual(data["data"][0]["wtg"], "WTG01")
            self.assertEqual(data["data"][0]["breakdown_hours"], 3.5)

    def test_open_breakdown_duration_is_measured_until_now(self):
        started = pd.Timestamp("2025-01-01 10:00", tz="Asia/Kolkata")
        now = pd.Timestamp("2025-01-08 10:00", tz="Asia/Kolkata").to_pydatetime()

        with patch("django.utils.timezone.now", return_value=now):
            duration = _duration_hours_until_now(started)

        self.assertEqual(duration, 168)


class BreakdownHoursDashboardDataTests(SimpleTestCase):
    def test_builds_template_datasets_and_summary_from_breakdown_totals(self):
        context = _build_breakdown_hours_dashboard_data(
            {"WTG-2": 1.25, "WTG-1": 10},
            {"WTG-2": 1, "WTG-1": 2},
            {"WTG-1": "OEM A"},
            {"2025-01": 4, "2025-03": 7},
            {"Gearbox": 8, "Generator": 3},
        )

        self.assertEqual(
            json.loads(context["all_wtgs_json"]),
            [
                {
                    "wtg": "WTG-1",
                    "hours": 10,
                    "incidents": 2,
                    "avg_incident_dur": 5,
                },
                {
                    "wtg": "WTG-2",
                    "hours": 1.25,
                    "incidents": 1,
                    "avg_incident_dur": 1.25,
                },
            ],
        )
        self.assertEqual(context["kpi_total_hrs"], 11.25)
        self.assertEqual(context["kpi_worst_wtg"], "WTG-1")
        self.assertEqual(context["kpi_total_incidents"], 3)
        self.assertEqual(context["kpi_total_wtgs"], 2)
        self.assertEqual(context["kpi_repeat_assets"], 1)
        self.assertEqual(context["kpi_repeat_asset_share"], 50)
        self.assertEqual(context["kpi_top_cause"], "Gearbox")
        self.assertEqual(context["kpi_top_cause_hrs"], 8)
        self.assertEqual(context["kpi_avg_trip_dur"], 3.75)
        self.assertEqual(context["table_data"][0]["oem"], "OEM A")
        self.assertEqual(context["table_data"][0]["avg_incident_dur"], 5)
        self.assertEqual(
            [
                (row["wtg"], row["priority_rank"], row["decision_signal"])
                for row in context["priority_table_data"]
            ],
            [
                ("WTG-1", 1, "Recurring + prolonged"),
                ("WTG-2", 2, "Within fleet average"),
            ],
        )
        self.assertEqual(
            json.loads(context["top_causes_json"]),
            [
                {"cause": "Gearbox", "hours": 8},
                {"cause": "Generator", "hours": 3},
            ],
        )
        self.assertEqual(
            json.loads(context["all_causes_json"]),
            [
                {"cause": "Gearbox", "hours": 8},
                {"cause": "Generator", "hours": 3},
            ],
        )
        monthly_categories = json.loads(context["monthly_cats_json"])
        monthly_values = json.loads(context["monthly_bd_json"])
        self.assertEqual(len(monthly_categories), 12)
        self.assertEqual(monthly_categories[-1], "Mar 2025")
        self.assertEqual(monthly_values[-3:], [4, 0, 7])
        self.assertEqual(
            json.loads(context["monthly_trend_json"]),
            [
                {"month": "2025-01", "hours": 4},
                {"month": "2025-02", "hours": 0},
                {"month": "2025-03", "hours": 7},
            ],
        )

    def test_empty_data_produces_safe_zero_kpis_and_empty_chart_datasets(self):
        context = _build_breakdown_hours_dashboard_data({}, {}, {}, {}, {})

        self.assertEqual(context["kpi_total_hrs"], 0)
        self.assertEqual(context["kpi_worst_wtg"], "N/A")
        self.assertEqual(context["kpi_avg_hrs"], 0)
        self.assertEqual(context["kpi_repeat_assets"], 0)
        self.assertEqual(context["kpi_repeat_asset_share"], 0)
        self.assertEqual(context["priority_table_data"], [])
        self.assertEqual(json.loads(context["all_wtgs_json"]), [])
        self.assertEqual(json.loads(context["monthly_cats_json"]), [])
        self.assertEqual(json.loads(context["monthly_trend_json"]), [])
        self.assertEqual(json.loads(context["top_causes_json"]), [])
        self.assertEqual(json.loads(context["all_causes_json"]), [])

    def test_canonical_overall_breakdown_populates_template_datasets(self):
        class Cursor:
            query = ""

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc_value, traceback):
                return False

            def execute(self, query, params=None):
                self.query = query

            def fetchall(self):
                query = self.query.lstrip()
                if query.startswith("SHOW COLUMNS"):
                    return [
                        ("loc_no",),
                        ("gen_date",),
                        ("duration_hrs",),
                        ("provider",),
                        ("system_name",),
                        ("standard_component",),
                        ("event_category",),
                        ("event_category_source",),
                        ("breakdown_remarks",),
                        ("rds_code",),
                    ]
                if query.startswith("SELECT `loc_no`, SUM("):
                    return [("WTG-1", 6, 2, "OEM A")]
                if query.startswith("SELECT `event_category`,"):
                    return [("FORCED_MAJOR", None, "Gearbox failure", "MDK20", 6)]
                if query.startswith("SELECT DATE_FORMAT"):
                    return [("2025-03", 6)]
                if query.startswith("SELECT COALESCE"):
                    return [("Mechanical / Gearbox", 6)]
                if "SELECT DISTINCT `provider`" in self.query:
                    return [("OEM A",)]
                if "SELECT DISTINCT `loc_no`" in self.query:
                    return [("WTG-1",)]
                return []

        request = RequestFactory().get(
            "/customer/dashboard_breakdown",
            {"provider": "OEM A", "wtg": "WTG-1", "date_from": "2025-03-01"},
        )
        with patch(
            "customer_dashboard.views.connection",
            SimpleNamespace(cursor=Cursor),
        ):
            context = _canonical_overall_breakdown_context(
                request,
                ["test_user_provider_wind_breakdowndata"],
            )

        self.assertEqual(context["kpi_total_hrs"], 6)
        self.assertEqual(context["kpi_top_cause"], "Mechanical / Gearbox")
        self.assertEqual(context["selected_providers"], ["OEM A"])
        self.assertEqual(context["selected_wtgs"], ["WTG-1"])
        self.assertEqual(json.loads(context["all_wtgs_json"]), [
            {
                "wtg": "WTG-1",
                "hours": 6,
                "incidents": 2,
                "avg_incident_dur": 3,
            },
        ])
        self.assertEqual(context["kpi_repeat_assets"], 1)
        self.assertEqual(context["kpi_repeat_asset_share"], 100)
        self.assertEqual(context["category_cards"][0]["code"], "FM")
        self.assertEqual(context["category_cards"][0]["count"], 1)
        self.assertEqual(context["category_cards"][0]["hours"], 6)

    def test_canonical_filter_infers_provider_for_tables_without_provider_column(self):
        class Cursor:
            query = ""

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc_value, traceback):
                return False

            def execute(self, query, params=None):
                self.query = query

            def fetchall(self):
                query = self.query.lstrip()
                if query.startswith("SHOW COLUMNS"):
                    return [("loc_no",), ("gen_date",), ("duration_hrs",)]
                if query.startswith("SELECT `loc_no`, SUM("):
                    return [("WTG-1", 6, 2, None)]
                if query.startswith("SELECT DATE_FORMAT"):
                    return [("2025-03", 6)]
                if "SELECT DISTINCT `loc_no`" in query:
                    return [("WTG-1",)]
                return []

        request = RequestFactory().get(
            "/customer/dashboard_breakdown",
            {"energy_type": "wind", "provider": "provider_a"},
        )
        request.user = SimpleNamespace(username="test_user")
        with patch(
            "customer_dashboard.views.connection",
            SimpleNamespace(cursor=Cursor),
        ):
            context = _canonical_overall_breakdown_context(
                request,
                ["test_user_provider_a_wind_breakdowndata"],
            )

        self.assertEqual(context["providers"], ["provider_a"])
        self.assertEqual(context["selected_providers"], ["provider_a"])
        self.assertEqual(context["kpi_total_hrs"], 6)

    def test_solar_predictive_classifies_uncategorized_breakdown_remarks_at_read_time(self):
        breakdown_table = "test_user_provider_solar_breakdowndata"
        breakdown_rows = pd.DataFrame([{
            "gen_date": "2025-10-29",
            "loc_no": "Z-15_PLANT",
            "breakdown_remarks": "Inverter tripped due to DC ground fault",
            "provider": "windworld",
            "site": "Zaheerabad",
            "parent_site": "Zaheerabad",
            "sub_asset_id": "Z-15_PLANT",
            "rds_code": "UNCATEGORIZED",
            "standard_component": "Unmapped Remark",
            "event_category": "UNSCHEDULED",
            "duration_hrs": 1.1,
            "capacity_weighted_hrs": 1.1,
            "actual_equipment_hrs": 1.1,
        }])
        cursor_context = MagicMock()
        cursor_context.__enter__.return_value.fetchall.return_value = [(breakdown_table,)]
        request = RequestFactory().get("/customer/solar-predictive-analysis/")
        request.user = SimpleNamespace(username="test_user")
        request.session = {"selected_energy_type": "solar"}
        matched_entry = SimpleNamespace(
            rds_code="MSA10",
            system_name="Electrical System",
            subsystem_name="Inverter System",
            standard_component="Central Inverter Unit",
        )
        matcher = MagicMock(return_value=(matched_entry, 0.9, "rule"))
        rendered = object()

        with patch(
            "customer_dashboard.views.connection",
            SimpleNamespace(cursor=MagicMock(return_value=cursor_context)),
        ), patch(
            "customer_dashboard.views._latest_breakdown_table",
            return_value=breakdown_table,
        ), patch(
            "customer_dashboard.views._predictive_analysis_cache_key",
            return_value="solar-live-rds-test-key",
        ), patch(
            "customer_dashboard.views.cache.get",
            return_value=None,
        ), patch(
            "customer_dashboard.views.cache.set",
        ), patch(
            "customer_dashboard.views._load_breakdown_analysis_table",
            return_value=(breakdown_rows, set()),
        ), patch(
            "customer_dashboard.views._load_solar_generation_history",
            return_value=pd.DataFrame(),
        ), patch(
            "accounts.breakdown_classification.build_catalog_matcher",
            return_value=matcher,
        ), patch(
            "customer_dashboard.views._attach_predictive_component_names",
            side_effect=lambda df, energy_type: df,
        ), patch(
            "customer_dashboard.views.render",
            return_value=rendered,
        ) as render_mock:
            result = _breakdown_analysis(
                request,
                default_btype="predictive",
                energy_type_override="solar",
            )

        self.assertIs(result, rendered)
        context = render_mock.call_args.args[2]
        self.assertEqual(len(context["predictions"]), 1)
        self.assertEqual(context["predictions"][0]["rds_code"], "MSA10")
        self.assertEqual(context["predictions"][0]["component"], "Central Inverter Unit")

    def test_multi_select_solar_location_and_provider_filtering(self):
        from customer_dashboard.recurrence_risk import filter_recurrence_events

        events = pd.DataFrame([
            {"provider": "windworld", "plant_site": "Zaheerabad", "solar_location": "Z-15", "site": "Z-15"},
            {"provider": "Suzlon", "plant_site": "Zaheerabad", "solar_location": "Z-17", "site": "Z-17"},
        ])

        filtered_z15 = filter_recurrence_events(events, {
            "provider": ["Suzlon", "Windworld"],
            "site": ["Zaheerabad"],
            "location": ["Z15"],
        })
        self.assertEqual(len(filtered_z15), 1)
        self.assertEqual(filtered_z15.iloc[0]["solar_location"], "Z-15")

        filtered_none = filter_recurrence_events(events, {"provider": ["Suzlon"], "location": ["Z15"]})
        self.assertTrue(filtered_none.empty)

    def test_normalize_solar_generation_table_extracts_z17_breakdown_rows(self):
        from customer_dashboard.views import _normalize_solar_generation_breakdown_rows

        raw = pd.DataFrame([
            {
                "gen_date": "2024-11-23",
                "site": "Zaheerabad",
                "parent_site": "Z17",
                "loc_no": "Z17",
                "gf": "00:00:00",
                "fm": "00:00:00",
                "s": "00:00:00",
                "u": "03:25:00",
                "weather_condition": "Good Irradiation",
                "breakdown_remarks": "Z-17 Inverter-04 Tripped due To R-phase IGBT Driver Board issue Total B/D=13 Hrs",
            },
            {
                "gen_date": "2025-11-30",
                "site": "Zaheerabad",
                "parent_site": "Z17",
                "loc_no": "Z17",
                "gf": "00:00:00",
                "fm": "00:00:00",
                "s": "00:00:00",
                "u": "00:00:00",
                "weather_condition": "Good Irradiation",
                "breakdown_remarks": "No breakdown",
            },
        ])

        normalized = _normalize_solar_generation_breakdown_rows(raw)
        self.assertEqual(len(normalized), 1)
        self.assertEqual(normalized.iloc[0]["parent_site"], "Z-17")
        self.assertEqual(normalized.iloc[0]["sub_asset_id"], "Z-17_INV-04")
        self.assertEqual(normalized.iloc[0]["event_category_source"], "U")
        self.assertEqual(normalized.iloc[0]["actual_equipment_hrs"], 13.0)

    def test_solar_predictive_falls_back_to_latest_observed_states_when_30d_window_empty(self):
        breakdown_table = "test_user_provider_solar_breakdowndata"
        breakdown_rows = pd.DataFrame([
            {
                "gen_date": "2025-08-01",
                "loc_no": "Z-17_INV-04",
                "breakdown_remarks": "Inverter tripped due to DC ground fault",
                "provider": "suzlon",
                "site": "Zaheerabad",
                "parent_site": "Z-17",
                "sub_asset_id": "Z-17_INV-04",
                "rds_code": "MSA10",
                "standard_component": "Central Inverter Unit",
                "subsystem_name": "Inverter System",
                "system_name": "Electrical System",
                "event_category": "UNSCHEDULED",
                "duration_hrs": 2.0,
                "capacity_weighted_hrs": 2.0,
                "actual_equipment_hrs": 2.0,
            }
        ])
        generation_history = pd.DataFrame([
            {"date": "2025-11-30", "site": "Zaheerabad", "location": "Z17", "daily_generation": 1200}
        ])
        cursor_context = MagicMock()
        cursor_context.__enter__.return_value.fetchall.return_value = [(breakdown_table,)]
        request = RequestFactory().get("/customer/solar-predictive-analysis/")
        request.user = SimpleNamespace(username="test_user")
        request.session = {"selected_energy_type": "solar"}
        rendered = object()

        with patch(
            "customer_dashboard.views.connection",
            SimpleNamespace(cursor=MagicMock(return_value=cursor_context)),
        ), patch(
            "customer_dashboard.views._latest_breakdown_table",
            return_value=breakdown_table,
        ), patch(
            "customer_dashboard.views._predictive_analysis_cache_key",
            return_value="solar-fallback-test-key",
        ), patch(
            "customer_dashboard.views.cache.get",
            return_value=None,
        ), patch(
            "customer_dashboard.views.cache.set",
        ), patch(
            "customer_dashboard.views._load_breakdown_analysis_table",
            return_value=(breakdown_rows, set()),
        ), patch(
            "customer_dashboard.views._load_solar_generation_history",
            return_value=generation_history,
        ), patch(
            "customer_dashboard.views._attach_predictive_component_names",
            side_effect=lambda df, energy_type: df,
        ), patch(
            "customer_dashboard.views.render",
            return_value=rendered,
        ) as render_mock:
            result = _breakdown_analysis(
                request,
                default_btype="predictive",
                energy_type_override="solar",
            )

        self.assertIs(result, rendered)
        context = render_mock.call_args.args[2]
        self.assertEqual(len(context["predictions"]), 1)
        self.assertEqual(context["predictions"][0]["asset"], "Z-17_INV-04")
