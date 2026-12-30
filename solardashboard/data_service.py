"""
Data service module for querying Solar fleet metrics from MySQL.
Mirrors the Wind data_service architecture:
- Consistent user-table isolation with admin/superuser/staff fallback
- Normalized column resolution across OEM / uploaded schemas
- Safe SQL generation (never emits `None` column names)
- Unified date, number, percentage, and duration parsing
"""

import calendar
import json
import math
import re
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal

from django.conf import settings
from django.db import connection
from django.db.utils import ProgrammingError

from core.cache_utils import (
    get_solar_meta_version,
    safe_cache_get,
    safe_cache_set,
)


def _solar_meta_ttl() -> int:
    return int(getattr(settings, "SOLAR_METADATA_CACHE_TTL", 0) or 0)


QUARTER_MONTHS = {
    "Q1": [1, 2, 3],
    "Q2": [4, 5, 6],
    "Q3": [7, 8, 9],
    "Q4": [10, 11, 12],
}

MONTH_NAMES = [calendar.month_name[m] for m in range(1, 13)]
MONTH_ABBR = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def normalize_col(col) -> str:
    if not col:
        return ""
    return re.sub(r"[^a-z0-9]+", "_", str(col).lower()).strip("_")


def pick_column(col_map: dict, *candidates):
    """Match candidate column names against a normalized `{norm: actual}` map."""
    for cand in candidates:
        if not cand:
            continue
        cand_norm = normalize_col(cand)
        if cand_norm in col_map:
            return col_map[cand_norm]
    return None


