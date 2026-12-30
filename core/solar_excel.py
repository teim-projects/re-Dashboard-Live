"""
Shared Excel / CSV parsing utilities for Solar (and Wind) uploads.

Handles multi-row merged headers commonly found in Solar DGR sheets
(e.g. group headers like Generation KWH / PLF / Breakdown Hours above
sub-headers like Date / Total Generation / Monthly / Yearly / FM / S / U)
and drops blank separator columns, repeated header rows, and subtotal rows.
"""

import os
import re
import pandas as pd


_SOLAR_DATE_HEADERS = {
    "date",
    "reading_date",
    "generation_date",
    "gen_date",
    "day_date",
    "dt",
    "timestamp",
}

_SOLAR_METRIC_TOKENS = {
    "total generation",
    "daily generation",
    "monthly generation",
    "yearly generation",
    "generation",
    "generation kwh",
    "plf",
    "daily plf",
    "monthly",
    "yearly",
    "plant availability",
    "generation hours",
    "operating hours",
    "grid ok",
    "weather condition",
    "breakdown details",
    "horizontal radiation",
    "tilted radiation",
    "site",
    "location",
    "fm",
}

_AMBIGUOUS_SUBHEADERS = {"daily", "monthly", "yearly", "total"}


def clean_col_name(col) -> str:
    """Normalize a column header to lowercase snake_case SQL identifier."""
    if col is None:
        return ""
    text = str(col).strip()
    if not text or text.lower().startswith("unnamed:"):
        return ""
    return re.sub(r"\W+", "_", text).lower().strip("_")


def _cell_text(val) -> str:
    if val is None or pd.isna(val):
        return ""
    text = str(val).strip()
    if text.lower() in {"nan", "nat", "none"}:
        return ""
    return text


def find_data_start(df: pd.DataFrame, is_solar: bool = False) -> int:
    """Return the row index where the table header starts."""
    if df is None or df.empty:
        return 0

    scan_limit = min(len(df), 30)
    for i in range(scan_limit):
        row = df.iloc[i]
        cells = [_cell_text(x).lower() for x in row.values]
        non_empty = [c for c in cells if c]
        if not non_empty:
            continue

        joined = " ".join(non_empty)
        if not is_solar:
            if "date" in joined and "wec" in joined:
                return i
            continue

        has_date_col = any(
            clean_col_name(c) in _SOLAR_DATE_HEADERS or c == "date"
            for c in non_empty
        )
        has_metric = any(
            token in joined for token in _SOLAR_METRIC_TOKENS
        )
        if has_date_col and has_metric and len(non_empty) >= 2:
            return i

    return 0


def _resolve_solar_columns(raw_df: pd.DataFrame, start_row: int, preserve_display_headers: bool = False):
    """
    Build clean column names for a Solar sheet, combining sub-headers at
    `start_row` with merged group headers in rows `0 .. start_row - 1`.
    Returns (keep_indices, col_names).
    """
    num_cols = raw_df.shape[1]
    sub_row = [_cell_text(v) for v in raw_df.iloc[start_row].tolist()]

    # Collect nearest non-empty cell directly above each column, and
    # forward-fill the band header row for disambiguating "Monthly"/"Yearly".
    direct_above = [""] * num_cols
    carried_above = [""] * num_cols

    if start_row > 0:
        for c in range(num_cols):
            for r in range(start_row - 1, -1, -1):
                txt = _cell_text(raw_df.iloc[r, c])
                if txt:
                    direct_above[c] = txt
                    break

        # Find the group header row (closest row above start_row with >= 2 labels)
        group_row_idx = None
        for r in range(start_row - 1, -1, -1):
            non_empty_cnt = sum(1 for c in range(num_cols) if _cell_text(raw_df.iloc[r, c]))
            if non_empty_cnt >= 2:
                group_row_idx = r
                break

        if group_row_idx is not None:
            last_group = ""
            for c in range(num_cols):
                txt = _cell_text(raw_df.iloc[group_row_idx, c])
                if txt:
                    last_group = txt
                elif not direct_above[c] and not sub_row[c]:
                    # Empty separator column breaks horizontal group carry-over
                    last_group = ""
                carried_above[c] = last_group

    keep_indices = []
    col_names = []
    seen = set()

    for c in range(num_cols):
        sub_txt = sub_row[c]
        sub_clean = clean_col_name(sub_txt)
        above_direct_clean = clean_col_name(direct_above[c])
        above_carried_clean = clean_col_name(carried_above[c])

        if sub_clean:
            if sub_clean in _AMBIGUOUS_SUBHEADERS and above_carried_clean:
                if "plf" in above_carried_clean:
                    resolved = f"{sub_clean}_plf"
                elif "generation" in above_carried_clean:
                    resolved = f"{sub_clean}_generation"
                elif "breakdown" in above_carried_clean:
                    resolved = f"{sub_clean}_breakdown"
                else:
                    resolved = f"{sub_clean}_{above_carried_clean}"
            else:
                resolved = sub_txt if preserve_display_headers else sub_clean
        elif above_direct_clean:
            resolved = direct_above[c] if preserve_display_headers else above_direct_clean
        else:
            # Blank separator / trailing unnamed column
            continue

        # Ensure uniqueness without colliding
        candidate = resolved[:255]
        suffix = 2
        while candidate in seen:
            candidate = f"{resolved[:245]}_{suffix}"
            suffix += 1

        seen.add(candidate)
        keep_indices.append(c)
        col_names.append(candidate)

    return keep_indices, col_names


