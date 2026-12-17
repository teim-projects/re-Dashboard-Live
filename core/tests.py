from types import SimpleNamespace
from unittest.mock import patch

from django.conf import settings
from django.test import RequestFactory, SimpleTestCase

from core import cache_utils
from core.views import build_expected_upload_tables, dashboard


class ExpectedUploadTablesTests(SimpleTestCase):
    def test_includes_base_name_when_only_breakdown_table_exists(self):
        tables = build_expected_upload_tables(
            ["testuser_provider_a_wind_breakdowndata"],
            [SimpleNamespace(username="testuser")],
            [SimpleNamespace(name="Provider A")],
            [SimpleNamespace(name="Wind")],
        )

        self.assertEqual(
            tables,
            [{
                "name": "testuser_provider_a_wind",
                "label": "testuser - Provider A - Wind",
            }],
        )

    def test_matches_provider_and_energy_names_containing_underscores(self):
        tables = build_expected_upload_tables(
            ["testuser_provider_name_wind_power"],
            [SimpleNamespace(username="testuser")],
            [SimpleNamespace(name="Provider Name")],
            [SimpleNamespace(name="Wind Power")],
        )

        self.assertEqual(len(tables), 1)
        self.assertEqual(tables[0]["name"], "testuser_provider_name_wind_power")

    def test_ignores_tables_without_a_matching_provider_and_energy_type(self):
        tables = build_expected_upload_tables(
            ["testuser_unknown_wind"],
            [SimpleNamespace(username="testuser")],
            [SimpleNamespace(name="Provider")],
            [SimpleNamespace(name="Wind")],
        )

        self.assertEqual(tables, [])


class DashboardEnergySelectionTests(SimpleTestCase):
    def test_wind_dashboard_sets_the_selected_energy_type(self):
        request = RequestFactory().get("/core/wind-dashboard/")
        request.user = SimpleNamespace(
            is_authenticated=True,
            is_superuser=False,
        )
        request.session = {}

        with patch("customer_dashboard.views.wind_dashboard"):
            dashboard(request)

        self.assertEqual(request.session["selected_energy_type"], "wind")


class PerformanceAndCacheConfigTests(SimpleTestCase):
    def test_gzip_middleware_db_pooling_and_cache_isolation(self):
        self.assertIn("django.middleware.gzip.GZipMiddleware", settings.MIDDLEWARE)
        self.assertLess(
            settings.MIDDLEWARE.index("django.middleware.security.SecurityMiddleware"),
            settings.MIDDLEWARE.index("django.middleware.gzip.GZipMiddleware"),
        )
        default_db = settings.DATABASES["default"]
        self.assertGreaterEqual(default_db.get("CONN_MAX_AGE", 0), 60)
        self.assertTrue(default_db.get("CONN_HEALTH_CHECKS"))
        default_cache = settings.CACHES["default"]
        self.assertTrue(default_cache.get("KEY_PREFIX"))
        self.assertGreaterEqual(default_cache.get("OPTIONS", {}).get("MAX_ENTRIES", 0), 500)

    def test_safe_cache_helpers_swallow_backend_errors(self):
        with patch.object(cache_utils.cache, "get", side_effect=RuntimeError("redis down")):
            self.assertEqual(cache_utils.safe_cache_get("k", default="fallback"), "fallback")

        with patch.object(cache_utils.cache, "set", side_effect=RuntimeError("redis down")):
            self.assertFalse(cache_utils.safe_cache_set("k", "v", timeout=60))

        with patch.object(cache_utils.cache, "delete", side_effect=RuntimeError("redis down")):
            cache_utils.safe_cache_delete("k")

    def test_invalidate_solar_metadata_cache_bumps_version(self):
        cache_utils.safe_cache_delete(cache_utils.SOLAR_SCHEMA_VERSION_KEY)
        v1 = cache_utils.get_solar_meta_version()
        cache_utils.invalidate_solar_metadata_cache()
        v2 = cache_utils.get_solar_meta_version()
        self.assertGreater(v2, v1)