def parse_date_like(value):
    """Parse DB date/datetime or common date strings into `datetime.date`."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    s = str(value).strip()
    if not s or s.lower() in {"none", "null", "-", "na", "nan", "nat"}:
        return None
    for fmt in (
        "%Y-%m-%d",
        "%Y-%m-%d %H:%M:%S",
        "%Y/%m/%d",
        "%d-%m-%Y",
        "%d/%m/%Y",
        "%d.%m.%Y",
        "%d-%b-%y",
        "%d-%b-%Y",
        "%d-%B-%Y",
        "%m/%d/%Y",
    ):
        try:
            return datetime.strptime(s, fmt).date()
        except Exception:
            continue
    try:
        return datetime.fromisoformat(s).date()
    except Exception:
        return None


def clean_num(value, default=0.0):
    """Parse numeric strings/Decimals/floats cleanly, returning `default` on failure."""
    if value is None:
        return default
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        if math.isnan(value) or math.isinf(value):
            return default
        return float(value)
    s = str(value).strip().replace(",", "").replace("%", "")
    if not s or s.lower() in {"none", "null", "-", "na", "nan"}:
        return default
    try:
        return float(Decimal(s))
    except Exception:
        try:
            return float(s)
        except Exception:
            return default


def to_hours(value) -> float:
    """Convert numeric, HH:MM, HH:MM:SS, or timedelta values to decimal hours."""
    if value is None:
        return 0.0
    if isinstance(value, timedelta):
        return value.total_seconds() / 3600.0
    if isinstance(value, (int, float)):
        return 0.0 if (math.isnan(value) or math.isinf(value)) else float(value)
    s = str(value).strip()
    if not s or s.lower() in {"none", "null", "-", "na", "nan"}:
        return 0.0
    if ":" in s:
        try:
            parts = s.split(":")
            h = float(parts[0])
            m = float(parts[1]) if len(parts) > 1 else 0.0
            sec = float(parts[2]) if len(parts) > 2 else 0.0
            return h + (m / 60.0) + (sec / 3600.0)
        except Exception:
            return 0.0
    return clean_num(s, default=0.0) or 0.0


def to_minutes(value) -> float:
    """Convert numeric, HH:MM, HH:MM:SS, or timedelta values to minutes."""
    return to_hours(value) * 60.0 if (isinstance(value, timedelta) or ":" in str(value or "")) else (clean_num(value, default=0.0) or 0.0)


def normalize_text(value):
    if not value:
        return None
    s = str(value).strip().lower()
    s = re.sub(r"\s+", " ", s)
    s = re.sub(r"[^\w\s/&-]", "", s)
    return s.title() if s else None


def _is_solar_generation_table(table_name: str) -> bool:
    tl = table_name.lower()
    if tl.startswith("installation_summary_"):
        return False
    if tl.endswith("_breakdowndata") or tl.endswith("_monthly"):
        return False
    return tl.endswith("_solar") or "_solar_" in tl


def get_user_solar_tables(user) -> list:
    """
    Return Solar generation tables for the user.
    Matches Wind isolation rules:
    - Regular users only see `<username>_*_solar` tables.
    - Admin / superuser / staff fall back to all Solar tables if none are prefixed.
    """
    username = user.username.lower().strip() if user and user.is_authenticated else ""
    is_priv = bool(
        not user
        or not user.is_authenticated
        or user.is_superuser
        or user.is_staff
        or username == "admin"
    )
    ttl = _solar_meta_ttl()
    cache_key = None
    if ttl > 0:
        ver = get_solar_meta_version()
        cache_key = f"solar:tables:v{ver}:{username}:{int(is_priv)}"
        cached = safe_cache_get(cache_key)
        if cached is not None:
            return cached

    with connection.cursor() as cursor:
        cursor.execute("SHOW TABLES;")
        all_tables = [r[0] for r in cursor.fetchall()]

    solar_tables = [
        t for t in all_tables
        if t.lower().startswith(f"{username}_") and _is_solar_generation_table(t)
    ]

    if is_priv:
        if not solar_tables:
            solar_tables = [t for t in all_tables if _is_solar_generation_table(t)]

    if cache_key:
        safe_cache_set(cache_key, solar_tables, timeout=ttl)

    return solar_tables


def infer_oem_from_table(table_name: str) -> str:
    parts = table_name.split("_")
    if len(parts) >= 3:
        return parts[1].replace("-", " ").title()
    return "Solar OEM"


def infer_customer_from_table(table_name: str) -> str:
    parts = table_name.split("_")
    if len(parts) >= 2 and parts[0]:
        val = parts[0].strip()
        return val.title() if val.islower() else val
    return ""


def _clean_label(val) -> str:
    if val is None:
        return ""
    s = str(val).strip()
    if not s or s.lower() in {"none", "null", "nan", "nat", "-"}:
        return ""
    return s


def _load_solar_state_lookup(user) -> tuple:
    """
    Read state mappings from `installation_summary_solar` when available,
    returning `(by_loc, by_customer, all_states)`.
    """
    ttl = _solar_meta_ttl()
    is_restricted = bool(user and user.is_authenticated and not (user.is_superuser or user.is_staff))
    uname = user.username.lower().strip() if (user and user.is_authenticated) else ""
    cache_key = None
    if ttl > 0:
        ver = get_solar_meta_version()
        cache_key = f"solar:state_lookup:v{ver}:{uname if is_restricted else '_all_'}"
        cached = safe_cache_get(cache_key)
        if cached is not None:
            return cached

    by_loc = {}
    by_customer = {}
    all_states = set()
    try:
        with connection.cursor() as cursor:
            cursor.execute("SHOW COLUMNS FROM `installation_summary_solar`;")
            cols = {r[0].lower() for r in cursor.fetchall()}
            if "state" not in cols:
                return by_loc, by_customer, all_states
            loc_col = "solar_location_no" if "solar_location_no" in cols else None
            cust_col = "customer" if "customer" in cols else None
            where_sql = ""
            params = []
            if cust_col and is_restricted:
                where_sql = f"WHERE LOWER(`{cust_col}`) = %s"
                params.append(uname)
            sel_loc = f"`{loc_col}`" if loc_col else "NULL"
            sel_cust = f"`{cust_col}`" if cust_col else "NULL"
            cursor.execute(
                f"SELECT `state`, {sel_loc}, {sel_cust} FROM `installation_summary_solar` {where_sql}",
                params,
            )
            for st_raw, loc_raw, cust_raw in cursor.fetchall():
                st = _clean_label(st_raw)
                if not st:
                    continue
                all_states.add(st)
                loc = _clean_label(loc_raw)
                if loc:
                    by_loc[loc.lower()] = st
                cust = _clean_label(cust_raw)
                if cust:
                    by_customer[cust.lower()] = st
    except Exception:
        pass

    result = (by_loc, by_customer, all_states)
    if cache_key:
        safe_cache_set(cache_key, result, timeout=ttl)
    return result


def inspect_solar_table_cols(table_name: str) -> dict:
    """Inspect a Solar table and resolve canonical column names."""
    ttl = _solar_meta_ttl()
    cache_key = None
    if ttl > 0:
        ver = get_solar_meta_version()
        cache_key = f"solar:cols:v{ver}:{table_name.lower()}"
        cached = safe_cache_get(cache_key)
        if cached is not None:
            return cached

    with connection.cursor() as cursor:
        cursor.execute(f"SHOW COLUMNS FROM `{table_name}`;")
        cols = [r[0] for r in cursor.fetchall()]

    col_map = {normalize_col(c): c for c in cols}

    resolved = {
        "date": pick_column(
            col_map,
            "date", "reading_date", "generation_date", "day_date", "gen_date", "dt", "day", "timestamp",
        ),
        "site": pick_column(
            col_map,
            "site", "sitename", "site_name", "plant", "plant_name", "sitecode", "location", "location_name",
        ),
        "location": pick_column(
            col_map,
            "location", "solar_location_no", "location_no", "loc_no", "inverter", "inverter_id", "unit", "site",
        ),
        "state": pick_column(col_map, "state", "statename", "state_name", "region"),
        "customer": pick_column(col_map, "customer_name", "customer", "client", "customername"),
        "daily_gen": pick_column(
            col_map,
            "daily_generation", "daily_gen", "dailygeneration", "daily_generation_kwh",
            "daily_kwh", "total_generation", "generation_kwh", "generation", "total_day_generation", "daily",
        ),
        "monthly_gen": pick_column(
            col_map,
            "monthly_generation", "monthly_gen", "monthlygeneration",
        ),
        "yearly_gen": pick_column(
            col_map,
            "yearly_generation", "yearly_gen", "yearlygeneration", "year_gen",
        ),
        "daily_plf": pick_column(
            col_map,
            "daily_plf", "plf_daily", "plf",
        ),
        "monthly_plf": pick_column(
            col_map,
            "monthly_plf", "plf_monthly",
        ),
        "yearly_plf": pick_column(
            col_map,
            "yearly_plf", "plf_yearly",
        ),
        "gen_hours": pick_column(
            col_map,
            "generation_hours", "gen_hours", "gen_hour", "generation_hours_decimal", "gen",
        ),
        "op_hours": pick_column(
            col_map,
            "operating_hours", "op_hours", "op_hour", "operation_hours", "operating_hours_decimal", "operating_hour", "operating", "op",
        ),
        "avail": pick_column(
            col_map,
            "plant_availability", "plant_avail", "availability",
        ),
        "grid_ok": pick_column(
            col_map,
            "grid_ok", "grid_status", "grid_ok_percentage",
        ),
        "gf": pick_column(col_map, "gf", "grid_failure", "grid_fault", "breakdown_hours"),
        "fm": pick_column(col_map, "fm", "forced_maintenance", "force_majeure"),
        "s": pick_column(col_map, "s", "shutdown", "stoppage"),
        "u": pick_column(col_map, "u", "unplanned", "unknown"),
        "weather": pick_column(col_map, "weather_condition", "weather"),
        "breakdown": pick_column(col_map, "breakdown_details", "breakdown", "breakdown_remarks"),
        "radiation": pick_column(
            col_map,
            "horizontal_radiation_in_kwh_m2", "tilted_radiation_in_kwh_m2", "radiation", "ghi", "poa",
        ),
        "tilted_radiation": pick_column(
            col_map,
            "tilted_radiation_in_kwh_m2", "tilted_radiation", "poa", "poa_radiation", "plane_of_array_radiation", "irradiation_poa",
        ),
        "horizontal_radiation": pick_column(
            col_map,
            "horizontal_radiation_in_kwh_m2", "horizontal_radiation", "ghi", "ghi_radiation", "global_horizontal_radiation",
        ),
        "capacity_kwp": pick_column(
            col_map,
            "capacity_kwp", "installed_capacity_kwp", "plant_capacity_kwp",
            "capacity_kw", "installed_capacity_kw", "dc_capacity_kwp", "dc_capacity",
        ),
        "capacity_mw": pick_column(
            col_map,
            "capacity_mw", "installed_capacity_mw", "plant_capacity_mw",
            "ac_capacity_mw", "ac_capacity",
        ),
        "provider": pick_column(col_map, "provider", "oem", "make", "firm"),
        "uploaded_by": pick_column(col_map, "uploaded_by", "uploader", "uploaded_user"),
    }
    if cache_key:
        safe_cache_set(cache_key, resolved, timeout=ttl)
    return resolved


def _select_expr(col_name, alias: str) -> str:
    return f"`{col_name}` AS `{alias}`" if col_name else f"NULL AS `{alias}`"


def _add_normalized(store: dict, raw_val):
    """Deduplicate filter values case-insensitively with clean display casing."""
    clean = _clean_label(raw_val)
    if not clean:
        return
    key = clean.lower()
    if clean.islower():
        store.setdefault(key, (clean.title(), False))
    else:
        existing = store.get(key)
        if not existing or not existing[1]:
            store[key] = (clean, True)


def get_solar_filter_options(user) -> dict:
    """
    Collect distinct, case-deduplicated filter options from Solar tables
    that actually contain data (skipping empty/unused tables).
    """
    ttl = _solar_meta_ttl()
    username = user.username.lower().strip() if user and user.is_authenticated else ""
    is_priv = bool(
        not user
        or not user.is_authenticated
        or user.is_superuser
        or user.is_staff
        or username == "admin"
    )
    cache_key = None
    if ttl > 0:
        ver = get_solar_meta_version()
        cache_key = f"solar:filter_opts:v{ver}:{username}:{int(is_priv)}"
        cached = safe_cache_get(cache_key)
        if cached is not None:
            return cached

    providers = {}
    customers = {}
    states = {}
    sites = {}
    locations = {}

    try:
        tables = get_user_solar_tables(user)
    except Exception:
        tables = []

    _, _, summary_states = _load_solar_state_lookup(user)
    for st in summary_states:
        _add_normalized(states, st)

    def _distinct(cursor, table, col):
        cursor.execute(
            f"SELECT DISTINCT `{col}` FROM `{table}` "
            f"WHERE `{col}` IS NOT NULL AND `{col}` != '' AND `{col}` != 'None'"
        )
        return [_clean_label(r[0]) for r in cursor.fetchall() if _clean_label(r[0])]

    with connection.cursor() as cursor:
        for t in tables:
            try:
                cols = inspect_solar_table_cols(t)
            except Exception:
                continue

            date_col = cols.get("date")
            if not date_col:
                continue
            try:
                cursor.execute(f"SELECT 1 FROM `{t}` WHERE `{date_col}` IS NOT NULL LIMIT 1")
                if not cursor.fetchone():
                    continue
            except Exception:
                continue

            oem_def = infer_oem_from_table(t)

            prov_found = False
            if cols.get("provider"):
                try:
                    for val in _distinct(cursor, t, cols["provider"]):
                        _add_normalized(providers, val)
                        prov_found = True
                except Exception:
                    pass
            if not prov_found and oem_def:
                _add_normalized(providers, oem_def)

            site_found = False
            if cols.get("site"):
                try:
                    for val in _distinct(cursor, t, cols["site"]):
                        _add_normalized(sites, val)
                        site_found = True
                except Exception:
                    pass
            if not site_found and oem_def:
                _add_normalized(sites, oem_def)

            if cols.get("location"):
                try:
                    for val in _distinct(cursor, t, cols["location"]):
                        _add_normalized(locations, val)
                except Exception:
                    pass

            if cols.get("state"):
                try:
                    for val in _distinct(cursor, t, cols["state"]):
                        _add_normalized(states, val)
                except Exception:
                    pass

            cust_found = False
            for c_key in ("customer", "uploaded_by"):
                if cols.get(c_key):
                    try:
                        vals = _distinct(cursor, t, cols[c_key])
                        if vals:
                            for val in vals:
                                _add_normalized(customers, val)
                            cust_found = True
                            break
                    except Exception:
                        pass
            if not cust_found:
                inferred_c = infer_customer_from_table(t)
                if inferred_c:
                    _add_normalized(customers, inferred_c)

    if not locations and sites:
        locations.update(sites)

    result = {
        "providers": sorted((v[0] for v in providers.values()), key=str.lower),
        "customers": sorted((v[0] for v in customers.values()), key=str.lower),
        "states": sorted((v[0] for v in states.values()), key=str.lower),
        "sites": sorted((v[0] for v in sites.values()), key=str.lower),
        "locations": sorted((v[0] for v in locations.values()), key=str.lower),
    }
    if cache_key:
        safe_cache_set(cache_key, result, timeout=ttl)
    return result


def _match_canonical_options(selected: list, valid_options: list) -> list:
    if not valid_options or not selected:
        return selected
    by_lower = {opt.lower(): opt for opt in valid_options}
    matched = []
    seen = set()
    for val in selected:
        canon = by_lower.get(str(val).strip().lower())
        if canon and canon not in seen:
            matched.append(canon)
            seen.add(canon)
    return matched


def get_solar_filter_context(user, request) -> dict:
    """
    Unified Wind-style filter parser and options provider for all Solar pages.
    Persists filters in `request.session['solar_filters']` and supports `?clear_filters=1`.
    """
    has_session = hasattr(request, "session")
    if request.GET.get("clear_filters") and has_session:
        request.session.pop("solar_filters", None)

    saved = request.session.get("solar_filters", {}) if (has_session and not request.GET.get("clear_filters")) else {}

    submitted_field = request.GET.get("_filter_field", "")

    def get_list(key):
        if submitted_field == key or key in request.GET:
            return [v for v in request.GET.getlist(key) if v]
        return list(saved.get(key, []))

    date_from = request.GET.get("date_from", "") if (submitted_field == "date_range" or "date_from" in request.GET) else (saved.get("date_from") or "")
    date_to = request.GET.get("date_to", "") if (submitted_field == "date_range" or "date_to" in request.GET) else (saved.get("date_to") or "")

    providers = get_list("provider")
    customers = get_list("customer")
    states = get_list("state")
    sites = get_list("site")
    locations = get_list("location")

    try:
        filter_opts = get_solar_filter_options(user)
    except Exception:
        filter_opts = {"providers": [], "customers": [], "states": [], "sites": [], "locations": []}

    providers = _match_canonical_options(providers, filter_opts["providers"])
    customers = _match_canonical_options(customers, filter_opts["customers"])
    states = _match_canonical_options(states, filter_opts["states"])
    sites = _match_canonical_options(sites, filter_opts["sites"])
    locations = _match_canonical_options(locations, filter_opts["locations"])

    if has_session:
        request.session["solar_filters"] = {
            "date_from": date_from,
            "date_to": date_to,
            "provider": providers,
            "customer": customers,
            "state": states,
            "site": sites,
            "location": locations,
        }
        if hasattr(request.session, "modified"):
            request.session.modified = True

    return {
        "providers": filter_opts["providers"],
        "customers": filter_opts["customers"],
        "states": filter_opts["states"],
        "sites": filter_opts["sites"],
        "locations": filter_opts["locations"],
        "selected_providers": providers,
        "selected_customers": customers,
        "selected_states": states,
        "selected_sites": sites,
        "selected_locations": locations,
        "date_from": date_from,
        "date_to": date_to,
    }


def solar_filter_kwargs_from_context(f_ctx: dict) -> dict:
    return {
        "date_from": f_ctx.get("date_from") or None,
        "date_to": f_ctx.get("date_to") or None,
        "providers": f_ctx.get("selected_providers") or None,
        "customers": f_ctx.get("selected_customers") or None,
        "states": f_ctx.get("selected_states") or None,
        "sites": f_ctx.get("selected_sites") or None,
        "locations": f_ctx.get("selected_locations") or None,
    }


def _fetch_solar_rows(
    user,
    fields: list,
    site=None,
    year=None,
    quarter=None,
    month=None,
    day=None,
    date_from=None,
    date_to=None,
    providers=None,
    customers=None,
    states=None,
    sites=None,
    locations=None,
    require_cols=None,
    limit=None,
):
    """
    Query all accessible Solar tables safely, returning normalized row dicts
    filtered by date range, year/quarter/month/day, provider, customer, state,
    site, and location in Python so both DATE and TEXT date columns work consistently.
    """
    year_int = int(year) if year else None
    month_int = int(month) if month else None
    day_int = int(day) if day else None
    allowed_months = QUARTER_MONTHS.get(quarter) if quarter else None
    if month_int:
        allowed_months = [month_int]

    dt_from = parse_date_like(date_from)
    dt_to = parse_date_like(date_to)
    site_set = {s.lower() for s in (sites or []) if s}
    if site:
        site_set.add(str(site).strip().lower())
    provider_set = {p.lower() for p in (providers or []) if p}
    customer_set = {c.lower() for c in (customers or []) if c}
    state_set = {st.lower() for st in (states or []) if st}
    location_set = {loc.lower() for loc in (locations or []) if loc}

    state_by_loc, state_by_cust, _ = _load_solar_state_lookup(user) if state_set else ({}, {}, set())
    meta_fields = ["site", "location", "state", "customer", "uploaded_by", "provider"]
    query_fields = list(dict.fromkeys(list(fields) + meta_fields))

    results = []
    for table in get_user_solar_tables(user):
        try:
            cols = inspect_solar_table_cols(table)
        except Exception:
            continue

        date_col = cols.get("date")
        if not date_col:
            continue
        if require_cols and not any(cols.get(rc) for rc in require_cols):
            continue

        where_parts = [f"`{date_col}` IS NOT NULL"]
        params = []
        site_col = cols.get("site")
        if site and not sites and site_col:
            where_parts.append(f"`{site_col}` = %s")
            params.append(site)

        select_parts = [_select_expr(date_col, "dt")]
        for f in query_fields:
            select_parts.append(_select_expr(cols.get(f), f))

        has_py_filters = any([year_int, allowed_months, day_int, dt_from, dt_to, provider_set, customer_set, state_set, site_set, location_set])
        limit_sql = f" LIMIT {int(limit)}" if (limit and not has_py_filters) else ""
        query = (
            f"SELECT {', '.join(select_parts)} FROM `{table}` "
            f"WHERE {' AND '.join(where_parts)} "
            f"ORDER BY `{date_col}` ASC{limit_sql}"
        )

        try:
            with connection.cursor() as cursor:
                cursor.execute(query, params)
                fetched = cursor.fetchall()
                desc = [d[0].lower() for d in cursor.description]
        except Exception:
            continue

        default_oem = infer_oem_from_table(table)
        default_cust = infer_customer_from_table(table)
        for raw in fetched:
            rec = dict(zip(desc, raw))
            dt = parse_date_like(rec.get("dt"))
            if not dt:
                continue
            if dt_from and dt < dt_from:
                continue
            if dt_to and dt > dt_to:
                continue
            if year_int and dt.year != year_int:
                continue
            if allowed_months and dt.month not in allowed_months:
                continue
            if day_int and dt.day != day_int:
                continue

            site_clean = _clean_label(rec.get("site")) or default_oem
            loc_clean = _clean_label(rec.get("location")) or site_clean
            prov_clean = _clean_label(rec.get("provider")) or default_oem
            cust_clean = _clean_label(rec.get("customer")) or _clean_label(rec.get("uploaded_by")) or default_cust
            st_clean = (
                _clean_label(rec.get("state"))
                or state_by_loc.get(loc_clean.lower(), "")
                or state_by_loc.get(site_clean.lower(), "")
                or state_by_cust.get(cust_clean.lower(), "")
            )

            if site_set and site_clean.lower() not in site_set:
                continue
            if location_set and loc_clean.lower() not in location_set:
                continue
            if provider_set and prov_clean.lower() not in provider_set:
                continue
            if customer_set and cust_clean.lower() not in customer_set:
                continue
            if state_set and st_clean and st_clean.lower() not in state_set:
                continue
            if state_set and not st_clean and (cols.get("state") or state_by_loc or state_by_cust):
                continue

            rec["dt"] = dt
            rec["site_clean"] = site_clean
            rec["location_clean"] = loc_clean
            rec["provider_clean"] = prov_clean
            rec["customer_clean"] = cust_clean
            rec["state_clean"] = st_clean
            results.append(rec)

    if limit:
        return results[:int(limit)]
    return results


# ================= EXECUTIVE OVERVIEW =================

def get_solar_executive_dashboard_data(
    user,
    site=None,
    year=None,
    month=None,
    date_from=None,
    date_to=None,
    providers=None,
    customers=None,
    states=None,
    sites=None,
    locations=None,
) -> dict:
    """Executive Solar Fleet Overview data matching Wind's wind_dashboard metrics."""
    rows = _fetch_solar_rows(
        user,
        ["site", "location", "daily_gen", "daily_plf", "monthly_plf", "avail", "grid_ok", "gf", "fm", "s", "u"],
        site=site,
        year=year,
        month=month,
        date_from=date_from,
        date_to=date_to,
        providers=providers,
        customers=customers,
        states=states,
        sites=sites,
        locations=locations,
    )
    active_sites = sorted({r["site_clean"] for r in rows})
    active_locations = sorted({(r.get("location_clean") or r["site_clean"]) for r in rows})
    all_years = sorted({r["dt"].year for r in rows})

    total_gen = 0.0
    daily_vals = []
    plf_vals = []
    avail_vals = []
    site_totals = defaultdict(float)
    location_totals = defaultdict(float)
    monthly_totals = defaultdict(float)
    yearly_totals = defaultdict(float)
    gf_h = fm_h = s_h = u_h = 0.0

    for r in rows:
        dt = r["dt"]
        loc_val = r.get("location_clean") or r["site_clean"]
        g = clean_num(r.get("daily_gen"), default=None)
        if g is not None:
            total_gen += g
            daily_vals.append(g)
            site_totals[r["site_clean"]] += g
            location_totals[f"{loc_val} ({r['site_clean']})" if loc_val != r["site_clean"] else loc_val] += g
            monthly_totals[f"{dt.year}-{dt.month:02d}"] += g
            yearly_totals[str(dt.year)] += g

        plf_v = clean_num(r.get("daily_plf"), default=None)
        if plf_v is None:
            plf_v = clean_num(r.get("monthly_plf"), default=None)
        if plf_v is not None and plf_v > 0:
            plf_vals.append(plf_v)

        av = clean_num(r.get("avail"), default=None)
        if av is None:
            av = clean_num(r.get("grid_ok"), default=None)
        if av is not None and av > 0:
            avail_vals.append(av)

        gf_h += to_hours(r.get("gf"))
        fm_h += to_hours(r.get("fm"))
        s_h += to_hours(r.get("s"))
        u_h += to_hours(r.get("u"))

    sorted_sites = sorted(site_totals.items(), key=lambda x: x[1], reverse=True)
    sorted_locations = sorted(location_totals.items(), key=lambda x: x[1], reverse=True)
    sorted_months = sorted(monthly_totals.items())
    sorted_years = sorted(yearly_totals.items())
    total_downtime = round(gf_h + fm_h + s_h + u_h, 2)

    recent_rows = [
        {
            "date": r["dt"].strftime("%Y-%m-%d"),
            "site": r["site_clean"],
            "location": r.get("location_clean") or r["site_clean"],
            "generation": round(clean_num(r.get("daily_gen"), default=0.0), 2),
            "plf": round(
                clean_num(r.get("daily_plf"), default=None)
                or clean_num(r.get("monthly_plf"), default=0.0),
                2,
            ),
        }
        for r in sorted(rows, key=lambda x: x["dt"], reverse=True)
    ]

    return {
        "total_generation": int(round(total_gen)),
        "avg_daily_generation": round(sum(daily_vals) / len(daily_vals), 1) if daily_vals else 0.0,
        "fleet_plf": round(sum(plf_vals) / len(plf_vals), 2) if plf_vals else 0.0,
        "fleet_avail": round(sum(avail_vals) / len(avail_vals), 2) if avail_vals else 0.0,
        "total_downtime": total_downtime,
        "site_count": len(active_sites),
        "location_count": len(active_locations),
        "sites": active_sites,
        "locations": active_locations,
        "years": all_years,
        "selected_site": site or "",
        "selected_year": str(year or ""),
        "selected_month": str(month or ""),
        "site_labels_json": json.dumps([s[0] for s in sorted_sites]),
        "site_values_json": json.dumps([round(s[1], 2) for s in sorted_sites]),
        "location_labels_json": json.dumps([l[0] for l in sorted_locations]),
        "location_values_json": json.dumps([round(l[1], 2) for l in sorted_locations]),
        "monthly_labels_json": json.dumps([m[0] for m in sorted_months]),
        "monthly_values_json": json.dumps([round(m[1], 2) for m in sorted_months]),
        "yearly_labels_json": json.dumps([y[0] for y in sorted_years]),
        "yearly_values_json": json.dumps([round(y[1], 2) for y in sorted_years]),
        "downtime_values_json": json.dumps([round(gf_h, 2), round(fm_h, 2), round(s_h, 2), round(u_h, 2)]),
        "recent_rows": recent_rows,
        "recent_rows_json": json.dumps(recent_rows),
    }