def _attach_solar_banner_location(data_df: pd.DataFrame, raw_df: pd.DataFrame, start_row: int):
    try:
        from accounts.breakdown_mapping import extract_solar_banner_location
        data_df.attrs["solar_banner_location"] = extract_solar_banner_location(
            raw_df.iloc[:start_row].itertuples(index=False, name=None)
        )
    except Exception:
        pass


def extract_solar_dataframe(raw_df: pd.DataFrame, preserve_display_headers: bool = False) -> pd.DataFrame:
    """
    Convert a headerless raw DataFrame (header=None) from a Solar Excel/CSV
    sheet into a cleanly column-named DataFrame ready for DB schema or insert.
    """
    if raw_df is None or raw_df.empty:
        return pd.DataFrame()

    start_row = find_data_start(raw_df, is_solar=True)
    keep_indices, col_names = _resolve_solar_columns(
        raw_df, start_row, preserve_display_headers=preserve_display_headers
    )

    if not keep_indices:
        return pd.DataFrame()

    data_df = raw_df.iloc[start_row + 1:, keep_indices].copy()
    data_df.columns = col_names
    data_df = data_df.dropna(how="all").reset_index(drop=True)
    _attach_solar_banner_location(data_df, raw_df, start_row)
    return data_df


def _slice_from_header_row(raw_df: pd.DataFrame, start_row: int) -> pd.DataFrame:
    """Slice `raw_df` using `start_row` as the header row without re-reading the file."""
    if raw_df is None or raw_df.empty:
        return pd.DataFrame()
    header_vals = raw_df.iloc[start_row].tolist()
    seen = {}
    columns = []
    for idx, val in enumerate(header_vals):
        text = _cell_text(val)
        base = text if text else f"Unnamed: {idx}"
        count = seen.get(base, 0)
        seen[base] = count + 1
        columns.append(base if count == 0 else f"{base}.{count}")
    df = raw_df.iloc[start_row + 1:].copy()
    df.columns = columns
    return df.reset_index(drop=True)


def read_excel_sheets(file_path: str, ext: str, is_solar: bool = False, preserve_display_headers: bool = False) -> dict:
    """
    Read multi-sheet Excel, CSV, or HTML-disguised XLS files cleanly.
    When `is_solar=True`, handles multi-row merged headers and drops blank
    separator columns.
    """
    ext = ext.lower()

    if ext == ".csv":
        raw_df = pd.read_csv(file_path, header=None)
        if is_solar:
            return {"main": extract_solar_dataframe(raw_df, preserve_display_headers=preserve_display_headers)}
        start_row = find_data_start(raw_df, is_solar=False)
        return {"main": _slice_from_header_row(raw_df, start_row)}

    # Detect HTML disguised as .xls
    with open(file_path, "rb") as f:
        start_bytes = f.read(200).lower()
    if b"<html" in start_bytes or b"<table" in start_bytes:
        raw_df = pd.read_html(file_path, header=None)[0]
        if is_solar:
            return {"main": extract_solar_dataframe(raw_df, preserve_display_headers=preserve_display_headers)}
        start_row = find_data_start(raw_df, is_solar=False)
        df = raw_df.iloc[start_row:].reset_index(drop=True)
        df.columns = [clean_col_name(c) or f"col_{idx}" for idx, c in enumerate(df.iloc[0])]
        return {"main": df.iloc[1:].reset_index(drop=True)}

    engine_map = {
        ".xlsx": "openpyxl",
        ".xlsm": "openpyxl",
        ".xls": "xlrd",
        ".xlsb": "pyxlsb",
        ".ods": "odf",
    }
    engine = engine_map.get(ext)
    if not engine:
        raise ValueError(f"Unsupported format: {ext}")

    sheets = pd.read_excel(file_path, sheet_name=None, engine=engine, header=None)
    cleaned_sheets = {}

    for sheet_name, raw_df in sheets.items():
        if raw_df is None or raw_df.empty:
            continue
        if is_solar and "breakdown" not in str(sheet_name).lower():
            cleaned = extract_solar_dataframe(raw_df, preserve_display_headers=preserve_display_headers)
            if not cleaned.empty or len(cleaned.columns) > 0:
                cleaned_sheets[sheet_name] = cleaned
        else:
            start_row = find_data_start(raw_df, is_solar=is_solar)
            df = _slice_from_header_row(raw_df, start_row)
            if is_solar:
                _attach_solar_banner_location(df, raw_df, start_row)
            cleaned_sheets[sheet_name] = df

    return cleaned_sheets
