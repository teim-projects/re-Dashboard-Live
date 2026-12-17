import os
import tempfile
from django.test import SimpleTestCase
import pandas as pd
from openpyxl import Workbook
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from accounts.breakdown_mapping import (
    _solar_sub_asset_from_remarks,
    canonicalize_breakdown_dataframe,
    extract_solar_banner_location,
    fill_solar_unnamed_headers,
    has_required_breakdown_sources,
    is_solar_non_event_remark,
    is_solar_breakdown_only_upload,
    is_summary_sheet,
    resolve_solar_breakdown_mappings,
)
from accounts.breakdown_event_category import (
    classify_breakdown_display_category,
    event_category_source_code,
    normalize_event_category,
    resolve_event_category,
)
from accounts.breakdown_classification import build_catalog_matcher
from accounts.breakdown_ingestion import (
    breakdown_record_fingerprint,
    deduplicate_breakdown_dataframe,
    deduplicate_solar_breakdown_dataframe,
    enqueue_breakdown_classification_jobs,
    ensure_breakdown_deduplication,
    is_solar_breakdown_table,
    insert_mapped_breakdown_rows,
    normalize_breakdown_datetime_columns,
    solar_breakdown_record_key,
)
from accounts.models import BreakdownClassificationJob, Provider
from accounts.views import (
    _clean_structure_header,
    _build_breakdown_mapping_options,
    _create_provider_structure_tables,
    _find_breakdown_source_indexes,
    _has_breakdown_related_content,
    _provider_structure_sheet_type,
    SOLAR_BREAKDOWN_MAPPING_FIELDS,
    _read_provider_structure_sheet,
    _suggest_breakdown_mapping,
)


class MappingRecord:
    def __init__(self, source_header, canonical_header):
        self.source_header = source_header
        self.canonical_header = canonical_header