# ================= INSTALLATION SUMMARY =================

def _summary_where_clause(cols: set, user, providers=None, customers=None, states=None, locations=None):
    where_parts = []
    params = []
    if "customer" in cols:
        if user and user.is_authenticated and not (user.is_superuser or user.is_staff):
            where_parts.append("LOWER(`customer`) = %s")
            params.append(user.username.lower())
        elif customers:
            placeholders = ",".join(["%s"] * len(customers))
            where_parts.append(f"LOWER(`customer`) IN ({placeholders})")
            params.extend([c.lower() for c in customers])
    if states and "state" in cols:
        placeholders = ",".join(["%s"] * len(states))
        where_parts.append(f"LOWER(`state`) IN ({placeholders})")
        params.extend([s.lower() for s in states])
    if locations and "solar_location_no" in cols:
        placeholders = ",".join(["%s"] * len(locations))
        where_parts.append(f"LOWER(`solar_location_no`) IN ({placeholders})")
        params.extend([loc.lower() for loc in locations])
    if providers:
        prov_col = "firm" if "firm" in cols else ("make" if "make" in cols else None)
        if prov_col:
            placeholders = ",".join(["%s"] * len(providers))
            where_parts.append(f"LOWER(`{prov_col}`) IN ({placeholders})")
            params.extend([p.lower() for p in providers])
    where_sql = ("WHERE " + " AND ".join(where_parts)) if where_parts else ""
    return where_sql, params


def get_solar_summary1_data(
    user,
    date_from=None,
    date_to=None,
    providers=None,
    customers=None,
    states=None,
    sites=None,
    locations=None,
) -> dict:
    table_name = "installation_summary_solar"
    data = {
        "capacity_by_state": [],
        "land_type_by_state": [],
        "solar_generation": [],
        "power_sale": [],
    }
    table_exists = True

    try:
        with connection.cursor() as cursor:
            cursor.execute(f"SHOW COLUMNS FROM `{table_name}`;")
            cols = {r[0].lower() for r in cursor.fetchall()}
            where_sql, params = _summary_where_clause(
                cols, user, providers=providers, customers=customers, states=states, locations=locations
            )

            cursor.execute(f"SELECT state, SUM(capacity_mw) AS total_capacity FROM `{table_name}` {where_sql} GROUP BY state", params)
            data["capacity_by_state"] = cursor.fetchall()

            cursor.execute(f"SELECT state, land, COUNT(*) AS land_count FROM `{table_name}` {where_sql} GROUP BY state, land", params)
            data["land_type_by_state"] = cursor.fetchall()

            cursor.execute(f"SELECT solar_location_no, avg_estimate_gen_kwh FROM `{table_name}` {where_sql}", params)
            data["solar_generation"] = cursor.fetchall()

            cursor.execute(f"SELECT power_sale_details, state FROM `{table_name}` {where_sql}", params)
            data["power_sale"] = cursor.fetchall()
    except ProgrammingError:
        table_exists = False

    if not any(data.values()):
        rows = _fetch_solar_rows(
            user,
            ["site", "location", "daily_gen", "provider"],
            date_from=date_from,
            date_to=date_to,
            providers=providers,
            customers=customers,
            states=states,
            sites=sites,
            locations=locations,
            require_cols=["daily_gen"],
        )
        loc_sums = defaultdict(list)
        for r in rows:
            loc = r.get("location_clean") or r["site_clean"]
            val = clean_num(r.get("daily_gen"), default=None)
            if val is not None:
                loc_sums[loc].append(val)
        data["solar_generation"] = [
            (loc, round(sum(vals) / len(vals), 2))
            for loc, vals in sorted(loc_sums.items())
        ]

    return {
        "data": data,
        "table_exists": table_exists or bool(data["solar_generation"]),
        "table_name": table_name,
    }


def get_solar_installation_summary2_data(
    user,
    date_from=None,
    date_to=None,
    providers=None,
    customers=None,
    states=None,
    sites=None,
    locations=None,
) -> dict:
    table_name = "installation_summary_solar"
    power_sale_data = []
    land_data = []
    solar_locations = []
    oem_breakup = []

    try:
        with connection.cursor() as cursor:
            cursor.execute(f"SHOW COLUMNS FROM `{table_name}`;")
            cols = {r[0].lower() for r in cursor.fetchall()}
            where_sql, params = _summary_where_clause(
                cols, user, providers=providers, customers=customers, states=states, locations=locations
            )

            cursor.execute(f"SELECT power_sale_details, COUNT(*) AS cnt FROM `{table_name}` {where_sql} GROUP BY power_sale_details", params)
            power_sale_data = cursor.fetchall()

            cursor.execute(f"SELECT land, COUNT(*) AS cnt FROM `{table_name}` {where_sql} GROUP BY land", params)
            land_data = cursor.fetchall()

            cursor.execute(f"SELECT Solar_location_no, avg_estimate_gen_kwh FROM `{table_name}` {where_sql}", params)
            solar_locations = cursor.fetchall()

            cursor.execute(f"SELECT capacity_mw, firm, make, COUNT(Solar_location_no) AS loc_count FROM `{table_name}` {where_sql} GROUP BY capacity_mw, firm, make", params)
            oem_breakup = cursor.fetchall()
    except ProgrammingError:
        pass

    if not solar_locations:
        rows = _fetch_solar_rows(
            user,
            ["site", "location", "daily_gen", "provider"],
            date_from=date_from,
            date_to=date_to,
            providers=providers,
            customers=customers,
            states=states,
            sites=sites,
            locations=locations,
            require_cols=["daily_gen"],
        )
        loc_sums = defaultdict(list)
        oem_sites = defaultdict(set)
        for r in rows:
            loc = r.get("location_clean") or r["site_clean"]
            oem_name = r.get("provider_clean") or "Solar OEM"
            oem_sites[oem_name].add(loc)
            val = clean_num(r.get("daily_gen"), default=None)
            if val is not None:
                loc_sums[loc].append(val)
        solar_locations = [
            (loc, round(sum(vals) / len(vals), 2))
            for loc, vals in sorted(loc_sums.items())
        ]
        oem_breakup = [
            ("-", oem, oem, len(locs))
            for oem, locs in sorted(oem_sites.items())
        ]

    chart_data = {
        "power_sale_labels": [row[0] for row in power_sale_data],
        "power_sale_counts": [row[1] for row in power_sale_data],
        "land_labels": [row[0] for row in land_data],
        "land_counts": [row[1] for row in land_data],
    }

    return {
        "data": json.dumps(chart_data),
        "solar_locations": solar_locations,
        "oem_breakup": oem_breakup,
        "no_data": len(solar_locations) == 0 and len(oem_breakup) == 0,
        "no_data_msg": "No solar installation records available.",
    }


# ================= DASHBOARD APIs =================

def _finalize_scope_summaries(site_acc, loc_acc, finalize_fn, sort_key):
    """Build sorted site_summary and location_summary lists from accumulator dicts."""
    site_summary = [
        {"site": name, **finalize_fn(vals)}
        for name, vals in site_acc.items()
    ]
    location_summary = [
        {"location": name, "site": vals["site"], **finalize_fn(vals)}
        for name, vals in loc_acc.items()
    ]
    site_summary.sort(key=lambda x: x.get(sort_key, 0), reverse=True)
    location_summary.sort(key=lambda x: x.get(sort_key, 0), reverse=True)
    return site_summary, location_summary


def _clean_radiation(value):
    """Parse solar irradiation (kWh/m²) safely, handling comma-decimal typos like '3,44'."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        if math.isnan(value) or math.isinf(value):
            return None
        val = float(value)
    else:
        s = str(value).strip()
        if not s or s.lower() in {"none", "null", "-", "na", "nan"}:
            return None
        if re.fullmatch(r"\d+,\d{1,2}", s):
            s = s.replace(",", ".")
        val = clean_num(s, default=None)
    if val is None or val <= 0 or val > 20:
        return None
    return val


def _pick_row_radiation(rec: dict) -> tuple:
    """Return `(irradiation_kwh_m2, source_label)` preferring Tilted/POA over Horizontal/GHI."""
    for key, label in (
        ("tilted_radiation", "Tilted (POA)"),
        ("horizontal_radiation", "Horizontal (GHI)"),
        ("radiation", "Irradiation"),
    ):
        val = _clean_radiation(rec.get(key))
        if val is not None:
            return val, label
    return None, ""


def _load_solar_capacity_lookup(user) -> tuple:
    """
    Read installed capacity (converted from MW to kWp) from `installation_summary_solar`
    when available, returning `(by_loc_kwp, by_customer_kwp)`.
    """
    ttl = _solar_meta_ttl()
    is_restricted = bool(user and user.is_authenticated and not (user.is_superuser or user.is_staff))
    uname = user.username.lower().strip() if (user and user.is_authenticated) else ""
    cache_key = None
    if ttl > 0:
        ver = get_solar_meta_version()
        cache_key = f"solar:cap_lookup:v{ver}:{uname if is_restricted else '_all_'}"
        cached = safe_cache_get(cache_key)
        if cached is not None:
            return cached

    by_loc = {}
    by_customer_vals = defaultdict(float)
    try:
        with connection.cursor() as cursor:
            cursor.execute("SHOW COLUMNS FROM `installation_summary_solar`;")
            cols = {r[0].lower() for r in cursor.fetchall()}
            cap_col = "capacity_mw" if "capacity_mw" in cols else None
            if not cap_col:
                return {}, {}
            loc_col = "solar_location_no" if "solar_location_no" in cols else None
            cust_col = "customer" if "customer" in cols else None
            where_sql = ""
            params = []
            if cust_col and is_restricted:
                where_sql = f"WHERE LOWER(`{cust_col}`) = %s"
                params.append(uname)
            sel_loc = f"`{loc_col}`" if loc_col else "NULL"
            sel_cust = f"`{cust_col}`" if cust_col else "NULL"
            cursor.execute(
                f"SELECT `{cap_col}`, {sel_loc}, {sel_cust} FROM `installation_summary_solar` {where_sql}",
                params,
            )
            for cap_raw, loc_raw, cust_raw in cursor.fetchall():
                cap_mw = clean_num(cap_raw, default=None)
                if cap_mw is None or cap_mw <= 0:
                    continue
                cap_kwp = cap_mw * 1000.0
                loc = _clean_label(loc_raw)
                if loc:
                    by_loc[loc.lower()] = cap_kwp
                cust = _clean_label(cust_raw)
                if cust:
                    by_customer_vals[cust.lower()] += cap_kwp
    except Exception:
        pass

    result = (by_loc, dict(by_customer_vals))
    if cache_key:
        safe_cache_set(cache_key, result, timeout=ttl)
    return result


def _median(vals: list):
    if not vals:
        return None
    s = sorted(vals)
    n = len(s)
    mid = n // 2
    return (s[mid - 1] + s[mid]) / 2.0 if n % 2 == 0 else s[mid]


def _build_solar_capacity_maps(rows: list, user=None) -> dict:
    """
    Build installed-capacity lookup maps (kWp) for a set of solar rows.
    Priority:
      1. Explicit `capacity_kwp` / `capacity_mw` column on the row
      2. `installation_summary_solar` (`capacity_mw * 1000`) by location/site/customer
      3. Derived median `daily_gen / ((daily_plf / 100) * 24)` per (site, location)
    """
    if not rows:
        return {
            "summary_by_loc": {},
            "summary_by_cust": {},
            "derived_by_pair": {},
            "derived_by_site": {},
        }
    needs_summary = any(
        (clean_num(r.get("capacity_kwp"), default=None) or 0) <= 0
        and (clean_num(r.get("capacity_mw"), default=None) or 0) <= 0
        for r in rows
    )
    by_loc, by_cust = _load_solar_capacity_lookup(user) if needs_summary else ({}, {})
    derived_pair = defaultdict(list)
    derived_site = defaultdict(list)

    for r in rows:
        g = clean_num(r.get("daily_gen"), default=None)
        p = clean_num(r.get("daily_plf"), default=None)
        if g is not None and g > 0 and p is not None and 0.1 <= p <= 100.0:
            est_kwp = g / ((p / 100.0) * 24.0)
            if est_kwp > 0:
                site_k = (r.get("site_clean") or "Unknown").lower()
                loc_k = (r.get("location_clean") or r.get("site_clean") or "Unknown").lower()
                derived_pair[(site_k, loc_k)].append(est_kwp)
                derived_site[site_k].append(est_kwp)

    return {
        "summary_by_loc": by_loc,
        "summary_by_cust": by_cust,
        "derived_by_pair": {k: _median(v) for k, v in derived_pair.items()},
        "derived_by_site": {k: _median(v) for k, v in derived_site.items()},
    }


def _resolve_row_capacity_kwp(rec: dict, cap_maps: dict) -> tuple:
    """Return `(capacity_kwp, source_key)` for a single solar row."""
    cap_kwp = clean_num(rec.get("capacity_kwp"), default=None)
    if cap_kwp is not None and cap_kwp > 0:
        return cap_kwp, "table"

    cap_mw = clean_num(rec.get("capacity_mw"), default=None)
    if cap_mw is not None and cap_mw > 0:
        return cap_mw * 1000.0, "table"

    site_k = (rec.get("site_clean") or "Unknown").lower()
    loc_k = (rec.get("location_clean") or rec.get("site_clean") or "Unknown").lower()
    cust_k = (rec.get("customer_clean") or "").lower()

    summary_by_loc = cap_maps.get("summary_by_loc") or {}
    if loc_k in summary_by_loc:
        return summary_by_loc[loc_k], "installation_summary"
    if site_k in summary_by_loc:
        return summary_by_loc[site_k], "installation_summary"

    derived_by_pair = cap_maps.get("derived_by_pair") or {}
    if (site_k, loc_k) in derived_by_pair:
        return derived_by_pair[(site_k, loc_k)], "derived_from_plf"

    derived_by_site = cap_maps.get("derived_by_site") or {}
    if site_k in derived_by_site:
        return derived_by_site[site_k], "derived_from_plf"

    summary_by_cust = cap_maps.get("summary_by_cust") or {}
    if cust_k and cust_k in summary_by_cust and summary_by_cust[cust_k] > 0:
        return summary_by_cust[cust_k], "installation_summary"

    return None, ""


def get_solar_generation_data(
    user,
    site=None,
    year=None,
    month=None,
    day=None,
    max_rows=None,
    **filter_kwargs,
) -> dict:
    rows = _fetch_solar_rows(
        user,
        [
            "site", "location", "daily_gen", "monthly_gen", "yearly_gen",
            "daily_plf", "tilted_radiation", "horizontal_radiation", "radiation",
            "capacity_kwp", "capacity_mw",
        ],
        site=site,
        year=year,
        month=month,
        day=day,
        require_cols=["daily_gen"],
        limit=max_rows,
        **filter_kwargs,
    )

    cap_maps = _build_solar_capacity_maps(rows, user=user)

    distinct_sites, distinct_locations = set(), set()
    treemap_sum = defaultdict(float)
    monthly_sum = defaultdict(float)
    site_acc = defaultdict(lambda: {"total": 0.0, "days": 0})
    loc_acc = defaultdict(lambda: {"site": "", "total": 0.0, "days": 0})
    kpi_daily = kpi_monthly = kpi_yearly = 0.0
    rows_out = []

    # PR & Specific Yield accumulators
    asset_caps = {}
    cap_sources = set()
    sy_energy_sum = 0.0
    sy_daily_vals = []
    pr_actual_sum = 0.0
    pr_theo_sum = 0.0
    pr_daily_vals = []
    pr_source_counts = defaultdict(int)

    for r in rows:
        dt = r["dt"]
        site_val = r.get("site_clean") or "Unknown"
        loc_val = r.get("location_clean") or site_val
        distinct_sites.add(site_val)
        distinct_locations.add(loc_val)

        dval_opt = clean_num(r.get("daily_gen"), default=None)
        dval = dval_opt if dval_opt is not None else 0.0
        mval = clean_num(r.get("monthly_gen"), default=0.0)
        yval = clean_num(r.get("yearly_gen"), default=0.0)

        cap_kwp, cap_src = _resolve_row_capacity_kwp(r, cap_maps)
        rad_val, rad_src = _pick_row_radiation(r)

        row_sy = None
        row_pr = None
        if cap_kwp and cap_kwp > 0:
            asset_key = (site_val.lower(), loc_val.lower())
            if asset_key not in asset_caps:
                asset_caps[asset_key] = cap_kwp
            if cap_src:
                cap_sources.add(cap_src)

            if dval_opt is not None and dval_opt >= 0:
                sy_energy_sum += dval_opt
                row_sy = dval_opt / cap_kwp
                sy_daily_vals.append(row_sy)

            if dval_opt is not None and dval_opt > 0 and rad_val is not None and rad_val > 0:
                theo_kwh = cap_kwp * rad_val
                cand_pr = (dval_opt / theo_kwh) * 100.0 if theo_kwh > 0 else None
                if cand_pr is not None and 0 < cand_pr <= 150.0:
                    pr_actual_sum += dval_opt
                    pr_theo_sum += theo_kwh
                    pr_daily_vals.append(cand_pr)
                    pr_source_counts[rad_src] += 1
                    row_pr = cand_pr

        kpi_daily += dval
        kpi_monthly += mval
        kpi_yearly += yval
        treemap_sum[str(dt.year)] += dval
        monthly_sum[dt.strftime("%B")] += dval

        site_acc[site_val]["total"] += dval
        site_acc[site_val]["days"] += 1
        loc_acc[loc_val]["site"] = site_val
        loc_acc[loc_val]["total"] += dval
        loc_acc[loc_val]["days"] += 1

        rows_out.append({
            "date": dt.strftime("%Y-%m-%d"),
            "site": site_val,
            "location": loc_val,
            "daily_generation": round(dval, 2),
            "monthly_generation": round(mval, 2),
            "yearly_generation": round(yval, 2),
            "radiation": round(rad_val, 2) if rad_val is not None else None,
            "pr": round(row_pr, 2) if row_pr is not None else None,
            "specific_yield": round(row_sy, 3) if row_sy is not None else None,
        })

    total_cap_kwp = sum(asset_caps.values())
    pr_pct = round((pr_actual_sum / pr_theo_sum) * 100.0, 2) if pr_theo_sum > 0 else None
    pr_avg_daily = round(sum(pr_daily_vals) / len(pr_daily_vals), 2) if pr_daily_vals else None
    pr_source = max(pr_source_counts.items(), key=lambda x: x[1])[0] if pr_source_counts else ""
    specific_yield_total = round(sy_energy_sum / total_cap_kwp, 2) if total_cap_kwp > 0 and sy_daily_vals else None
    specific_yield_daily_avg = round(sum(sy_daily_vals) / len(sy_daily_vals), 2) if sy_daily_vals else None
    cap_source_label = (
        "table" if "table" in cap_sources
        else ("installation_summary" if "installation_summary" in cap_sources
              else ("derived_from_plf" if "derived_from_plf" in cap_sources else ""))
    )

    site_summary, location_summary = _finalize_scope_summaries(
        site_acc,
        loc_acc,
        lambda v: {
            "total_gen": round(v["total"], 2),
            "avg_daily": round(v["total"] / v["days"], 2) if v["days"] else 0.0,
            "days": v["days"],
        },
        "total_gen",
    )

    treemap_list = sorted(
        [{"name": k, "value": v} for k, v in treemap_sum.items()],
        key=lambda x: int(x["name"]),
    )
    monthly_list = [
        {"month": m, "value": round(monthly_sum[m], 2)}
        for m in MONTH_NAMES
        if m in monthly_sum
    ]
    years_list = sorted({int(x["name"]) for x in treemap_list})

    return {
        "sites": sorted(distinct_sites),
        "locations": sorted(distinct_locations),
        "years": years_list,
        "kpis": {
            "daily": round(kpi_daily, 2),
            "monthly": round(kpi_monthly, 2),
            "yearly": round(kpi_yearly, 2),
            "pr": pr_pct,
            "pr_avg_daily": pr_avg_daily,
            "pr_records": len(pr_daily_vals),
            "pr_source": pr_source,
            "pr_actual_energy_kwh": round(pr_actual_sum, 2),
            "pr_theoretical_energy_kwh": round(pr_theo_sum, 2),
            "specific_yield": specific_yield_total,
            "specific_yield_daily_avg": specific_yield_daily_avg,
            "specific_yield_records": len(sy_daily_vals),
            "installed_capacity_kwp": round(total_cap_kwp, 2),
            "capacity_source": cap_source_label,
        },
        "treemap": treemap_list,
        "monthly": monthly_list,
        "site_summary": site_summary,
        "location_summary": location_summary,
        "table_rows": rows_out,
    }


def _avg_pos(vals) -> float:
    pos = [v for v in vals if v is not None and v > 0]
    return round(sum(pos) / len(pos), 2) if pos else 0.0


def get_solar_plf_data(user, site=None, year=None, month=None, day=None, **filter_kwargs) -> dict:
    rows = _fetch_solar_rows(
        user,
        ["site", "location", "daily_plf", "monthly_plf", "yearly_plf", "daily_gen", "capacity_kwp", "capacity_mw"],
        site=site,
        year=year,
        month=month,
        day=day,
        require_cols=["daily_plf", "monthly_plf", "yearly_plf", "daily_gen"],
        **filter_kwargs,
    )

    if not rows:
        return {
            "kpis": {
                "daily": 0,
                "monthly": 0,
                "yearly": 0,
                "peak_daily": 0,
                "cuf": None,
                "peak_cuf": None,
                "cuf_actual_gen_kwh": 0,
                "cuf_capacity_kwp": 0,
                "cuf_total_hours": 0,
                "cuf_records": 0,
                "capacity_source": "",
                "total_records": 0,
                "site_count": 0,
                "location_count": 0,
            },
            "plf_quarterly": [],
            "plf_yearly_chart": [],
            "plf_monthly_chart": [],
            "site_summary": [],
            "location_summary": [],
            "table_rows": [],
            "years": [],
            "sites": [],
            "locations": [],
        }

    cap_maps = _build_solar_capacity_maps(rows, user=user)

    distinct_sites = {r["site_clean"] for r in rows}
    distinct_locations = {(r.get("location_clean") or r["site_clean"]) for r in rows}
    daily_vals = [clean_num(r.get("daily_plf"), default=0.0) for r in rows]
    monthly_vals = [clean_num(r.get("monthly_plf"), default=0.0) for r in rows]
    yearly_vals = [clean_num(r.get("yearly_plf"), default=0.0) for r in rows]

    kpi_daily = _avg_pos(daily_vals)
    kpi_monthly = _avg_pos(monthly_vals)
    kpi_yearly = _avg_pos(yearly_vals)
    pos_daily = [v for v in daily_vals if v > 0]
    peak_daily = round(max(pos_daily), 2) if pos_daily else 0.0

    qmap = defaultdict(list)
    m_map = defaultdict(list)
    y_map = defaultdict(list)
    site_map = defaultdict(lambda: {"daily": [], "monthly": [], "days": 0})
    loc_map = defaultdict(lambda: {"site": "", "daily": [], "monthly": [], "days": 0})
    table_rows = []

    # CUF accumulators: CUF(%) = Actual generation / (Plant capacity × Total hours) × 100
    asset_caps = {}
    cap_sources = set()
    cuf_gen_sum = 0.0
    cuf_cap_hrs_sum = 0.0
    cuf_daily_vals = []
    cuf_total_hours = 0

    for r in rows:
        dt = r["dt"]
        site_val = r["site_clean"]
        loc_val = r.get("location_clean") or site_val
        d_plf = clean_num(r.get("daily_plf"), default=0.0)
        m_plf = clean_num(r.get("monthly_plf"), default=0.0)
        y_plf = clean_num(r.get("yearly_plf"), default=0.0)
        d_gen = clean_num(r.get("daily_gen"), default=None)

        cap_kwp, cap_src = _resolve_row_capacity_kwp(r, cap_maps)
        row_cuf = None
        if cap_kwp and cap_kwp > 0:
            asset_key = (site_val.lower(), loc_val.lower())
            if asset_key not in asset_caps:
                asset_caps[asset_key] = cap_kwp
            if cap_src:
                cap_sources.add(cap_src)
            if d_gen is not None and d_gen >= 0:
                cap_hrs = cap_kwp * 24.0
                cuf_gen_sum += d_gen
                cuf_cap_hrs_sum += cap_hrs
                cuf_total_hours += 24
                row_cuf = (d_gen / cap_hrs) * 100.0
                cuf_daily_vals.append(row_cuf)

        q = (dt.month - 1) // 3 + 1
        q_val = d_plf if d_plf > 0 else m_plf
        if q_val > 0:
            qmap[q].append(q_val)
        if m_plf > 0:
            m_map[dt.month].append(m_plf)
        if y_plf > 0:
            y_map[dt.year].append(y_plf)

        st = site_map[site_val]
        st["days"] += 1
        lt = loc_map[loc_val]
        lt["site"] = site_val
        lt["days"] += 1
        if d_plf > 0:
            st["daily"].append(d_plf)
            lt["daily"].append(d_plf)
        if m_plf > 0:
            st["monthly"].append(m_plf)
            lt["monthly"].append(m_plf)

        table_rows.append({
            "date": dt.strftime("%Y-%m-%d"),
            "site": site_val,
            "location": loc_val,
            "quarter": f"Qtr {q}",
            "daily_plf": round(d_plf, 2) if d_plf > 0 else None,
            "monthly_plf": round(m_plf, 2) if m_plf > 0 else None,
            "yearly_plf": round(y_plf, 2) if y_plf > 0 else None,
            "cuf": round(row_cuf, 2) if row_cuf is not None else None,
        })

    cuf_pct = round((cuf_gen_sum / cuf_cap_hrs_sum) * 100.0, 2) if cuf_cap_hrs_sum > 0 else None
    peak_cuf = round(max(cuf_daily_vals), 2) if cuf_daily_vals else None
    total_cap_kwp = sum(asset_caps.values())
    cap_source_label = (
        "table" if "table" in cap_sources
        else ("installation_summary" if "installation_summary" in cap_sources
              else ("derived_from_plf" if "derived_from_plf" in cap_sources else ""))
    )

    site_summary = []
    for s_name, st in site_map.items():
        site_summary.append({
            "site": s_name,
            "avg_daily": _avg_pos(st["daily"]),
            "avg_monthly": _avg_pos(st["monthly"]),
            "peak_daily": round(max(st["daily"]), 2) if st["daily"] else 0.0,
            "days": st["days"],
        })
    site_summary.sort(key=lambda x: x["avg_daily"], reverse=True)

    location_summary = []
    for l_name, lt in loc_map.items():
        location_summary.append({
            "location": l_name,
            "site": lt["site"],
            "avg_daily": _avg_pos(lt["daily"]),
            "avg_monthly": _avg_pos(lt["monthly"]),
            "peak_daily": round(max(lt["daily"]), 2) if lt["daily"] else 0.0,
            "days": lt["days"],
        })
    location_summary.sort(key=lambda x: x["avg_daily"], reverse=True)
    table_rows.sort(key=lambda x: (x["date"], x["site"], x["location"]), reverse=True)

    return {
        "kpis": {
            "daily": kpi_daily,
            "monthly": kpi_monthly,
            "yearly": kpi_yearly,
            "peak_daily": peak_daily,
            "cuf": cuf_pct,
            "peak_cuf": peak_cuf,
            "cuf_actual_gen_kwh": round(cuf_gen_sum, 2),
            "cuf_capacity_kwp": round(total_cap_kwp, 2),
            "cuf_total_hours": cuf_total_hours,
            "cuf_records": len(cuf_daily_vals),
            "capacity_source": cap_source_label,
            "total_records": len(table_rows),
            "site_count": len(distinct_sites),
            "location_count": len(distinct_locations),
        },
        "plf_quarterly": [
            {"quarter": f"Qtr {q}", "value": _avg_pos(v)}
            for q, v in sorted(qmap.items())
        ],
        "plf_yearly_chart": [
            {"year": y, "value": _avg_pos(v)}
            for y, v in sorted(y_map.items())
        ],
        "plf_monthly_chart": [
            {"month": MONTH_NAMES[m - 1], "value": _avg_pos(v)}
            for m, v in sorted(m_map.items())
        ],
        "site_summary": site_summary,
        "location_summary": location_summary,
        "table_rows": table_rows,
        "years": sorted({r["dt"].year for r in rows}),
        "sites": sorted(distinct_sites),
        "locations": sorted(distinct_locations),
    }


def get_solar_generation_operating_data(user, site=None, year=None, month=None, day=None, **filter_kwargs) -> dict:
    rows = _fetch_solar_rows(
        user,
        ["site", "location", "gen_hours", "op_hours"],
        site=site,
        year=year,
        month=month,
        day=day,
        require_cols=["gen_hours", "op_hours"],
        **filter_kwargs,
    )

    if not rows:
        return {
            "years": [],
            "sites": [],
            "locations": [],
            "kpis": {
                "generation_daily_avg": 0,
                "operating_daily_avg": 0,
                "utilization_pct": 0,
                "total_records": 0,
                "site_count": 0,
                "location_count": 0,
            },
            "monthly_by_year": {},
            "monthly_trajectory": {
                "labels": [],
                "operating": [],
                "generation": [],
                "location_breakdown": [],
                "by_location": {},
            },
            "comparison": {"generation_total": 0, "operating_total": 0, "gap_total": 0},
            "site_summary": [],
            "location_summary": [],
            "table_rows": [],
        }

    distinct_sites = sorted({r["site_clean"] for r in rows})
    distinct_locations = sorted({(r.get("location_clean") or r["site_clean"]) for r in rows})
    gen_values = []
    op_values = []
    monthly_by_year = defaultdict(lambda: {m: {"gen_vals": [], "op_vals": []} for m in range(1, 13)})
    monthly_traj = defaultdict(lambda: {"gen_total": 0.0, "op_total": 0.0, "locs": defaultdict(lambda: {"gen": 0.0, "op": 0.0, "site": ""})})
    site_stats = defaultdict(lambda: {"gen_vals": [], "op_vals": [], "gen_total": 0.0, "op_total": 0.0, "days": 0})
    loc_stats = defaultdict(lambda: {"site": "", "gen_vals": [], "op_vals": [], "gen_total": 0.0, "op_total": 0.0, "days": 0})
    totals = {"gen": 0.0, "op": 0.0}
    table_rows = []

    for r in rows:
        dt = r["dt"]
        site_val = r["site_clean"]
        loc_val = r.get("location_clean") or site_val
        gen = clean_num(r.get("gen_hours"), default=None)
        op = clean_num(r.get("op_hours"), default=None)
        if gen is None and isinstance(r.get("gen_hours"), (timedelta, str)) and ":" in str(r.get("gen_hours") or ""):
            gen = to_hours(r.get("gen_hours"))
        if op is None and isinstance(r.get("op_hours"), (timedelta, str)) and ":" in str(r.get("op_hours") or ""):
            op = to_hours(r.get("op_hours"))

        st = site_stats[site_val]
        st["days"] += 1
        lt = loc_stats[loc_val]
        lt["site"] = site_val
        lt["days"] += 1

        ym_key = (dt.year, dt.month)
        mt = monthly_traj[ym_key]
        mloc = mt["locs"][loc_val]
        mloc["site"] = site_val

        if gen is not None:
            gen_values.append(gen)
            monthly_by_year[dt.year][dt.month]["gen_vals"].append(gen)
            totals["gen"] += gen
            st["gen_vals"].append(gen)
            st["gen_total"] += gen
            lt["gen_vals"].append(gen)
            lt["gen_total"] += gen
            mt["gen_total"] += gen
            mloc["gen"] += gen
        if op is not None:
            op_values.append(op)
            monthly_by_year[dt.year][dt.month]["op_vals"].append(op)
            totals["op"] += op
            st["op_vals"].append(op)
            st["op_total"] += op
            lt["op_vals"].append(op)
            lt["op_total"] += op
            mt["op_total"] += op
            mloc["op"] += op

        gap = round((op or 0.0) - (gen or 0.0), 2) if (gen is not None or op is not None) else None
        util = round((gen / op) * 100, 1) if (gen is not None and op and op > 0) else None
        table_rows.append({
            "date": dt.strftime("%Y-%m-%d"),
            "site": site_val,
            "location": loc_val,
            "gen_hours": round(gen, 2) if gen is not None else None,
            "op_hours": round(op, 2) if op is not None else None,
            "gap_hours": gap,
            "utilization_pct": util,
        })

    result_monthly = {}
    for y, months in monthly_by_year.items():
        lst = []
        for m in range(1, 13):
            gv = months[m]["gen_vals"]
            ov = months[m]["op_vals"]
            lst.append({
                "m": m,
                "gen": round(sum(gv) / len(gv), 2) if gv else None,
                "op": round(sum(ov) / len(ov), 2) if ov else None,
            })
        result_monthly[y] = lst

    month_abbr = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    sorted_ym = sorted(monthly_traj.keys())
    traj_labels = [f"{month_abbr[m - 1]} {y}" for y, m in sorted_ym]
    traj_op = [round(monthly_traj[ym]["op_total"], 1) for ym in sorted_ym]
    traj_gen = [round(monthly_traj[ym]["gen_total"], 1) for ym in sorted_ym]
    traj_loc_breakdown = [
        [
            {
                "location": loc_name,
                "site": loc_vals["site"],
                "op": round(loc_vals["op"], 1),
                "gen": round(loc_vals["gen"], 1),
            }
            for loc_name, loc_vals in sorted(monthly_traj[ym]["locs"].items())
        ]
        for ym in sorted_ym
    ]
    traj_by_location = {}
    for loc_name in distinct_locations:
        traj_by_location[loc_name] = {
            "operating": [
                round(monthly_traj[ym]["locs"][loc_name]["op"], 1) if loc_name in monthly_traj[ym]["locs"] else None
                for ym in sorted_ym
            ],
            "generation": [
                round(monthly_traj[ym]["locs"][loc_name]["gen"], 1) if loc_name in monthly_traj[ym]["locs"] else None
                for ym in sorted_ym
            ],
        }

    site_summary = []
    for site_name, st in sorted(site_stats.items(), key=lambda x: x[1]["op_total"], reverse=True):
        avg_g = round(sum(st["gen_vals"]) / len(st["gen_vals"]), 2) if st["gen_vals"] else 0.0
        avg_o = round(sum(st["op_vals"]) / len(st["op_vals"]), 2) if st["op_vals"] else 0.0
        util_pct = round((st["gen_total"] / st["op_total"]) * 100, 1) if st["op_total"] > 0 else 0.0
        site_summary.append({
            "site": site_name,
            "avg_gen": avg_g,
            "avg_op": avg_o,
            "total_gen": round(st["gen_total"], 2),
            "total_op": round(st["op_total"], 2),
            "utilization_pct": util_pct,
            "days": st["days"],
        })

    location_summary = []
    for loc_name, lt in sorted(loc_stats.items(), key=lambda x: x[1]["op_total"], reverse=True):
        avg_g = round(sum(lt["gen_vals"]) / len(lt["gen_vals"]), 2) if lt["gen_vals"] else 0.0
        avg_o = round(sum(lt["op_vals"]) / len(lt["op_vals"]), 2) if lt["op_vals"] else 0.0
        util_pct = round((lt["gen_total"] / lt["op_total"]) * 100, 1) if lt["op_total"] > 0 else 0.0
        location_summary.append({
            "location": loc_name,
            "site": lt["site"],
            "avg_gen": avg_g,
            "avg_op": avg_o,
            "total_gen": round(lt["gen_total"], 2),
            "total_op": round(lt["op_total"], 2),
            "utilization_pct": util_pct,
            "days": lt["days"],
        })

    gen_total = round(totals["gen"], 2)
    op_total = round(totals["op"], 2)
    utilization_pct = round((gen_total / op_total) * 100, 1) if op_total > 0 else 0.0
    gap_total = round(max(0.0, op_total - gen_total), 2)
    table_rows.sort(key=lambda x: (x["date"], x["site"], x["location"]), reverse=True)

    return {
        "years": sorted(result_monthly.keys()),
        "sites": distinct_sites,
        "locations": distinct_locations,
        "kpis": {
            "generation_daily_avg": round(sum(gen_values) / len(gen_values), 2) if gen_values else 0,
            "operating_daily_avg": round(sum(op_values) / len(op_values), 2) if op_values else 0,
            "utilization_pct": utilization_pct,
            "total_records": len(table_rows),
            "site_count": len(distinct_sites),
            "location_count": len(distinct_locations),
        },
        "monthly_by_year": result_monthly,
        "monthly_trajectory": {
            "labels": traj_labels,
            "operating": traj_op,
            "generation": traj_gen,
            "location_breakdown": traj_loc_breakdown,
            "by_location": traj_by_location,
        },
        "comparison": {
            "generation_total": gen_total,
            "operating_total": op_total,
            "gap_total": gap_total,
        },
        "site_summary": site_summary,
        "location_summary": location_summary,
        "table_rows": table_rows,
    }


def get_solar_weather_breakdown_data(user, site=None, year=None, month=None, day=None, **filter_kwargs) -> dict:
    rows = _fetch_solar_rows(
        user,
        ["site", "location", "gen_hours", "daily_gen", "weather", "breakdown", "gf", "fm", "s", "u"],
        site=site,
        year=year,
        month=month,
        day=day,
        **filter_kwargs,
    )

    all_sites, all_locations = set(), set()
    all_years = set()
    all_months = set()
    weather_sum = defaultdict(float)
    breakdown_count = defaultdict(int)
    site_acc = defaultdict(lambda: {"gen": 0.0, "dt": 0.0, "events": 0, "days": 0})
    loc_acc = defaultdict(lambda: {"site": "", "gen": 0.0, "dt": 0.0, "events": 0, "days": 0})
    gf_total = fm_total = s_total = u_total = 0.0

    for r in rows:
        dt = r["dt"]
        s_val = r.get("site_clean") or "Unknown"
        l_val = r.get("location_clean") or s_val
        all_sites.add(s_val)
        all_locations.add(l_val)
        all_years.add(dt.year)
        all_months.add(dt.month)

        gen_val = clean_num(r.get("gen_hours"), default=None)
        if gen_val is None:
            gen_val = clean_num(r.get("daily_gen"), default=0.0)

        w = normalize_text(r.get("weather")) or "Unknown"
        b = normalize_text(r.get("breakdown"))
        weather_sum[w] += gen_val
        has_bd = bool(b and b.lower() not in {"nil", "none", "na", "no"})
        if has_bd:
            breakdown_count[b] += 1

        r_gf = to_hours(r.get("gf"))
        r_fm = to_hours(r.get("fm"))
        r_s = to_hours(r.get("s"))
        r_u = to_hours(r.get("u"))
        r_dt = r_gf + r_fm + r_s + r_u
        gf_total += r_gf
        fm_total += r_fm
        s_total += r_s
        u_total += r_u

        site_acc[s_val]["gen"] += gen_val
        site_acc[s_val]["dt"] += r_dt
        site_acc[s_val]["events"] += 1 if has_bd else 0
        site_acc[s_val]["days"] += 1

        loc_acc[l_val]["site"] = s_val
        loc_acc[l_val]["gen"] += gen_val
        loc_acc[l_val]["dt"] += r_dt
        loc_acc[l_val]["events"] += 1 if has_bd else 0
        loc_acc[l_val]["days"] += 1

    site_summary, location_summary = _finalize_scope_summaries(
        site_acc,
        loc_acc,
        lambda v: {
            "downtime_hrs": round(v["dt"], 2),
            "gen_total": round(v["gen"], 2),
            "events": v["events"],
            "days": v["days"],
        },
        "downtime_hrs",
    )

    weather_list = sorted(
        [{"label": k, "value": round(v, 2)} for k, v in weather_sum.items()],
        key=lambda x: x["value"],
        reverse=True,
    )[:15]
    breakdown_list = sorted(
        [{"label": k, "count": v} for k, v in breakdown_count.items()],
        key=lambda x: x["count"],
        reverse=True,
    )[:15]

    return {
        "sites": sorted(all_sites),
        "locations": sorted(all_locations),
        "years": sorted(all_years),
        "months": sorted(all_months),
        "weather_data": weather_list,
        "breakdown_data": breakdown_list,
        "site_summary": site_summary,
        "location_summary": location_summary,
        "kpis": {
            "gf": round(gf_total, 2),
            "fm": round(fm_total, 2),
            "s": round(s_total, 2),
            "u": round(u_total, 2),
        },
    }


def get_solar_breakdown_generation_weather_data(user, year=None, month=None, day=None, **filter_kwargs) -> dict:
    rows = _fetch_solar_rows(
        user,
        ["site", "location", "daily_gen", "gen_hours", "weather"],
        year=year,
        month=month,
        day=day,
        require_cols=["daily_gen"],
        **filter_kwargs,
    )

    if not rows:
        return {"status": "no_data"}

    line_data = []
    weather_map = defaultdict(float)
    site_acc = defaultdict(lambda: {"gen": 0.0, "gh": 0.0, "days": 0})
    loc_acc = defaultdict(lambda: {"site": "", "gen": 0.0, "gh": 0.0, "days": 0})

    for r in rows:
        s_val = r.get("site_clean") or "Unknown"
        l_val = r.get("location_clean") or s_val
        gen_v = clean_num(r.get("daily_gen"), default=0.0)
        gh_v = clean_num(r.get("gen_hours"), default=0.0)
        w = str(r.get("weather") or "Unknown").strip() or "Unknown"
        line_data.append({
            "date": r["dt"].strftime("%Y-%m-%d"),
            "gen": gen_v,
            "gh": gh_v,
        })
        weather_map[w] += gen_v
        site_acc[s_val]["gen"] += gen_v
        site_acc[s_val]["gh"] += gh_v
        site_acc[s_val]["days"] += 1
        loc_acc[l_val]["site"] = s_val
        loc_acc[l_val]["gen"] += gen_v
        loc_acc[l_val]["gh"] += gh_v
        loc_acc[l_val]["days"] += 1

    site_summary, location_summary = _finalize_scope_summaries(
        site_acc,
        loc_acc,
        lambda v: {
            "total_gen": round(v["gen"], 2),
            "avg_gen": round(v["gen"] / v["days"], 2) if v["days"] else 0.0,
            "avg_gh": round(v["gh"] / v["days"], 2) if v["days"] else 0.0,
            "days": v["days"],
        },
        "total_gen",
    )

    return {
        "status": "ok",
        "line": line_data,
        "weather": [{"weather": k, "generation": v} for k, v in weather_map.items()],
        "site_summary": site_summary,
        "location_summary": location_summary,
        "kpi": {
            "avg_gen": round(sum(r["gen"] for r in line_data) / len(line_data), 2),
            "avg_gh": round(sum(r["gh"] for r in line_data) / len(line_data), 2),
        },
    }


def get_solar_generation_by_day_dropdowns(user) -> dict:
    rows = _fetch_solar_rows(user, [])
    years = sorted({r["dt"].year for r in rows})
    months = sorted({r["dt"].month for r in rows})
    days = sorted({r["dt"].day for r in rows})
    return {
        "years": years,
        "months": [(m, calendar.month_name[m]) for m in months],
        "days": days,
    }


def _simple_exponential_smoothing(series, alpha=0.25):
    if not series:
        return [], 0.0
    fitted = [series[0]]
    level = series[0]
    for t in range(1, len(series)):
        level = alpha * series[t] + (1 - alpha) * level
        fitted.append(level)
    return fitted, level


def _ses_forecast_bundle(series, h: int, max_day: int, min_std: float) -> dict:
    if sum(series) == 0:
        zeros = [0.0] * h
        return {"start_day": max_day + 1, "forecast": zeros, "upper": zeros, "lower": zeros}

    fitted, last_level = _simple_exponential_smoothing(series, alpha=0.25)
    residuals = [series[i] - fitted[i] for i in range(len(fitted))]
    if len(residuals) >= 2:
        mean_r = sum(residuals) / len(residuals)
        var = sum((r - mean_r) ** 2 for r in residuals) / (len(residuals) - 1)
        resid_std = math.sqrt(max(var, 0.0))
    else:
        resid_std = max(abs(series[-1]) * 0.05, min_std)

    fcast = [last_level] * h
    z = 1.96
    upper, lower = [], []
    for i in range(1, h + 1):
        margin = z * resid_std * math.sqrt(i)
        upper.append(round(fcast[i - 1] + margin, 3))
        lower.append(round(max(fcast[i - 1] - margin, 0.0), 3))

    return {
        "start_day": max_day + 1,
        "forecast": [round(x, 3) for x in fcast],
        "upper": upper,
        "lower": lower,
    }


def get_solar_generation_by_day_data(user, year=None, month=None, day=None, forecast_days=10, **filter_kwargs) -> dict:
    h = int(forecast_days or 10)
    rows = _fetch_solar_rows(
        user,
        ["site", "location", "daily_gen", "gen_hours"],
        year=year,
        month=month,
        day=day,
        require_cols=["daily_gen"],
        **filter_kwargs,
    )

    agg_by_day = {}
    site_acc = defaultdict(lambda: {"gen": 0.0, "gh": 0.0, "days": 0})
    loc_acc = defaultdict(lambda: {"site": "", "gen": 0.0, "gh": 0.0, "days": 0})
    for r in rows:
        d = r["dt"].day
        s_val = r.get("site_clean") or "Unknown"
        l_val = r.get("location_clean") or s_val
        gen_v = clean_num(r.get("daily_gen"), default=0.0)
        gh_v = clean_num(r.get("gen_hours"), default=0.0)
        if d not in agg_by_day:
            agg_by_day[d] = {"gen": 0.0, "gh": 0.0, "count": 0}
        agg_by_day[d]["gen"] += gen_v
        agg_by_day[d]["gh"] += gh_v
        agg_by_day[d]["count"] += 1
        site_acc[s_val]["gen"] += gen_v
        site_acc[s_val]["gh"] += gh_v
        site_acc[s_val]["days"] += 1
        loc_acc[l_val]["site"] = s_val
        loc_acc[l_val]["gen"] += gen_v
        loc_acc[l_val]["gh"] += gh_v
        loc_acc[l_val]["days"] += 1

    if not agg_by_day:
        return {"status": "no_data", "rows": [], "site_summary": [], "location_summary": []}

    site_summary, location_summary = _finalize_scope_summaries(
        site_acc,
        loc_acc,
        lambda v: {
            "avg_gen": round(v["gen"] / v["days"], 2) if v["days"] else 0.0,
            "avg_gh": round(v["gh"] / v["days"], 2) if v["days"] else 0.0,
            "total_gen": round(v["gen"], 2),
            "days": v["days"],
        },
        "avg_gen",
    )

    max_day = max(agg_by_day.keys())
    days, gen_series, gh_series = [], [], []
    for d in range(1, max_day + 1):
        rec = agg_by_day.get(d)
        days.append(d)
        if rec:
            gen_series.append(round(rec["gen"], 3))
            gh_series.append(round(rec["gh"] / rec["count"], 3) if rec["count"] else 0.0)
        else:
            gen_series.append(0.0)
            gh_series.append(0.0)

    f_gen = _ses_forecast_bundle(gen_series, h, max_day, min_std=1.0)
    f_gh = _ses_forecast_bundle(gh_series, h, max_day, min_std=0.5)
    pos_gen = [g for g in gen_series if g > 0]
    pos_gh = [g for g in gh_series if g > 0]
    peak_gen = max(pos_gen) if pos_gen else 0.0
    peak_day = days[gen_series.index(peak_gen)] if peak_gen > 0 else "-"

    return {
        "status": "ok",
        "days": days,
        "gen_series": gen_series,
        "gh_series": gh_series,
        "forecast_days": h,
        "forecast_gen": f_gen,
        "forecast_gh": f_gh,
        "site_summary": site_summary,
        "location_summary": location_summary,
        "kpis": {
            "avg_daily_gen": round(sum(pos_gen) / len(pos_gen), 2) if pos_gen else 0.0,
            "peak_gen": round(peak_gen, 2),
            "peak_day": peak_day,
            "avg_daily_gh": round(sum(pos_gh) / len(pos_gh), 2) if pos_gh else 0.0,
            "forecast_gen_avg": round(f_gen["forecast"][0], 2) if f_gen.get("forecast") else 0.0,
            "forecast_gh_avg": round(f_gh["forecast"][0], 2) if f_gh.get("forecast") else 0.0,
            "actual_days": len(days),
        },
    }


def get_solar_trend_analysis_data(user, site=None, year=None, month=None, day=None, **filter_kwargs) -> dict:
    rows = _fetch_solar_rows(
        user,
        ["site", "location", "daily_gen", "avail", "grid_ok", "daily_plf", "monthly_plf", "yearly_plf", "radiation"],
        site=site,
        year=year,
        month=month,
        day=day,
        **filter_kwargs,
    )

    gen_month_year = defaultdict(lambda: defaultdict(list))
    availability_year = defaultdict(list)
    plf_month_year = defaultdict(lambda: defaultdict(list))
    radiation_points = []
    all_sites, all_locations = set(), set()
    site_acc = defaultdict(lambda: {"gen": [], "avail": [], "plf": [], "days": 0})
    loc_acc = defaultdict(lambda: {"site": "", "gen": [], "avail": [], "plf": [], "days": 0})

    for r in rows:
        dt = r["dt"]
        y, m = dt.year, dt.month
        s_val = r.get("site_clean") or "Unknown"
        l_val = r.get("location_clean") or s_val
        all_sites.add(s_val)
        all_locations.add(l_val)

        gen = clean_num(r.get("daily_gen"), default=None)
        avail = clean_num(r.get("avail"), default=None)
        if avail is None:
            avail = clean_num(r.get("grid_ok"), default=None)

        plf = clean_num(r.get("daily_plf"), default=None)
        if plf is None:
            plf = clean_num(r.get("monthly_plf"), default=None)
        if plf is None:
            plf = clean_num(r.get("yearly_plf"), default=None)

        rad = clean_num(r.get("radiation"), default=None)

        site_acc[s_val]["days"] += 1
        loc_acc[l_val]["site"] = s_val
        loc_acc[l_val]["days"] += 1
        if gen is not None:
            gen_month_year[y][m].append(gen)
            site_acc[s_val]["gen"].append(gen)
            loc_acc[l_val]["gen"].append(gen)
        if avail is not None:
            availability_year[y].append(avail)
            site_acc[s_val]["avail"].append(avail)
            loc_acc[l_val]["avail"].append(avail)
        if rad is not None and gen is not None:
            radiation_points.append({"radiation": rad, "generation": gen})
        if plf is not None:
            plf_month_year[y][m].append(plf)
            site_acc[s_val]["plf"].append(plf)
            loc_acc[l_val]["plf"].append(plf)

    site_summary, location_summary = _finalize_scope_summaries(
        site_acc,
        loc_acc,
        lambda v: {
            "avg_gen": round(sum(v["gen"]) / len(v["gen"]), 2) if v["gen"] else 0.0,
            "avg_avail": round(sum(v["avail"]) / len(v["avail"]), 2) if v["avail"] else 0.0,
            "avg_plf": round(sum(v["plf"]) / len(v["plf"]), 2) if v["plf"] else 0.0,
            "days": v["days"],
        },
        "avg_gen",
    )

    years = sorted(set(gen_month_year.keys()) | set(availability_year.keys()) | set(plf_month_year.keys()))

    gen_trend = {
        y: [
            round(sum(gen_month_year[y][m]) / len(gen_month_year[y][m]), 3)
            if gen_month_year[y][m] else None
            for m in range(1, 13)
        ]
        for y in years
    }
    availability = [
        round(sum(availability_year[y]) / len(availability_year[y]), 3)
        if availability_year[y] else None
        for y in years
    ]
    plf_chart = {
        y: [
            round(sum(plf_month_year[y][m]) / len(plf_month_year[y][m]), 3)
            if plf_month_year[y][m] else None
            for m in range(1, 13)
        ]
        for y in years
    }

    return {
        "status": "ok",
        "years": years,
        "month_names": MONTH_ABBR,
        "gen_trend": gen_trend,
        "availability": availability,
        "plf_chart": plf_chart,
        "radiation_points": radiation_points,
        "years_ordered": years,
        "sites": sorted(all_sites),
        "locations": sorted(all_locations),
        "site_summary": site_summary,
        "location_summary": location_summary,
    }


def get_solar_summary_dashboard_data(user, site=None, year=None, quarter=None, month=None, **filter_kwargs) -> dict:
    rows = _fetch_solar_rows(
        user,
        ["site", "location", "gen_hours", "op_hours", "daily_plf", "monthly_plf", "grid_ok", "avail", "gf", "fm", "s", "u"],
        site=site,
        year=year,
        quarter=quarter,
        month=month,
        **filter_kwargs,
    )

    monthly = defaultdict(lambda: defaultdict(float))
    sites, locations, years = set(), set(), set()
    plf_vals, grid_vals, avail_vals = [], [], []
    gf_total = fm_total = s_total = u_total = 0.0
    total_gen_hrs = total_op_hrs = 0.0
    site_stats = defaultdict(lambda: {
        "plf": [], "grid": [], "avail": [],
        "gen_hrs": 0.0, "op_hrs": 0.0, "dt_hrs": 0.0, "days": 0,
    })
    loc_stats = defaultdict(lambda: {
        "site": "", "plf": [], "grid": [], "avail": [],
        "gen_hrs": 0.0, "op_hrs": 0.0, "dt_hrs": 0.0, "days": 0,
    })
    table_rows = []

    for r in rows:
        dt = r["dt"]
        y, m = dt.year, dt.month
        site_val = r["site_clean"]
        loc_val = r.get("location_clean") or site_val
        years.add(y)
        sites.add(site_val)
        locations.add(loc_val)

        g_hr = clean_num(r.get("gen_hours"), default=0.0)
        o_hr = clean_num(r.get("op_hours"), default=0.0)
        monthly[y][m] += g_hr
        monthly[y][m + 100] += o_hr
        total_gen_hrs += g_hr
        total_op_hrs += o_hr

        plf_v = clean_num(r.get("daily_plf"), default=None)
        if plf_v is None:
            plf_v = clean_num(r.get("monthly_plf"), default=None)
        if plf_v is not None and plf_v > 0:
            plf_vals.append(plf_v)

        grid_v = clean_num(r.get("grid_ok"), default=None)
        if grid_v is not None and grid_v > 0:
            grid_vals.append(grid_v)

        avail_v = clean_num(r.get("avail"), default=None)
        if avail_v is not None and avail_v > 0:
            avail_vals.append(avail_v)

        r_gf = to_hours(r.get("gf"))
        r_fm = to_hours(r.get("fm"))
        r_s = to_hours(r.get("s"))
        r_u = to_hours(r.get("u"))
        r_dt = round(r_gf + r_fm + r_s + r_u, 2)

        gf_total += r_gf
        fm_total += r_fm
        s_total += r_s
        u_total += r_u

        st = site_stats[site_val]
        st["days"] += 1
        st["gen_hrs"] += g_hr
        st["op_hrs"] += o_hr
        st["dt_hrs"] += r_dt
        lt = loc_stats[loc_val]
        lt["site"] = site_val
        lt["days"] += 1
        lt["gen_hrs"] += g_hr
        lt["op_hrs"] += o_hr
        lt["dt_hrs"] += r_dt
        if plf_v is not None and plf_v > 0:
            st["plf"].append(plf_v)
            lt["plf"].append(plf_v)
        if grid_v is not None and grid_v > 0:
            st["grid"].append(grid_v)
            lt["grid"].append(grid_v)
        if avail_v is not None and avail_v > 0:
            st["avail"].append(avail_v)
            lt["avail"].append(avail_v)

        table_rows.append({
            "date": dt.strftime("%Y-%m-%d"),
            "site": site_val,
            "location": loc_val,
            "plf": round(plf_v, 2) if plf_v is not None else None,
            "grid_ok": round(grid_v, 2) if grid_v is not None else None,
            "avail": round(avail_v, 2) if avail_v is not None else None,
            "gen_hours": round(g_hr, 2),
            "op_hours": round(o_hr, 2),
            "downtime_hours": r_dt,
        })

    monthly_out = {
        y: [
            {
                "m": m,
                "gen": round(monthly[y].get(m, 0.0), 3),
                "op": round(monthly[y].get(m + 100, 0.0), 3),
            }
            for m in range(1, 13)
        ]
        for y in sorted(years)
    }

    site_summary = []
    for s_name, st in sorted(site_stats.items(), key=lambda x: x[1]["op_hrs"], reverse=True):
        site_summary.append({
            "site": s_name,
            "avg_plf": round(sum(st["plf"]) / len(st["plf"]), 2) if st["plf"] else 0.0,
            "avg_grid": round(sum(st["grid"]) / len(st["grid"]), 2) if st["grid"] else 0.0,
            "avg_avail": round(sum(st["avail"]) / len(st["avail"]), 2) if st["avail"] else 0.0,
            "total_gen_hrs": round(st["gen_hrs"], 1),
            "total_op_hrs": round(st["op_hrs"], 1),
            "downtime_hrs": round(st["dt_hrs"], 1),
            "days": st["days"],
        })

    location_summary = []
    for l_name, lt in sorted(loc_stats.items(), key=lambda x: x[1]["op_hrs"], reverse=True):
        location_summary.append({
            "location": l_name,
            "site": lt["site"],
            "avg_plf": round(sum(lt["plf"]) / len(lt["plf"]), 2) if lt["plf"] else 0.0,
            "avg_grid": round(sum(lt["grid"]) / len(lt["grid"]), 2) if lt["grid"] else 0.0,
            "avg_avail": round(sum(lt["avail"]) / len(lt["avail"]), 2) if lt["avail"] else 0.0,
            "total_gen_hrs": round(lt["gen_hrs"], 1),
            "total_op_hrs": round(lt["op_hrs"], 1),
            "downtime_hrs": round(lt["dt_hrs"], 1),
            "days": lt["days"],
        })

    table_rows.sort(key=lambda x: (x["date"], x["site"], x["location"]), reverse=True)

    total_dt = gf_total + fm_total + s_total + u_total
    pie = []
    if total_dt > 0:
        pie = [
            {"label": "GF", "name": "Grid Fault", "value": round(gf_total / total_dt * 100, 2), "hours": round(gf_total, 2)},
            {"label": "FM", "name": "Forced Maint.", "value": round(fm_total / total_dt * 100, 2), "hours": round(fm_total, 2)},
            {"label": "S", "name": "Scheduled", "value": round(s_total / total_dt * 100, 2), "hours": round(s_total, 2)},
            {"label": "U", "name": "Unplanned", "value": round(u_total / total_dt * 100, 2), "hours": round(u_total, 2)},
        ]

    return {
        "status": "ok",
        "years": sorted(years),
        "sites": sorted(sites),
        "locations": sorted(locations),
        "monthly_by_year": monthly_out,
        "kpis": {
            "plf_daily": round(sum(plf_vals) / len(plf_vals), 2) if plf_vals else 0,
            "grid_ok": round(sum(grid_vals) / len(grid_vals), 2) if grid_vals else 0,
            "plant_availability": round(sum(avail_vals) / len(avail_vals), 2) if avail_vals else 0,
            "total_downtime_hours": round(total_dt, 2),
            "total_gen_hours": round(total_gen_hrs, 1),
            "total_op_hours": round(total_op_hrs, 1),
            "site_count": len(sites),
            "location_count": len(locations),
            "total_records": len(table_rows),
        },
        "pie": pie,
        "downtime_total_hours": round(total_dt, 2),
        "site_summary": site_summary,
        "location_summary": location_summary,
        "table_rows": table_rows,
    }


def get_solar_generation_report_data(user, site=None, year=None, quarter=None, month=None, day=None, **filter_kwargs) -> dict:
    rows = _fetch_solar_rows(
        user,
        ["site", "location", "daily_gen", "yearly_gen", "gf", "fm", "s", "u"],
        site=site,
        year=year,
        quarter=quarter,
        month=month,
        day=day,
        require_cols=["daily_gen"],
        **filter_kwargs,
    )

    allowed_months = QUARTER_MONTHS.get(quarter) if quarter else None
    if month:
        allowed_months = [int(month)]

    distinct_sites, distinct_locations = set(), set()
    years_set = set()
    monthly_by_year = defaultdict(lambda: defaultdict(float))
    yearly_sum = defaultdict(float)
    pivot_map = defaultdict(lambda: defaultdict(lambda: defaultdict(float)))
    all_daily_vals = []
    plf_yearly_generation = defaultdict(float)
    plf_total_day_generation = defaultdict(float)
    site_acc = defaultdict(lambda: {"total": 0.0, "days": 0})
    loc_acc = defaultdict(lambda: {"site": "", "total": 0.0, "days": 0})

    for r in rows:
        dt = r["dt"]
        y, m = dt.year, dt.month
        s_val = r.get("site_clean") or "Unknown"
        l_val = r.get("location_clean") or s_val
        years_set.add(y)
        distinct_sites.add(s_val)
        distinct_locations.add(l_val)

        daily_v = clean_num(r.get("daily_gen"), default=0.0)
        yearly_v = clean_num(r.get("yearly_gen"), default=0.0)

        plf_yearly_generation[y] += yearly_v
        plf_total_day_generation[y] += daily_v
        monthly_by_year[y][m] += daily_v
        yearly_sum[y] += daily_v
        pivot_map[y][((m - 1) // 3) + 1][m] += daily_v
        all_daily_vals.append(daily_v)
        site_acc[s_val]["total"] += daily_v
        site_acc[s_val]["days"] += 1
        loc_acc[l_val]["site"] = s_val
        loc_acc[l_val]["total"] += daily_v
        loc_acc[l_val]["days"] += 1

    site_summary, location_summary = _finalize_scope_summaries(
        site_acc,
        loc_acc,
        lambda v: {
            "total_gen": round(v["total"], 2),
            "avg_daily": round(v["total"] / v["days"], 2) if v["days"] else 0.0,
            "days": v["days"],
        },
        "total_gen",
    )

    monthly_out = {}
    for y in sorted(monthly_by_year.keys()):
        arr = []
        for mm in range(1, 13):
            if allowed_months and mm not in allowed_months:
                continue
            arr.append({
                "m": mm,
                "month_name": MONTH_NAMES[mm - 1],
                "gen": round(monthly_by_year[y].get(mm, 0.0), 3),
                "trend": 0,
            })
        gens = [x["gen"] for x in arr]
        for i in range(len(arr)):
            window = gens[max(0, i - 1):min(len(arr), i + 2)]
            arr[i]["trend"] = round(sum(window) / len(window), 3) if window else 0
        monthly_out[y] = arr

    pivot_rows = []
    for y in sorted(pivot_map.keys()):
        for q in sorted(pivot_map[y].keys()):
            pivot_rows.append({
                "type": "quarter",
                "year": y,
                "quarter": f"Qtr {q}",
                "quarter_total": round(sum(pivot_map[y][q].values()), 3),
            })
            for mm in sorted(pivot_map[y][q].keys()):
                pivot_rows.append({
                    "type": "month",
                    "year": y,
                    "quarter": f"Qtr {q}",
                    "month": MONTH_NAMES[mm - 1],
                    "total_daily_generation": round(pivot_map[y][q][mm], 3),
                })

    yearly_trend = []
    for y in sorted(yearly_sum.keys()):
        plf_val = (
            (plf_yearly_generation[y] / plf_total_day_generation[y]) * 100
            if plf_total_day_generation[y] > 0 else 0
        )
        yearly_trend.append({
            "year": y,
            "yearly_sum": round(yearly_sum[y], 3),
            "plf_yearly": round(plf_val, 3),
        })

    return {
        "status": "ok",
        "years": sorted(years_set),
        "sites": sorted(distinct_sites),
        "locations": sorted(distinct_locations),
        "kpis": {
            "daily_avg": round(sum(all_daily_vals) / len(all_daily_vals), 2) if all_daily_vals else 0,
            "monthly_avg": round(sum(yearly_sum.values()) / 12, 2) if yearly_sum else 0,
            "yearly_avg": round(sum(yearly_sum.values()) / len(yearly_sum), 2) if yearly_sum else 0,
            "total_generation": round(sum(yearly_sum.values()), 2) if yearly_sum else 0,
            "site_count": len(distinct_sites),
            "location_count": len(distinct_locations),
            "total_records": len(all_daily_vals),
        },
        "pivot_rows": pivot_rows,
        "monthly_by_year": monthly_out,
        "yearly_trend": yearly_trend,
        "site_summary": site_summary,
        "location_summary": location_summary,
    }


def get_solar_overall_breakdown_data(user, year=None, quarter=None, month=None, day=None, **filter_kwargs) -> dict:
    rows = _fetch_solar_rows(
        user,
        ["site", "location", "gen_hours", "gf", "fm", "s", "u", "weather", "breakdown"],
        year=year,
        quarter=quarter,
        month=month,
        day=day,
        **filter_kwargs,
    )

    gf_total = fm_total = s_total = u_total = generation_hours_total = 0.0
    breakdown_counter = defaultdict(int)
    weather_counter = defaultdict(int)
    years_set = set()
    site_acc = defaultdict(lambda: {"dt": 0.0, "gh": 0.0, "events": 0, "days": 0})
    loc_acc = defaultdict(lambda: {"site": "", "dt": 0.0, "gh": 0.0, "events": 0, "days": 0})

    for r in rows:
        years_set.add(r["dt"].year)
        s_val = r.get("site_clean") or "Unknown"
        l_val = r.get("location_clean") or s_val
        r_gf = to_hours(r.get("gf"))
        r_fm = to_hours(r.get("fm"))
        r_s = to_hours(r.get("s"))
        r_u = to_hours(r.get("u"))
        r_dt = r_gf + r_fm + r_s + r_u
        r_gh = to_hours(r.get("gen_hours"))

        gf_total += r_gf
        fm_total += r_fm
        s_total += r_s
        u_total += r_u
        generation_hours_total += r_gh

        has_bd = False
        if r.get("breakdown"):
            b = " ".join(str(r["breakdown"]).strip().lower().split())
            if b and b not in {"nil", "none", "na"}:
                breakdown_counter[b] += 1
                has_bd = True
        if r.get("weather"):
            w = " ".join(str(r["weather"]).strip().lower().split())
            if w and w not in {"nil", "none", "na"}:
                weather_counter[w] += 1

        site_acc[s_val]["dt"] += r_dt
        site_acc[s_val]["gh"] += r_gh
        site_acc[s_val]["events"] += 1 if has_bd else 0
        site_acc[s_val]["days"] += 1
        loc_acc[l_val]["site"] = s_val
        loc_acc[l_val]["dt"] += r_dt
        loc_acc[l_val]["gh"] += r_gh
        loc_acc[l_val]["events"] += 1 if has_bd else 0
        loc_acc[l_val]["days"] += 1

    site_summary, location_summary = _finalize_scope_summaries(
        site_acc,
        loc_acc,
        lambda v: {
            "breakdown_hrs": round(v["dt"], 2),
            "gen_hrs": round(v["gh"], 2),
            "breakdown_pct": round((v["dt"] / v["gh"] * 100) if v["gh"] else 0.0, 2),
            "events": v["events"],
            "days": v["days"],
        },
        "breakdown_hrs",
    )

    breakdown_hours = gf_total + fm_total + s_total + u_total
    gt_breakdown_percentage = round(
        (breakdown_hours / generation_hours_total * 100)
        if generation_hours_total else 0,
        2,
    )

    return {
        "status": "ok",
        "kpis": {
            "gt_breakdown_percentage": gt_breakdown_percentage,
            "total_breakdown_hours": round(breakdown_hours, 2),
            "generation_hours_total": round(generation_hours_total, 2),
            "total_breakdown_events": sum(breakdown_counter.values()),
            "unique_causes": len(breakdown_counter),
            "total_weather_days": sum(weather_counter.values()),
            "unique_weather_types": len(weather_counter),
        },
        "outage_mix": [
            {"code": "GF", "name": "Grid Fault", "hours": round(gf_total, 2)},
            {"code": "FM", "name": "Forced Maint.", "hours": round(fm_total, 2)},
            {"code": "S", "name": "Scheduled", "hours": round(s_total, 2)},
            {"code": "U", "name": "Unplanned", "hours": round(u_total, 2)},
        ],
        "filters": {
            "years": sorted(years_set),
        },
        "site_summary": site_summary,
        "location_summary": location_summary,
        "breakdown_table": [
            {"label": k.title(), "count": v}
            for k, v in sorted(breakdown_counter.items(), key=lambda x: -x[1])
        ],
        "weather_table": [
            {"condition": k.title(), "count": v}
            for k, v in sorted(weather_counter.items(), key=lambda x: -x[1])
        ],
        "weather_chart": [
            {"condition": k.title(), "count": v}
            for k, v in sorted(weather_counter.items(), key=lambda x: -x[1])
        ],
    }


def get_solar_grid_availability_data(user, site=None, year=None, month=None, day=None, **filter_kwargs) -> dict:
    """Grid OK % & Plant Availability % metrics for Solar Grid & Machine views."""
    rows = _fetch_solar_rows(
        user,
        ["site", "location", "avail", "grid_ok", "daily_plf", "monthly_plf"],
        site=site,
        year=year,
        month=month,
        day=day,
        **filter_kwargs,
    )

    sites, locations = set(), set()
    years = set()
    avail_vals = []
    grid_vals = []
    plf_vals = []
    monthly_by_year = defaultdict(lambda: {m: {"avail": [], "grid": []} for m in range(1, 13)})
    site_stats = defaultdict(lambda: {"avail": [], "grid": [], "plf": []})
    loc_stats = defaultdict(lambda: {"site": "", "avail": [], "grid": [], "plf": []})
    table_rows = []

    for r in rows:
        dt = r["dt"]
        s_name = r["site_clean"]
        l_name = r.get("location_clean") or s_name
        sites.add(s_name)
        locations.add(l_name)
        years.add(dt.year)

        av = clean_num(r.get("avail"), default=None)
        gr = clean_num(r.get("grid_ok"), default=None)
        plf = clean_num(r.get("daily_plf"), default=None)
        if plf is None:
            plf = clean_num(r.get("monthly_plf"), default=None)

        loc_stats[l_name]["site"] = s_name
        if av is not None:
            avail_vals.append(av)
            monthly_by_year[dt.year][dt.month]["avail"].append(av)
            site_stats[s_name]["avail"].append(av)
            loc_stats[l_name]["avail"].append(av)
        if gr is not None:
            grid_vals.append(gr)
            monthly_by_year[dt.year][dt.month]["grid"].append(gr)
            site_stats[s_name]["grid"].append(gr)
            loc_stats[l_name]["grid"].append(gr)
        if plf is not None:
            plf_vals.append(plf)
            site_stats[s_name]["plf"].append(plf)
            loc_stats[l_name]["plf"].append(plf)

        table_rows.append({
            "date": dt.strftime("%Y-%m-%d"),
            "site": s_name,
            "location": l_name,
            "plant_availability": round(av, 2) if av is not None else None,
            "grid_ok": round(gr, 2) if gr is not None else None,
            "plf": round(plf, 2) if plf is not None else None,
        })

    monthly_out = {
        y: [
            {
                "m": m,
                "avail": round(sum(d["avail"]) / len(d["avail"]), 2) if d["avail"] else None,
                "grid": round(sum(d["grid"]) / len(d["grid"]), 2) if d["grid"] else None,
            }
            for m, d in sorted(months.items())
        ]
        for y, months in sorted(monthly_by_year.items())
    }

    site_summary = [
        {
            "site": s_name,
            "plant_availability": round(sum(vals["avail"]) / len(vals["avail"]), 2) if vals["avail"] else 0,
            "grid_ok": round(sum(vals["grid"]) / len(vals["grid"]), 2) if vals["grid"] else 0,
            "plf": round(sum(vals["plf"]) / len(vals["plf"]), 2) if vals["plf"] else 0,
        }
        for s_name, vals in sorted(site_stats.items())
    ]

    location_summary = [
        {
            "location": l_name,
            "site": vals["site"],
            "plant_availability": round(sum(vals["avail"]) / len(vals["avail"]), 2) if vals["avail"] else 0,
            "grid_ok": round(sum(vals["grid"]) / len(vals["grid"]), 2) if vals["grid"] else 0,
            "plf": round(sum(vals["plf"]) / len(vals["plf"]), 2) if vals["plf"] else 0,
        }
        for l_name, vals in sorted(loc_stats.items())
    ]

    return {
        "status": "ok",
        "sites": sorted(sites),
        "locations": sorted(locations),
        "years": sorted(years),
        "kpis": {
            "plant_availability": round(sum(avail_vals) / len(avail_vals), 2) if avail_vals else 0,
            "grid_ok": round(sum(grid_vals) / len(grid_vals), 2) if grid_vals else 0,
            "plf": round(sum(plf_vals) / len(plf_vals), 2) if plf_vals else 0,
        },
        "monthly_by_year": monthly_out,
        "site_summary": site_summary,
        "location_summary": location_summary,
        "table_rows": list(reversed(table_rows)),
    }