class BreakdownStructureMappingTests(SimpleTestCase):
    def test_summary_sheets_are_skipped_but_breakdown_sheets_are_not(self):
        self.assertTrue(is_summary_sheet("Breakdown Summary"))
        self.assertTrue(is_summary_sheet("Summary - Breakdown"))
        self.assertFalse(is_summary_sheet("Breakdown"))
        self.assertFalse(is_summary_sheet("Breakdown Data"))

    def test_time_only_values_are_combined_with_event_date(self):
        dataframe = pd.DataFrame([
            {
                "gen_date": pd.Timestamp("2026-11-25"),
                "start_time": "17:37:00",
                "end_time": "6:05 PM",
            },
            {
                "gen_date": pd.Timestamp("2026-11-26"),
                "start_time": 0.5,
                "end_time": pd.Timestamp("2026-11-26 13:15:00"),
            },
        ])

        normalized = normalize_breakdown_datetime_columns(dataframe)

        self.assertEqual(
            normalized.loc[0, "start_time"],
            pd.Timestamp("2026-11-25 17:37:00").to_pydatetime(),
        )
        self.assertEqual(
            normalized.loc[0, "end_time"],
            pd.Timestamp("2026-11-25 18:05:00").to_pydatetime(),
        )
        self.assertEqual(
            normalized.loc[1, "start_time"],
            pd.Timestamp("2026-11-26 12:00:00").to_pydatetime(),
        )
        self.assertEqual(
            normalized.loc[1, "end_time"],
            pd.Timestamp("2026-11-26 13:15:00").to_pydatetime(),
        )

    def test_invisible_excel_formatting_in_time_value_is_ignored(self):
        dataframe = pd.DataFrame([{
            "gen_date": pd.Timestamp("2026-11-25"),
            "start_time": "\u200e17:37:00\u200e",
        }])

        normalized = normalize_breakdown_datetime_columns(dataframe)

        self.assertEqual(
            normalized.loc[0, "start_time"],
            pd.Timestamp("2026-11-25 17:37:00").to_pydatetime(),
        )

    def test_excel_timedelta_time_is_combined_with_event_date(self):
        dataframe = pd.DataFrame([{
            "gen_date": pd.Timestamp("2026-11-25"),
            "start_time": pd.Timedelta(seconds=63420),
        }])

        normalized = normalize_breakdown_datetime_columns(dataframe)

        self.assertEqual(
            normalized.loc[0, "start_time"],
            pd.Timestamp("2026-11-25 17:37:00").to_pydatetime(),
        )

    def test_standard_time_parses_even_when_pattern_does_not_match(self):
        dataframe = pd.DataFrame([{
            "gen_date": pd.Timestamp("2026-11-25"),
            "start_time": "17:37:00",
        }])

        with patch("accounts.breakdown_ingestion.TIME_ONLY_PATTERN") as pattern:
            pattern.fullmatch.return_value = None
            normalized = normalize_breakdown_datetime_columns(dataframe)

        self.assertEqual(
            normalized.loc[0, "start_time"],
            pd.Timestamp("2026-11-25 17:37:00").to_pydatetime(),
        )

    def test_time_only_value_requires_a_valid_event_date(self):
        dataframe = pd.DataFrame([{
            "gen_date": None,
            "start_time": "17:37:00",
        }])

        with self.assertRaisesRegex(ValueError, "event date is missing or invalid"):
            normalize_breakdown_datetime_columns(dataframe)

    def test_dgr_sheet_routes_from_configured_breakdown_source_columns(self):
        mappings = [
            MappingRecord("event_date", "gen_date"),
            MappingRecord("wtg_number", "loc_no"),
            MappingRecord("fault_description", "breakdown_remarks"),
        ]

        self.assertTrue(
            has_required_breakdown_sources(
                ["event_date", "wtg_number", "fault_description", "energy_kwh"],
                mappings,
            )
        )
        self.assertFalse(
            has_required_breakdown_sources(
                ["event_date", "wtg_number", "energy_kwh"],
                mappings,
            )
        )

    def test_solar_breakdown_routes_without_a_mapped_asset_column(self):
        mappings = [
            MappingRecord("event_date", "gen_date"),
            MappingRecord("remarks", "breakdown_remarks"),
            MappingRecord("gf", "event_category_gf"),
        ]

        self.assertTrue(
            has_required_breakdown_sources(
                ["event_date", "remarks", "gf"],
                mappings,
            )
        )
        self.assertFalse(
            has_required_breakdown_sources(
                ["event_date", "remarks"],
                mappings,
            )
        )

    def test_solar_upload_resolves_saved_mappings_to_standard_dgr_headers(self):
        configured_mappings = [
            MappingRecord("old_date_header", "gen_date"),
            MappingRecord("old_remarks_header", "breakdown_remarks"),
            MappingRecord("old_fm_header", "event_category_fm"),
        ]
        columns = [
            "date",
            "gf",
            "fm",
            "u",
            "s",
            "breakdown_remarks",
        ]

        resolved_mappings = resolve_solar_breakdown_mappings(
            columns,
            configured_mappings,
        )

        self.assertTrue(has_required_breakdown_sources(columns, resolved_mappings))
        self.assertEqual(
            {mapping.source_header: mapping.canonical_header for mapping in resolved_mappings},
            {
                "date": "gen_date",
                "breakdown_remarks": "breakdown_remarks",
                "fm": "event_category_fm",
                "gf": "event_category_gf",
                "u": "event_category_u",
                "s": "event_category_s",
            },
        )

    def test_solar_upload_infers_breakdown_mappings_when_saved_mappings_are_missing(self):
        columns = ["date", "gf", "breakdown_remarks"]

        resolved_mappings = resolve_solar_breakdown_mappings(columns, [])

        self.assertTrue(has_required_breakdown_sources(columns, resolved_mappings))
        self.assertTrue(
            is_solar_breakdown_only_upload(
                "user_provider_solar",
                True,
                columns,
            )
        )

    def test_solar_upload_infers_unnamed_dgr_remark_column(self):
        columns = ["date", "gf", "unnamed_19"]

        mappings = resolve_solar_breakdown_mappings(columns, [])

        self.assertTrue(has_required_breakdown_sources(columns, mappings))
        self.assertEqual(
            {mapping.source_header: mapping.canonical_header for mapping in mappings}[
                "unnamed_19"
            ],
            "breakdown_remarks",
        )
        self.assertEqual(
            _suggest_breakdown_mapping(columns, "solar")["unnamed_19"],
            "breakdown_remarks",
        )

    def test_solar_upload_matches_punctuated_category_headers(self):
        columns = ["dgr_date", "f_m", "g_f", "breakdown_remark"]

        resolved_mappings = resolve_solar_breakdown_mappings(columns, [])

        self.assertTrue(has_required_breakdown_sources(columns, resolved_mappings))
        self.assertEqual(
            {mapping.source_header: mapping.canonical_header for mapping in resolved_mappings},
            {
                "dgr_date": "gen_date",
                "f_m": "event_category_fm",
                "g_f": "event_category_gf",
                "breakdown_remark": "breakdown_remarks",
            },
        )

    def test_solar_compound_remarks_split_and_allocate_durations(self):
        dataframe = pd.DataFrame([{
            "date": "2024-05-06",
            "breakdown_details": (
                "1) Z-17 Inverter-01 IGBT failure from 09:00 Hrs to 13:00 Hrs "
                "2) Feeder-04 tripped from 13:00 Hrs to 17:00 Hrs"
            ),
            "fm": 3.25,
        }])
        mappings = [
            MappingRecord("date", "gen_date"),
            MappingRecord("breakdown_details", "breakdown_remarks"),
            MappingRecord("fm", "event_category_fm"),
        ]

        rows, _ = canonicalize_breakdown_dataframe(
            dataframe,
            mappings,
            solar_banner_location="Z 17",
        )

        self.assertEqual(len(rows), 2)
        self.assertEqual(
            rows["sub_asset_id"].tolist(),
            ["Z-17_INV-01", "Z-17_FDR-04"],
        )
        self.assertEqual(
            rows["capacity_weighted_hrs"].tolist(),
            [1.625, 1.625],
        )
        self.assertEqual(
            rows["actual_equipment_hrs"].tolist(),
            [4.0, 4.0],
        )

    def test_solar_zero_hour_weather_and_nil_rows_skip_remark_parsing(self):
        dataframe = pd.DataFrame([
            {
                "date": "2026-11-27",
                "remarks": "Cloudy and Driziling",
                "weather": "Cloudy",
                "gf": 0,
                "fm": 0,
                "u": 0,
                "s": 0,
            },
            {
                "date": "2026-11-28",
                "remarks": "Nil",
                "weather": None,
                "gf": 0,
                "fm": 0,
                "u": 0,
                "s": 0,
            },
        ])
        mappings = [
            MappingRecord("date", "gen_date"),
            MappingRecord("remarks", "breakdown_remarks"),
            MappingRecord("weather", "weather"),
            MappingRecord("gf", "event_category_gf"),
            MappingRecord("fm", "event_category_fm"),
            MappingRecord("u", "event_category_u"),
            MappingRecord("s", "event_category_s"),
        ]

        with patch(
            "accounts.breakdown_mapping._split_solar_compound_remarks",
            side_effect=AssertionError("non-event remarks must not be parsed"),
        ):
            rows, _ = canonicalize_breakdown_dataframe(dataframe, mappings)

        self.assertTrue(rows.empty)
        self.assertTrue(is_solar_non_event_remark("Clear and Nil"))
        self.assertTrue(is_solar_non_event_remark(None, "Cloudy"))
        self.assertFalse(is_solar_non_event_remark("Inverter fault", "Cloudy"))

    def test_solar_compound_durations_split_equally_without_fault_times(self):
        dataframe = pd.DataFrame([{
            "date": "2024-05-06",
            "remarks": "1) Inverter-01 IGBT failure 2) Fedeer 2,3&4 tripped",
            "u": 3,
        }])
        mappings = [
            MappingRecord("date", "gen_date"),
            MappingRecord("remarks", "breakdown_remarks"),
            MappingRecord("u", "event_category_u"),
        ]

        rows, _ = canonicalize_breakdown_dataframe(
            dataframe,
            mappings,
            solar_banner_location="Z 17",
        )

        self.assertEqual(
            rows["sub_asset_id"].tolist(),
            ["Z-17_INV-01", "Z-17_FDR-2-3-4"],
        )
        self.assertEqual(rows["capacity_weighted_hrs"].tolist(), [1.5, 1.5])
        self.assertEqual(rows["actual_equipment_hrs"].tolist(), [1.5, 1.5])

    def test_solar_compound_durations_preserve_partial_explicit_weights(self):
        dataframe = pd.DataFrame([{
            "date": "2024-05-06",
            "remarks": (
                "1) Inverter-01 IGBT failure from 09:00 to 10:00 "
                "2) Inverter-02 IGBT failure from 09:00 to 12:00 "
                "3) Inverter-03 IGBT failure"
            ),
            "u": 6,
        }])
        mappings = [
            MappingRecord("date", "gen_date"),
            MappingRecord("remarks", "breakdown_remarks"),
            MappingRecord("u", "event_category_u"),
        ]

        rows, _ = canonicalize_breakdown_dataframe(dataframe, mappings)

        self.assertEqual(
            rows["capacity_weighted_hrs"].tolist(),
            [1.0, 3.0, 2.0],
        )

    def test_solar_unnamed_header_uses_label_from_previous_header_row(self):
        dataframe = pd.DataFrame(
            [["2024-05-06", "value"]],
            columns=["date", "Unnamed: 19"],
        )

        updated = fill_solar_unnamed_headers(
            dataframe,
            pd.Series(["", "Breakdown details"]),
        )

        self.assertEqual(
            list(updated.columns),
            ["date", "Breakdown details"],
        )

    def test_solar_excel_reader_restores_previous_row_breakdown_header(self):
        from core.views import read_excel_multi

        from customer_dashboard.views import (
            read_excel_multi as read_customer_excel_multi,
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            file_path = os.path.join(temp_dir, "solar.xlsx")
            workbook = Workbook()
            worksheet = workbook.active
            worksheet.title = "Daily"
            worksheet.cell(row=3, column=20, value="Breakdown details")
            worksheet.cell(row=4, column=1, value="Date")
            worksheet.cell(row=4, column=12, value="GF")
            worksheet.cell(row=4, column=13, value="FM")
            worksheet.cell(row=4, column=14, value="S")
            worksheet.cell(row=4, column=15, value="U")
            worksheet.cell(row=5, column=1, value="2024-05-06")
            worksheet.cell(row=5, column=20, value="Feeder_04 tripped")
            workbook.save(file_path)

            for reader in (read_excel_multi, read_customer_excel_multi):
                sheets = reader(
                    file_path,
                    ".xlsx",
                    solar_sheet=True,
                )
                self.assertIn("Breakdown details", sheets["Daily"].columns)
                self.assertEqual(
                    sheets["Daily"].loc[0, "Breakdown details"],
                    "Feeder_04 tripped",
                )

    def test_solar_dgr_only_upload_skips_generation_table_validation(self):
        source_columns = ["date", "remarks", "gf", "fm", "u", "s"]
        self.assertTrue(
            is_solar_breakdown_only_upload(
                "user_provider_solar",
                True,
                source_columns,
            )
        )
        self.assertFalse(
            is_solar_breakdown_only_upload(
                "user_provider_solar",
                True,
                ["date", "site", "location", *source_columns],
            )
        )
        self.assertFalse(
            is_solar_breakdown_only_upload(
                "user_provider_solar",
                False,
                source_columns,
            )
        )
        self.assertFalse(
            is_solar_breakdown_only_upload(
                "user_provider_wind",
                True,
                source_columns,
            )
        )

    def test_mapped_dgr_rows_are_canonicalized_and_get_upload_metadata(self):
        dataframe = pd.DataFrame([{
            "event_date": pd.Timestamp("2026-11-16"),
            "wtg_number": "WTG-1",
            "fault_description": "Gearbox issue",
        }])
        mappings = [
            MappingRecord("event_date", "gen_date"),
            MappingRecord("wtg_number", "loc_no"),
            MappingRecord("fault_description", "breakdown_remarks"),
        ]

        with patch(
            "accounts.breakdown_ingestion.insert_canonical_breakdown_rows",
            return_value=(1, 0),
        ) as insert_rows:
            result = insert_mapped_breakdown_rows(
                "test_user_provider_wind_breakdowndata",
                dataframe,
                mappings,
                {
                    "provider": "provider",
                    "energy_type": "wind",
                    "uploaded_by": "test_user",
                },
            )

        self.assertEqual(result, (1, 0))
        inserted_table, canonical_rows = insert_rows.call_args.args
        self.assertEqual(inserted_table, "test_user_provider_wind_breakdowndata")
        self.assertEqual(
            canonical_rows.loc[0, "gen_date"],
            dataframe.loc[0, "event_date"],
        )
        self.assertEqual(canonical_rows.loc[0, "loc_no"], "WTG-1")
        self.assertEqual(canonical_rows.loc[0, "breakdown_remarks"], "Gearbox issue")
        self.assertEqual(canonical_rows.loc[0, "provider"], "provider")
        self.assertEqual(canonical_rows.loc[0, "uploaded_by"], "test_user")
        self.assertNotIn("energy_type", canonical_rows.columns)

    def test_structure_reader_skips_title_and_blank_rows_before_headers(self):
        dataframe = pd.DataFrame([
            ["Provider generation structure", None, None],
            [None, None, None],
            ["Generation Date", "WTG No.", "Error Description"],
            ["2026-01-01", "WTG-1", "Gearbox issue"],
        ])

        result = _read_provider_structure_sheet(dataframe)

        self.assertEqual(
            list(result.columns),
            ["Generation Date", "WTG No.", "Error Description"],
        )

    def test_scanned_cell_options_include_all_rows_before_numeric_row(self):
        dataframe = pd.DataFrame([
            ["Provider generation structure", None, None],
            ["Date", "Error Description", "WTG"],
            ["Date field", "Remarks field", "Asset field"],
            ["generation date", "Gearbox error", "WTG-001"],
            ["generation date", "Gearbox error", "WTG-001"],
            [pd.Timestamp("2026-01-01"), "hidden remarks", "WTG-002"],
            [100, "after numeric", "WTG-003"],
        ])
        structure = _read_provider_structure_sheet(dataframe)
        headers = [_clean_structure_header(header) for header in structure.columns]
        options = _build_breakdown_mapping_options(
            headers,
            structure,
            include_cell_values=_has_breakdown_related_content(structure),
        )

        self.assertIn(
            ("hidden remarks", "hidden_remarks"),
            [(option["name"], option["source_header"]) for option in options],
        )
        self.assertIn(
            "Provider generation structure",
            [option["name"] for option in options],
        )
        self.assertEqual(
            [option["name"] for option in options].count("Gearbox error"),
            2,
        )
        option_names = [option["name"] for option in options]
        self.assertIn("hidden remarks", option_names)
        self.assertIn("2026-01-01 00:00:00", option_names)
        self.assertNotIn("after numeric", option_names)
        self.assertIn("Error Description", option_names)

        numeric_stop = pd.DataFrame([
            ["Date", "Error Description"],
            ["remarks label", "description label"],
            [100, "hidden error label"],
        ])
        numeric_structure = _read_provider_structure_sheet(numeric_stop)
        numeric_headers = [
            _clean_structure_header(header)
            for header in numeric_structure.columns
        ]
        numeric_options = _build_breakdown_mapping_options(
            numeric_headers,
            numeric_structure,
            include_cell_values=True,
        )
        self.assertNotIn(
            "hidden error label",
            [option["name"] for option in numeric_options],
        )

    def test_scanned_cell_options_continue_after_five_consecutive_blank_columns(self):
        dataframe = pd.DataFrame([
            [
                "Column A", "Column B", "Column C", "Column D", "Column E",
                "Column F", "Column G", "Column H", "Column I", "Column J",
            ],
            ["A", None, "B", None, None, None, None, None, "C", "D"],
            [1, 2, 3, 4, 5, 6, 7, 8, 9, 10],
        ])
        structure = _read_provider_structure_sheet(dataframe)
        headers = [_clean_structure_header(header) for header in structure.columns]
        options = _build_breakdown_mapping_options(
            headers,
            structure,
            include_cell_values=True,
        )

        self.assertEqual(
            [option["name"] for option in options],
            [
                "Column A", "Column B", "Column C", "Column D", "Column E",
                "Column F", "Column G", "Column H", "Column I", "Column J",
                "A", "B", "C", "D",
            ],
        )

    def test_scanned_cell_options_continue_after_four_consecutive_blank_columns(self):
        dataframe = pd.DataFrame([
            ["Column A", "Column B", "Column C", "Column D", "Column E", "Column F", "Column G", "Column H"],
            ["A", None, "B", None, None, None, None, "C"],
            [1, 2, 3, 4, 5, 6, 7, 8],
        ])
        structure = _read_provider_structure_sheet(dataframe)
        headers = [_clean_structure_header(header) for header in structure.columns]
        options = _build_breakdown_mapping_options(
            headers,
            structure,
            include_cell_values=True,
        )

        self.assertEqual(
            [option["name"] for option in options],
            [
                "Column A", "Column B", "Column C", "Column D",
                "Column E", "Column F", "Column G", "Column H",
                "A", "B", "C",
            ],
        )

    def test_breakdown_summary_sheet_is_ignored(self):
        self.assertIsNone(_provider_structure_sheet_type("Breakdown Summary"))
        self.assertIsNone(_provider_structure_sheet_type("BREAKDOWN_SUMMARY"))
        self.assertIsNone(_provider_structure_sheet_type("Generation Summary"))
        self.assertEqual(_provider_structure_sheet_type("Breakdown Data"), "breakdown")
        self.assertEqual(_provider_structure_sheet_type("Error Log"), "breakdown")
        self.assertEqual(_provider_structure_sheet_type("Remarks"), "breakdown")
        self.assertEqual(_provider_structure_sheet_type("Description"), "breakdown")

    def test_explicit_error_sheet_takes_priority_over_header_fallback(self):
        sheets = [
            {"name": "Generation", "headers": ["date", "remarks"]},
            {"name": "Error Log", "headers": ["date", "description"]},
        ]

        self.assertEqual(_find_breakdown_source_indexes(sheets), [1])

    def test_generation_named_sheet_is_used_for_breakdown_header_fallback(self):
        sheets = [
            {"name": "Breakdown Summary", "headers": ["remarks"]},
            {"name": "WTG Generation", "headers": ["date", "error_description"]},
            {"name": "DGR", "headers": ["fault"]},
        ]

        self.assertEqual(_find_breakdown_source_indexes(sheets), [1])

    def test_wind_breakdown_headers_are_detected_on_generically_named_sheet(self):
        sheets = [
            {
                "name": "Generation",
                "headers": ["Date", "WTG", "Daily Generation"],
            },
            {
                "name": "Alarm Log",
                "headers": ["Failure Date", "WTG No.", "Fault Description"],
            },
        ]

        breakdown_indexes = _find_breakdown_source_indexes(sheets)

        self.assertEqual(breakdown_indexes, [1])
        normalized_headers = [
            _clean_structure_header(header)
            for header in sheets[1]["headers"]
        ]
        options = _build_breakdown_mapping_options(
            normalized_headers,
            pd.DataFrame(columns=normalized_headers),
            include_cell_values=False,
            energy_type_name="wind",
        )
        self.assertEqual(
            [option["source_header"] for option in options],
            ["failure_date", "wtg_no", "fault_description"],
        )

    def test_related_content_in_next_15_rows_triggers_mapping_with_all_headers(self):
        dataframe = pd.DataFrame(
            [["normal data"]] * 14 + [["gearbox error reported"]]
        )
        sheets = [{
            "name": "Generation",
            "headers": ["date", "wtg", "component", "status"],
            "has_breakdown_related_content": _has_breakdown_related_content(dataframe),
        }]

        self.assertEqual(_find_breakdown_source_indexes(sheets), [0])
        self.assertEqual(
            sheets[0]["headers"],
            ["date", "wtg", "component", "status"],
        )
        self.assertFalse(
            _has_breakdown_related_content(
                pd.DataFrame([["normal data"]] * 15 + [["error in row 16"]])
            )
        )

    def test_first_non_summary_sheet_is_fallback_when_no_generation_name_exists(self):
        sheets = [
            {"name": "Summary", "headers": ["remarks"]},
            {"name": "Provider Data", "headers": ["date", "remarks"]},
            {"name": "Other Data", "headers": ["description"]},
        ]

        self.assertEqual(_find_breakdown_source_indexes(sheets), [1])

    def test_generation_sheet_creates_both_generation_and_breakdown_tables(self):
        pending = {
            "provider_name": "senvion",
            "selected_username": "test_user",
            "user_id": 1,
            "energy_type_name": "wind",
            "breakdown_source_sheet_index": 0,
            "mappings": {
                "0": {
                    "date": "gen_date",
                    "wtg": "loc_no",
                    "error_description": "breakdown_remarks",
                },
            },
            "sheets": [{
                "name": "Generation",
                "headers": ["date", "wtg", "error_description"],
            }],
        }

        database_connection = MagicMock()
        with (
            patch(
                "accounts.views.Provider.objects.get_or_create",
                return_value=(Provider(name="senvion"), True),
            ),
            patch(
                "accounts.views.UserProvider.objects.get_or_create",
                return_value=(MagicMock(), True),
            ),
            patch("accounts.views.ProviderColumnMapping.objects.filter"),
            patch("accounts.views.ProviderColumnMapping.objects.bulk_create"),
            patch("accounts.views.connection", database_connection),
        ):
            tables = _create_provider_structure_tables(pending)

        self.assertEqual(
            tables,
            [
                "test_user_senvion_wind",
                "test_user_senvion_wind_breakdowndata",
            ],
        )
        executed_sql = [
            call.args[0]
            for call in database_connection.cursor.return_value
            .__enter__.return_value.execute.call_args_list
        ]
        create_statements = [
            sql for sql in executed_sql
            if sql.lstrip().startswith("CREATE TABLE")
        ]
        breakdown_create_sql = next(
            sql for sql in create_statements if "_breakdowndata" in sql
        )
        generation_create_sql = next(
            sql for sql in create_statements if "_breakdowndata" not in sql
        )
        self.assertNotIn("`energy_type`", breakdown_create_sql)
        self.assertNotIn("`weather`", breakdown_create_sql)
        self.assertIn("`energy_type`", generation_create_sql)

    def test_solar_provider_structure_adds_weather_to_main_table(self):
        pending = {
            "provider_name": "solar_oem",
            "selected_username": "test_user",
            "user_id": 1,
            "energy_type_name": "solar",
            "sheets": [{
                "name": "Generation",
                "headers": ["date", "daily_generation"],
            }],
        }

        database_connection = MagicMock()
        with (
            patch(
                "accounts.views.Provider.objects.get_or_create",
                return_value=(Provider(name="solar_oem"), True),
            ),
            patch(
                "accounts.views.UserProvider.objects.get_or_create",
                return_value=(MagicMock(), True),
            ),
            patch("accounts.views.connection", database_connection),
        ):
            tables = _create_provider_structure_tables(pending)

        create_sql = next(
            call.args[0]
            for call in database_connection.cursor.return_value
            .__enter__.return_value.execute.call_args_list
            if call.args[0].lstrip().startswith("CREATE TABLE")
        )
        self.assertEqual(tables, ["test_user_solar_oem_solar"])
        self.assertIn("`weather` TEXT NULL", create_sql)
        self.assertIn("`date` DATE NULL", create_sql)
        self.assertIn("`site` VARCHAR(255) NULL", create_sql)
        self.assertIn("`location` VARCHAR(255) NULL", create_sql)
        executed_sql = [
            call.args[0]
            for call in database_connection.cursor.return_value
            .__enter__.return_value.execute.call_args_list
        ]
        self.assertIn(
            "ALTER TABLE `test_user_solar_oem_solar` "
            "ADD COLUMN `weather` TEXT NULL",
            executed_sql,
        )

    def test_solar_weather_mapping_is_saved_and_added_to_breakdown_table(self):
        pending = {
            "provider_name": "solar_oem",
            "selected_username": "test_user",
            "user_id": 1,
            "energy_type_name": "solar",
            "mappings": {
                "0": {
                    "date": "gen_date",
                    "remarks": "breakdown_remarks",
                    "gf": "event_category_gf",
                    "weather_condition": "weather",
                },
            },
            "sheets": [{
                "name": "Breakdown Data",
                "headers": ["date", "remarks", "gf", "weather_condition"],
            }],
        }

        database_connection = MagicMock()
        with (
            patch(
                "accounts.views.Provider.objects.get_or_create",
                return_value=(Provider(name="solar_oem"), True),
            ),
            patch(
                "accounts.views.UserProvider.objects.get_or_create",
                return_value=(MagicMock(), True),
            ),
            patch("accounts.views.ProviderColumnMapping.objects.filter"),
            patch(
                "accounts.views.ProviderColumnMapping.objects.bulk_create",
            ) as bulk_create,
            patch("accounts.views.connection", database_connection),
        ):
            tables = _create_provider_structure_tables(pending)

        create_sql = next(
            call.args[0]
            for call in database_connection.cursor.return_value
            .__enter__.return_value.execute.call_args_list
            if call.args[0].lstrip().startswith("CREATE TABLE")
        )
        self.assertEqual(
            tables,
            ["test_user_solar_oem_solar_breakdowndata"],
        )
        self.assertIn("`weather` VARCHAR(100) NULL", create_sql)
        saved_mappings = bulk_create.call_args.args[0]
        self.assertTrue(any(
            mapping.source_header == "weather_condition"
            and mapping.canonical_header == "weather"
            for mapping in saved_mappings
        ))

    def test_provider_structure_returns_each_created_table_once(self):
        pending = {
            "provider_name": "senvion",
            "selected_username": "test_user",
            "user_id": 1,
            "energy_type_name": "wind",
            "sheets": [
                {"name": f"Sheet{index}", "headers": ["date", f"column_{index}"]}
                for index in range(5)
            ],
        }

        with (
            patch(
                "accounts.views.Provider.objects.get_or_create",
                return_value=(MagicMock(), True),
            ),
            patch(
                "accounts.views.UserProvider.objects.get_or_create",
                return_value=(MagicMock(), True),
            ),
            patch("accounts.views.connection"),
        ):
            tables = _create_provider_structure_tables(pending)

        self.assertEqual(tables, ["test_user_senvion_wind"])

    def test_oem_category_shorthands_are_normalized(self):
        self.assertEqual(normalize_event_category("pm"), "SCHEDULED")
        self.assertEqual(
            normalize_event_category("gf"),
            "EXTERNAL_FORCE_MAJEURE",
        )
        self.assertEqual(normalize_event_category("maj"), "FORCED_MAJOR")
        self.assertEqual(normalize_event_category("u"), "UNSCHEDULED")
        self.assertIsNone(normalize_event_category("unknown"))

    def test_category_fallback_uses_taxonomy_then_remark_then_duration(self):
        self.assertEqual(
            resolve_event_category(None, "MXA10", "annual inspection", 1),
            "EXTERNAL_FORCE_MAJEURE",
        )
        self.assertEqual(
            resolve_event_category(None, "MDK20", "preventive gearbox inspection", 15),
            "SCHEDULED",
        )
        self.assertEqual(
            resolve_event_category(None, "MDK20", "gearbox failure", 1),
            "FORCED_MAJOR",
        )
        self.assertEqual(
            resolve_event_category(None, "OTHER", "equipment trip", 12),
            "FORCED_MAJOR",
        )
        self.assertEqual(
            resolve_event_category(None, "OTHER", "equipment trip", 2),
            "UNSCHEDULED",
        )

    def test_mapped_canonical_event_category_is_preserved(self):
        self.assertEqual(
            resolve_event_category(
                "SCHEDULED", "MXA10", "grid outage", 20
            ),
            "SCHEDULED",
        )

    def test_dashboard_categories_preserve_codes_and_classify_remarks(self):
        self.assertEqual(
            classify_breakdown_display_category(
                category="EXTERNAL_FORCE_MAJEURE",
                category_source="GF",
                raw_remark="Inverter trip",
            ),
            "GF",
        )
        self.assertEqual(
            classify_breakdown_display_category(
                category="FORCED_MAJOR",
                raw_remark="Gearbox failure",
            ),
            "FM",
        )
        self.assertEqual(
            classify_breakdown_display_category(
                category="FORCED_MAJOR",
                category_source="U",
                raw_remark="Long equipment outage",
            ),
            "FM",
        )
        self.assertEqual(
            classify_breakdown_display_category(raw_remark="Grid feeder outage"),
            "GF",
        )
        self.assertEqual(
            classify_breakdown_display_category(raw_remark="Planned annual service"),
            "S",
        )
        self.assertEqual(
            classify_breakdown_display_category(raw_remark="Unplanned inverter trip"),
            "U",
        )
        self.assertEqual(event_category_source_code("FM"), "FM")
        self.assertIsNone(event_category_source_code("FORCED_MAJOR"))

    def test_provider_category_is_normalized_during_mapping(self):
        dataframe = pd.DataFrame({
            "event_date": ["2026-01-01", "2026-01-02", "2026-01-03"],
            "wtg": ["WTG-1", "WTG-2", "WTG-3"],
            "remarks": ["scheduled maintenance", "grid fault", "major outage"],
            "category_code": ["PM", "GF", "FM"],
        })
        mappings = [
            MappingRecord("event_date", "gen_date"),
            MappingRecord("wtg", "loc_no"),
            MappingRecord("remarks", "breakdown_remarks"),
            MappingRecord("category_code", "event_category"),
        ]

        result, _ = canonicalize_breakdown_dataframe(dataframe, mappings)

        self.assertEqual(
            result["event_category"].tolist(),
            ["SCHEDULED", "EXTERNAL_FORCE_MAJEURE", "EXTERNAL_FORCE_MAJEURE"],
        )
        self.assertEqual(
            result["event_category_source"].tolist(),
            [None, "GF", "FM"],
        )

    def test_solar_category_duration_columns_expand_to_breakdown_rows(self):
        dataframe = pd.DataFrame({
            "event_date": ["2026-01-01", "2026-01-02", "2026-01-03"],
            "wtg": ["WTG-1", "WTG-2", "WTG-3"],
            "remarks": ["INV-04 Fault", "FDR-04 issue", "No outage"],
            "fm_hours": [1, 0, 0],
            "gf_hours": [1, 0, 0],
            "u_hours": [12, "11:30:00", 0],
            "s_hours": ["00:30:00", 0, 0],
        })
        mappings = [
            MappingRecord("event_date", "gen_date"),
            MappingRecord("remarks", "breakdown_remarks"),
            MappingRecord("fm_hours", "event_category_fm"),
            MappingRecord("gf_hours", "event_category_gf"),
            MappingRecord("u_hours", "event_category_u"),
            MappingRecord("s_hours", "event_category_s"),
        ]

        result, _ = canonicalize_breakdown_dataframe(
            dataframe,
            mappings,
            solar_banner_location="Z 17",
        )

        self.assertEqual(
            list(zip(
                result["event_category_source"],
                result["event_category"],
                result["duration_hrs"],
            )),
            [
                ("FM", "EXTERNAL_FORCE_MAJEURE", 1.0),
                ("GF", "EXTERNAL_FORCE_MAJEURE", 1.0),
                ("U", "FORCED_MAJOR", 12.0),
                ("S", "SCHEDULED", 0.5),
                ("U", "UNSCHEDULED", 11.5),
            ],
        )
        deduplicated, duplicate_count = deduplicate_breakdown_dataframe(result)
        self.assertEqual(len(deduplicated), 5)
        self.assertEqual(duplicate_count, 0)
        self.assertEqual(
            result["loc_no"].tolist(),
            [
                "Z-17_INV-04",
                "Z-17_INV-04",
                "Z-17_INV-04",
                "Z-17_INV-04",
                "Z-17_FDR-04",
            ],
        )

    def test_solar_location_uses_banner_then_filename_fallback(self):
        self.assertEqual(
            extract_solar_banner_location([
                ("DGR Report", None),
                ("Location No :", "Z 17"),
            ]),
            "Z-17",
        )

        dataframe = pd.DataFrame({
            "date": ["2026-01-01"],
            "remarks": ["FDR-04 outage"],
            "gf": [1],
        })
        mappings = [
            MappingRecord("date", "gen_date"),
            MappingRecord("remarks", "breakdown_remarks"),
            MappingRecord("gf", "event_category_gf"),
        ]
        result, _ = canonicalize_breakdown_dataframe(
            dataframe,
            mappings,
            source_filename="DGR_Z17.xlsx",
        )
        self.assertEqual(result.loc[0, "loc_no"], "Z-17_FDR-04")
        self.assertEqual(
            _solar_sub_asset_from_remarks("Fedeer 2,3&4 tripped"),
            "FDR-2-3-4",
        )

    def test_solar_location_falls_back_to_provider_site_name(self):
        dataframe = pd.DataFrame({
            "date": ["2026-01-01"],
            "site_name": ["North Block"],
            "remarks": ["INV-04 outage"],
            "gf": [1],
        })
        mappings = [
            MappingRecord("date", "gen_date"),
            MappingRecord("remarks", "breakdown_remarks"),
            MappingRecord("gf", "event_category_gf"),
        ]

        result, _ = canonicalize_breakdown_dataframe(dataframe, mappings)

        self.assertEqual(result.loc[0, "loc_no"], "NORTH-BLOCK_INV-04")

    def test_solar_category_mapping_rejects_invalid_duration_values(self):
        dataframe = pd.DataFrame({
            "event_date": ["2026-01-01"],
            "wtg": ["WTG-1"],
            "remarks": ["Outage"],
            "fm_hours": ["unknown"],
        })
        mappings = [
            MappingRecord("event_date", "gen_date"),
            MappingRecord("wtg", "loc_no"),
            MappingRecord("remarks", "breakdown_remarks"),
            MappingRecord("fm_hours", "event_category_fm"),
        ]

        with self.assertRaisesRegex(ValueError, "Invalid duration"):
            canonicalize_breakdown_dataframe(dataframe, mappings)

    def test_enqueue_is_idempotent_for_reused_record_ids(self):
        manager = BreakdownClassificationJob.objects
        with (
            patch.object(manager, "bulk_create") as bulk_create,
            patch.object(manager, "filter") as filter_jobs,
        ):
            enqueue_breakdown_classification_jobs("provider_breakdowndata", [1, 2])

        jobs = bulk_create.call_args.args[0]
        self.assertEqual([job.record_id for job in jobs], [1, 2])
        self.assertTrue(bulk_create.call_args.kwargs["ignore_conflicts"])
        filter_jobs.assert_called_once_with(
            table_name="provider_breakdowndata",
            record_id__in=[1, 2],
        )
        filter_jobs.return_value.update.assert_called_once()
        self.assertEqual(
            filter_jobs.return_value.update.call_args.kwargs["status"],
            BreakdownClassificationJob.Status.PENDING,
        )

    def test_existing_unique_fingerprint_index_is_not_created_again(self):
        cursor = MagicMock()
        cursor.__enter__.return_value = cursor
        columns = [
            "id",
            "provider_id",
            "site",
            "gen_date",
            "loc_no",
            "breakdown_remarks",
            "start_time",
            "end_time",
            "duration_hrs",
            "event_category",
            "record_fingerprint",
            "state",
            "rds_code",
            "system_name",
            "standard_component",
            "classification_status",
            "classification_confidence",
            "classification_processed_at",
        ]
        cursor.fetchall.side_effect = [
            [(column,) for column in columns],
            [("breakdown_remarks", "text", "utf8_general_ci")],
            [(
                "provider_breakdowndata",
                0,
                "uq_record_fingerprint",
                1,
                "record_fingerprint",
            )],
        ]

        with patch(
            "accounts.breakdown_ingestion.connection"
        ) as database:
            database.cursor.return_value = cursor
            ensure_breakdown_deduplication("provider_breakdowndata")

        self.assertEqual(
            [call.args[0] for call in cursor.execute.call_args_list],
            [
                "SHOW COLUMNS FROM `provider_breakdowndata`",
                "ALTER TABLE `provider_breakdowndata` ADD COLUMN "
                "`event_category_source` VARCHAR(8) NULL",
                "SHOW FULL COLUMNS FROM `provider_breakdowndata`",
                "ALTER TABLE `provider_breakdowndata` CONVERT TO CHARACTER SET "
                "utf8mb4 COLLATE utf8mb4_unicode_ci",
                "SHOW INDEX FROM `provider_breakdowndata`",
            ],
        )

    def test_solar_deduplication_backfills_composite_key_index(self):
        cursor = MagicMock()
        cursor.__enter__.return_value = cursor
        columns = [
            "id", "provider_id", "site", "gen_date", "loc_no",
            "breakdown_remarks", "start_time", "end_time", "duration_hrs",
            "event_category", "event_category_source", "record_fingerprint",
            "state", "rds_code", "system_name", "standard_component",
            "classification_status", "classification_confidence",
            "classification_processed_at", "parent_site", "sub_asset_id",
            "capacity_weighted_hrs", "actual_equipment_hrs",
        ]
        existing_index = (
            "provider_solar_breakdowndata",
            0,
            "uq_record_fingerprint",
            1,
            "record_fingerprint",
        )
        duplicate_records = [
            (
                1, "Z-17", pd.Timestamp("2026-10-01"), "Z-17_INV-01",
                "Z-17_INV-01", "GF", "EXTERNAL_FORCE_MAJEURE", "Z-17", "old-1",
            ),
            (
                2, "Z-17", pd.Timestamp("2026-10-01"), "Z-17_INV-01",
                "Z-17_INV-01", "GF", "EXTERNAL_FORCE_MAJEURE", "Z-17", "old-2",
            ),
        ]
        cursor.fetchall.side_effect = [
            [(column,) for column in columns],
            [("gen_date", "datetime", "utf8mb4_general_ci")],
            [existing_index],
            duplicate_records,
        ]

        with patch("accounts.breakdown_ingestion.connection") as database:
            database.cursor.return_value = cursor
            ensure_breakdown_deduplication(
                "provider_solar_breakdowndata"
            )

        executed_sql = [call.args[0] for call in cursor.execute.call_args_list]
        self.assertIn(
            "DELETE FROM `provider_solar_breakdowndata` WHERE `id` IN (%s)",
            executed_sql,
        )
        self.assertIn(
            "CREATE UNIQUE INDEX `uq_solar_breakdown_key` "
            "ON `provider_solar_breakdowndata` (`solar_record_key`)",
            executed_sql,
        )
        self.assertLess(
            executed_sql.index(
                "DELETE FROM `provider_solar_breakdowndata` WHERE `id` IN (%s)"
            ),
            executed_sql.index(
                "CREATE UNIQUE INDEX `uq_solar_breakdown_key` "
                "ON `provider_solar_breakdowndata` (`solar_record_key`)"
            ),
        )
        cursor.executemany.assert_called_once()

    def test_provider_headers_are_normalized_and_suggested(self):
        headers = [
            _clean_structure_header(name)
            for name in (
                "Date", "WTG No.", "Site Name", "State Name",
                "Breakdown Remarks", "Unused notes",
            )
        ]

        self.assertEqual(
            _suggest_breakdown_mapping(headers),
            {
                "date": "gen_date",
                "wtg_no": "loc_no",
                "site_name": "site",
                "state_name": "state",
                "breakdown_remarks": "breakdown_remarks",
            },
        )

    def test_solar_category_headers_are_suggested_individually(self):
        self.assertEqual(
            _suggest_breakdown_mapping(
                ["fm_hours", "gf", "u_hrs", "scheduled"],
                energy_type_name="solar",
            ),
            {
                "fm_hours": "event_category_fm",
                "gf": "event_category_gf",
                "u_hrs": "event_category_u",
                "scheduled": "event_category_s",
            },
        )

    def test_solar_mapping_targets_include_optional_weather_field(self):
        self.assertEqual(
            [field["name"] for field in SOLAR_BREAKDOWN_MAPPING_FIELDS],
            [
                "gen_date",
                "weather",
                "event_category_gf",
                "event_category_fm",
                "event_category_u",
                "event_category_s",
                "breakdown_remarks",
            ],
        )

    def test_solar_weather_header_is_suggested_and_canonicalized(self):
        suggestions = _suggest_breakdown_mapping(
            ["date", "remarks", "gf", "weather_condition"],
            energy_type_name="solar",
        )
        self.assertEqual(suggestions["weather_condition"], "weather")
        self.assertNotIn(
            "weather_condition",
            _suggest_breakdown_mapping(
                ["date", "remarks", "weather_condition"],
                energy_type_name="wind",
            ),
        )

        dataframe = pd.DataFrame([{
            "date": "2026-11-27",
            "remarks": "Inverter fault",
            "gf": 1,
            "weather_condition": "Clear",
        }])
        mappings = [
            MappingRecord(source, canonical)
            for source, canonical in suggestions.items()
        ]
        rows, _ = canonicalize_breakdown_dataframe(dataframe, mappings)

        self.assertEqual(rows["weather"].tolist(), ["Clear"])

    def test_state_value_is_canonicalized_for_recurrence_grouping(self):
        dataframe = pd.DataFrame({
            "event_date": ["2026-01-01"],
            "wtg": ["WTG-1"],
            "remarks": ["Gearbox issue"],
            "state_name": ["State A"],
        })
        mappings = [
            MappingRecord("event_date", "gen_date"),
            MappingRecord("wtg", "loc_no"),
            MappingRecord("remarks", "breakdown_remarks"),
            MappingRecord("state_name", "state"),
        ]

        result, _ = canonicalize_breakdown_dataframe(dataframe, mappings)

        self.assertEqual(result.loc[0, "state"], "State A")

    def test_only_one_source_header_is_auto_mapped_to_each_field(self):
        self.assertEqual(
            _suggest_breakdown_mapping(["date", "gen_date", "loc_no", "remarks"]),
            {
                "date": "gen_date",
                "loc_no": "loc_no",
                "remarks": "breakdown_remarks",
            },
        )

    def test_internal_taxonomy_fields_are_not_auto_mapped(self):
        self.assertNotIn(
            "rds_code",
            _suggest_breakdown_mapping(["rds_code"]).values(),
        )

    def test_multiple_remarks_and_asset_columns_are_concatenated(self):
        dataframe = pd.DataFrame({
            "event_date": ["2026-01-01"],
            "wtg": ["WTG-3"],
            "loc": ["SITE-1"],
            "description": ["Gearbox"],
            "remarks": ["Oil temperature high"],
        })
        mappings = [
            MappingRecord("event_date", "gen_date"),
            MappingRecord("wtg", "loc_no"),
            MappingRecord("loc", "loc_no"),
            MappingRecord("description", "breakdown_remarks"),
            MappingRecord("remarks", "breakdown_remarks"),
        ]

        result, _ = canonicalize_breakdown_dataframe(dataframe, mappings)

        self.assertEqual(result.loc[0, "loc_no"], "WTG-3_SITE-1")
        self.assertEqual(
            result.loc[0, "breakdown_remarks"],
            "Gearbox_Oil temperature high",
        )

    def test_exact_duplicate_breakdown_rows_are_removed_case_insensitively(self):
        dataframe = pd.DataFrame([
            {
                "provider_id": 1,
                "site": "Wind Farm A",
                "gen_date": pd.Timestamp("2026-10-01"),
                "loc_no": "WTG-1",
                "breakdown_remarks": " Gearbox  oil leak ",
            },
            {
                "provider_id": 1,
                "site": "wind farm a",
                "gen_date": pd.Timestamp("2026-10-01"),
                "loc_no": "wtg-1",
                "breakdown_remarks": "gearbox oil leak",
            },
        ])

        unique_rows, duplicate_count = deduplicate_breakdown_dataframe(dataframe)
        self.assertEqual(len(unique_rows), 1)
        self.assertEqual(duplicate_count, 1)

    def test_solar_deduplication_uses_site_date_asset_and_fault_category(self):
        dataframe = pd.DataFrame([
            {
                "parent_site": "Z 17",
                "site": "Z-17",
                "gen_date": "2026-10-01",
                "sub_asset_id": "Z-17_INV-01",
                "loc_no": "Z-17_INV-01",
                "event_category_source": "GF",
                "breakdown_remarks": "inverter trip",
                "duration_hrs": 1,
            },
            {
                "parent_site": "Z-17",
                "site": "Z-17",
                "gen_date": pd.Timestamp("2026-10-01 00:00:00"),
                "sub_asset_id": "Z-17_INV-01",
                "loc_no": "Z-17_INV-01",
                "event_category_source": "GF",
                "breakdown_remarks": "reworded inverter trip",
                "duration_hrs": 2,
            },
            {
                "parent_site": "Z-17",
                "site": "Z-17",
                "gen_date": "2026-10-01",
                "sub_asset_id": "Z-17_INV-01",
                "loc_no": "Z-17_INV-01",
                "event_category_source": "FM",
                "breakdown_remarks": "same asset, different fault category",
                "duration_hrs": 1,
            },
        ])

        unique_rows, duplicate_count = deduplicate_solar_breakdown_dataframe(
            dataframe
        )

        self.assertEqual(len(unique_rows), 2)
        self.assertEqual(duplicate_count, 1)
        self.assertEqual(
            solar_breakdown_record_key(dataframe.iloc[0].to_dict()),
            ("z-17", "2026-10-01", "z-17_inv-01", "gf"),
        )

    def test_missing_category_source_keeps_legacy_fingerprint(self):
        record = {
            "provider_id": 1,
            "site": "Wind Farm A",
            "gen_date": pd.Timestamp("2026-10-01"),
            "loc_no": "WTG-1",
            "breakdown_remarks": "Gearbox oil leak",
            "duration_hrs": 1,
            "event_category": "SCHEDULED",
        }

        self.assertEqual(
            breakdown_record_fingerprint(record),
            breakdown_record_fingerprint({
                **record,
                "event_category_source": None,
            }),
        )

    def test_classifier_selects_matching_rds_catalog_entry(self):
        catalog = [
            SimpleNamespace(
                system_name="Drive Train",
                standard_component="Gearbox oil filter pump",
                description="Lubrication pump and inline oil filter",
                rds_code="MDK30",
            ),
            SimpleNamespace(
                system_name="Electrical System",
                standard_component="Power converter",
                description="IGBT stack and grid choke",
                rds_code="MSA10",
            ),
        ]
        match = build_catalog_matcher(catalog)

        entry, confidence = match("Gearbox lubrication oil filter pump failure")

        self.assertEqual(entry.rds_code, "MDK30")
        self.assertGreater(confidence, 0.25)

    def test_solar_classifier_uses_energy_scoped_rules(self):
        catalog = [
            SimpleNamespace(
                rds_code="MSA10",
                system_code="MSA",
                system_name="Inverter System (MSA)",
                subsystem_name="Inverter System",
                standard_component="Central Inverter Unit",
                description="Power swing and inverter trip",
                canonical_keywords="power swing, inverter tripped",
            ),
            SimpleNamespace(
                rds_code="MSA11",
                system_code="MSA",
                system_name="Inverter System (MSA)",
                subsystem_name="Inverter System",
                standard_component="IGBT Stack & Gate Driver Board",
                description="IGBT, gate drive, driver board, SMPS card",
                canonical_keywords="igbt, gate drive, driver board, smps card",
            ),
            SimpleNamespace(
                rds_code="MXA10",
                system_code="MXA",
                system_name="Grid & Evacuation (MXA)",
                subsystem_name="Grid & Evacuation",
                standard_component="33kV/132kV Feeder & Grid Line",
                description="Feeder, grid fluctuation, earth fault",
                canonical_keywords="feeder, grid fluctuation, earth fault",
            ),
        ]
        match = build_catalog_matcher(catalog, energy_type="solar")

        self.assertEqual(match("Inverter-04 IGBT stack failure")[0].rds_code, "MSA11")
        self.assertEqual(match("Inverter tripped due to power swing")[0].rds_code, "MSA10")
        self.assertEqual(match("Feeder-04 earth fault")[0].rds_code, "MXA10")

    def test_classifier_uses_catalog_keywords_as_high_precision_rules(self):
        catalog = [
            SimpleNamespace(
                system_name="Grid & Environmental",
                system_code="MXA",
                subsystem_name="",
                standard_component="External Grid Line Outage",
                description="Utility substation failure and load shedding",
                canonical_keywords="external grid failure, utility substation",
                rds_code="MXA10",
            ),
            SimpleNamespace(
                system_name="Drive Train",
                system_code="MDK",
                subsystem_name="",
                standard_component="Gearbox",
                description="Gearbox lubrication system",
                canonical_keywords="gearbox oil filter",
                rds_code="MDK20",
            ),
        ]
        match = build_catalog_matcher(catalog)

        entry, confidence = match("external grid failure reported")

        self.assertEqual(entry.rds_code, "MXA10")
        self.assertGreaterEqual(confidence, 0.89)

    def test_specific_catalog_keyword_outranks_a_broader_keyword(self):
        catalog = [
            SimpleNamespace(
                system_name="Drive Train",
                system_code="MDK",
                subsystem_name="",
                standard_component="Gearbox",
                description="High speed shaft and planetary stage",
                canonical_keywords="gearbox, high speed shaft",
                rds_code="MDK20",
            ),
            SimpleNamespace(
                system_name="Drive Train",
                system_code="MDK",
                subsystem_name="",
                standard_component="Gearbox Oil Filter and Pump",
                description="Inline oil filter and lubrication pump",
                canonical_keywords="oil filter, lubrication pump, oil inlet temperature",
                rds_code="MDK30",
            ),
        ]
        match = build_catalog_matcher(catalog)

        entry, _ = match("GBX oil filter lubrication pump")

        self.assertEqual(entry.rds_code, "MDK30")

    def test_classifier_expands_abbreviations_in_remark(self):
        catalog = [
            SimpleNamespace(
                system_name="Grid & Environmental",
                system_code="MXA",
                subsystem_name="",
                standard_component="External Grid Line Outage",
                description="Utility substation failure and load shedding",
                canonical_keywords="external grid fault",
                rds_code="MXA10",
            ),
            SimpleNamespace(
                system_name="Drive Train",
                system_code="MDK",
                subsystem_name="",
                standard_component="Gearbox",
                description="Gearbox lubrication system",
                canonical_keywords="gearbox oil filter",
                rds_code="MDK20",
            ),
        ]
        match = build_catalog_matcher(catalog)

        entry, confidence = match("GF utility stopped")

        self.assertEqual(entry.rds_code, "MXA10")
        self.assertGreater(confidence, 0)

    def test_low_score_still_returns_the_best_catalog_candidate(self):
        catalog = [
            SimpleNamespace(
                system_name="Drive Train",
                system_code="MDK",
                subsystem_name="",
                standard_component="Gearbox",
                description="Gearbox oil filter",
                canonical_keywords="gearbox oil filter",
                rds_code="MDK20",
            ),
            SimpleNamespace(
                system_name="Electrical System",
                system_code="MSA",
                subsystem_name="",
                standard_component="Power converter",
                description="IGBT stack and grid choke",
                canonical_keywords="power converter",
                rds_code="MSA10",
            ),
        ]
        match = build_catalog_matcher(catalog)

        entry, confidence = match("unrelated log text")

        self.assertIsNotNone(entry)
        self.assertIn(entry.rds_code, {"MDK20", "MSA10"})
        self.assertLess(confidence, 0.25)

    def test_domain_rules_disambiguate_catalog_components(self):
        catalog_data = {
            "MDA10": ("Rotor System", "Rotor Blade and Blade Bearing", "rotor blade, blade bearing"),
            "MDA20": ("Rotor System", "Pitch Motor and Drive", "pitch motor, pitch system"),
            "MDK10": ("Drive Train", "Main Shaft and Main Bearing", "main shaft, main bearing"),
            "MDK20": ("Drive Train", "Gearbox and Mechanical Brake", "gearbox, mechanical brake"),
            "MDK30": ("Drive Train", "Gearbox Oil Filter and Pump", "oil filter, lubrication pump"),
            "MDE10": ("Generator System", "Generator Stator and Winding", "stator winding, slip ring"),
            "MDE20": ("Generator System", "Generator DE and NDE Bearing", "generator bearing, NDE bearing"),
            "MDE30": ("Generator System", "Generator Cooling Fan", "generator cooling fan"),
            "MDY10": ("Yaw System", "Yaw Motor and Drive", "yaw motor, yaw drive"),
            "MDY20": ("Yaw System", "Yaw Bearing and Brake", "yaw bearing, yaw brake"),
            "MHD10": ("Hydraulic System", "Hydraulic Power Unit", "hydraulic pressure, HPU"),
            "MSA10": ("Electrical System", "Power Converter and IGBT", "power converter, IGBT"),
            "MSA20": ("Electrical System", "Internal Feeder and Protection Relay", "circuit breaker, protection relay"),
            "MSA30": ("Electrical System", "Main Transformer and Busbar", "main transformer, busbar"),
            "MKC10": ("Control and Safety", "Main PLC and Wind Sensors", "main PLC, anemometer"),
            "MXA10": ("Grid and Environmental", "External Grid Outage", "external grid failure, grid outage"),
            "UMD10": ("Tower and Structure", "Tower and Foundation", "tower shell, foundation"),
        }
        catalog = [
            SimpleNamespace(
                rds_code=code,
                system_code=code[:3],
                system_name=system,
                subsystem_name="",
                standard_component=component,
                description=keywords,
                canonical_keywords=keywords,
            )
            for code, (system, component, keywords) in catalog_data.items()
        ]
        match = build_catalog_matcher(catalog)
        expected_matches = {
            "generator DE bearing replacement": "MDE20",
            "generator stator winding fault": "MDE10",
            "pitch motor alarm": "MDA20",
            "GBX oil filter blocked": "MDK30",
            "mechanical brake issue": "MDK20",
            "external grid outage": "MXA10",
            "circuit breaker trip": "MSA20",
            "main transformer fault": "MSA30",
        }

        for remark, expected_code in expected_matches.items():
            with self.subTest(remark=remark):
                entry, confidence = match(remark)

                self.assertEqual(entry.rds_code, expected_code)
                self.assertEqual(confidence, 0.95)
