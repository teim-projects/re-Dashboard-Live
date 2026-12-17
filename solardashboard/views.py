from collections import defaultdict
from datetime import datetime
import re

from django.contrib.auth.decorators import login_required
from django.db import connection
from django.http import JsonResponse
from django.shortcuts import render

from solardashboard.data_service import (
    get_solar_breakdown_generation_weather_data,
    get_solar_executive_dashboard_data,
    get_solar_filter_context,
    get_solar_generation_by_day_data,
    get_solar_generation_by_day_dropdowns,
    get_solar_generation_data,
    get_solar_generation_operating_data,
    get_solar_generation_report_data,
    get_solar_grid_availability_data,
    get_solar_installation_summary2_data,
    get_solar_overall_breakdown_data,
    get_solar_plf_data,
    get_solar_summary1_data,
    get_solar_summary_dashboard_data,
    get_solar_trend_analysis_data,
    get_solar_weather_breakdown_data,
    solar_filter_kwargs_from_context,
    to_hours as _to_hours,
)


def _solar_api_filters(request) -> dict:
    f_ctx = get_solar_filter_context(request.user, request)
    return solar_filter_kwargs_from_context(f_ctx)


@login_required
def solar_dashboard(request):
    request.session["selected_energy_type"] = "solar"
    f_ctx = get_solar_filter_context(request.user, request)
    data = get_solar_executive_dashboard_data(
        request.user,
        year=request.GET.get("year"),
        month=request.GET.get("month"),
        **solar_filter_kwargs_from_context(f_ctx),
    )
    return render(request, "solar_dashboard.html", {**data, **f_ctx})


@login_required
def solar_summary1(request):
    f_ctx = get_solar_filter_context(request.user, request)
    context = get_solar_summary1_data(
        request.user,
        **solar_filter_kwargs_from_context(f_ctx),
    )
    return render(request, "solar_summary1.html", {**context, **f_ctx})


@login_required
def solar_installation_summary2(request):
    f_ctx = get_solar_filter_context(request.user, request)
    context = get_solar_installation_summary2_data(
        request.user,
        **solar_filter_kwargs_from_context(f_ctx),
    )
    return render(request, "solar_installation_summary2.html", {**context, **f_ctx})


@login_required
def solar_dashboard_genration(request):
    f_ctx = get_solar_filter_context(request.user, request)
    return render(request, "solar_dashboard_genration.html", f_ctx)


@login_required
def api_solar_data(request):
    max_rows = int(request.GET["max_rows"]) if request.GET.get("max_rows") else None
    data = get_solar_generation_data(
        request.user,
        year=request.GET.get("year"),
        month=request.GET.get("month"),
        day=request.GET.get("day"),
        max_rows=max_rows,
        **_solar_api_filters(request),
    )
    return JsonResponse(data, safe=True)


@login_required
def solar_plf_dashboard(request):
    f_ctx = get_solar_filter_context(request.user, request)
    return render(request, "solar_plf_dashboard.html", f_ctx)


@login_required
def api_solar_plf(request):
    data = get_solar_plf_data(
        request.user,
        year=request.GET.get("year"),
        month=request.GET.get("month"),
        day=request.GET.get("day"),
        **_solar_api_filters(request),
    )
    return JsonResponse(data)


@login_required
def solar_generation_operating(request):
    f_ctx = get_solar_filter_context(request.user, request)
    return render(request, "solar_generation_operating.html", f_ctx)


@login_required
def api_generation_operating(request):
    data = get_solar_generation_operating_data(
        request.user,
        year=request.GET.get("year"),
        month=request.GET.get("month"),
        day=request.GET.get("day"),
        **_solar_api_filters(request),
    )
    return JsonResponse(data)


# ----------------------------
# Helper functions
# ----------------------------
def _pick(col_map, *candidates):
    for cand in candidates:
        if cand and cand.lower() in col_map:
            return col_map[cand.lower()]
    return None


def _parse_date(v):
    if isinstance(v, datetime):
        return v.date()
    s = str(v)
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d-%b-%y", "%d-%b-%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except Exception:
            pass
    return None


def _norm(txt):
    if not txt:
        return None
    s = str(txt).strip().lower()
    s = re.sub(r'\s+', ' ', s)      # collapse multiple spaces
    s = re.sub(r'[^\w\s/&-]', '', s)  # remove odd punctuation
    return s.title()


def _safe(col):
    return f"`{col}`" if col else "NULL"


def _first_nonempty_sql(col_map, *candidates):
    columns = list(dict.fromkeys(
        col_map[candidate.lower()]
        for candidate in candidates
        if candidate.lower() in col_map
    ))
    expressions = [
        f"NULLIF(TRIM(`{column}`), '')"
        for column in columns
    ]
    if not expressions:
        return "NULL"
    if len(expressions) == 1:
        return expressions[0]
    return f"COALESCE({', '.join(expressions)})"


def _weather_site_key(value):
    return re.sub(r"[^a-z0-9]+", "", str(value or "").casefold())


@login_required
def solar_weather_breakdown_dashboard(request):
    request.session["selected_energy_type"] = "solar"
    f_ctx = get_solar_filter_context(request.user, request)
    return render(request, "solar_weather_breakdown_dashboard.html", f_ctx)


@login_required
def api_weather_breakdown(request):
    username = request.user.username.lower()
    site  = request.GET.get("site")
    year  = request.GET.get("year")
    month = request.GET.get("month")
    day   = request.GET.get("day")

    with connection.cursor() as cursor:
        cursor.execute("SHOW TABLES;")
        tables = [r[0] for r in cursor.fetchall()]

    user_solar_tables = [
        t for t in tables
        if t.lower().startswith(f"{username}_")
        and (
            t.lower().endswith("_solar")
            or t.lower().endswith("_solar_breakdowndata")
        )
    ]
    generation_tables = [
        table for table in user_solar_tables
        if table.lower().endswith("_solar")
    ]
    breakdown_tables = [
        table for table in user_solar_tables
        if table.lower().endswith("_solar_breakdowndata")
    ]

    generation_rows = []
    breakdown_rows = []
    all_sites, all_years, all_months = set(), set(), set()
    weather_sum = defaultdict(float)
    breakdown_count = defaultdict(int)
    site_dt_totals = defaultdict(float)
    loc_dt_totals = defaultdict(lambda: {"site": "", "dt": 0.0})
    gf_total = fm_total = s_total = u_total = 0.0

    def read_table_rows(table, is_breakdown):
        with connection.cursor() as cursor:
            cursor.execute(f"SHOW COLUMNS FROM `{table}`;")
            cols = [c[0] for c in cursor.fetchall()]
        col_map = {c.lower(): c for c in cols}

        date_col = _pick(
            col_map, "gen_date", "date", "reading_date", "generation_date",
            "event_date", "day",
        )
        site_sql = _first_nonempty_sql(
            col_map, "site", "site_name", "sitename", "location",
            "parent_site", "loc_no",
        )
        loc_sql = _first_nonempty_sql(
            col_map, "loc_no", "location", "solar_location_no", "site",
            "site_name", "parent_site",
        )
        weather_site_sql = _first_nonempty_sql(
            col_map, "parent_site", "loc_no", "location", "site",
            "site_name", "sitename",
        )
        gen_col = _pick(
            col_map, "generation_hours", "gen_hours", "generation",
            "daily_generation",
        ) if not is_breakdown else None
        weather_col = _pick(
            col_map, "weather", "weather_condition", "weather_type",
            "condition",
        )
        breakdown_col = _pick(
            col_map, "breakdown_remarks", "breakdown_details",
            "unnamed_19", "breakdown",
        )
        category_cols = {
            "gf": _pick(col_map, "gf", "grid_failure", "event_category_gf"),
            "fm": _pick(col_map, "fm", "forced_maintenance", "event_category_fm"),
            "s": _pick(col_map, "s", "shutdown", "event_category_s"),
            "u": _pick(col_map, "u", "unknown", "event_category_u"),
        }
        event_category_col = _pick(col_map, "event_category")
        event_category_source_col = _pick(col_map, "event_category_source")
        event_duration_cols = [
            column
            for column in (
                _pick(col_map, "capacity_weighted_hrs"),
                _pick(col_map, "duration_hrs"),
                _pick(col_map, "actual_equipment_hrs"),
            )
            if column
        ]
        if len(event_duration_cols) > 1:
            event_duration_sql = (
                f"COALESCE({', '.join(_safe(column) for column in event_duration_cols)})"
            )
        elif event_duration_cols:
            event_duration_sql = _safe(event_duration_cols[0])
        else:
            event_duration_sql = "NULL"

        if not date_col:
            return []
        conditions, params = [], []
        if year:
            conditions.append(f"YEAR(`{date_col}`)=%s")
            params.append(year)
        if month:
            conditions.append(f"MONTH(`{date_col}`)=%s")
            params.append(month)
        if day:
            conditions.append(f"DAY(`{date_col}`)=%s")
            params.append(day)

        where = "WHERE " + " AND ".join(conditions) if conditions else ""
        select_cols = [
            f"`{date_col}` AS dt",
            f"{site_sql} AS site",
            f"{loc_sql} AS loc_name",
            f"{weather_site_sql} AS weather_site",
            f"{_safe(gen_col)} AS gen",
            f"{_safe(weather_col)} AS weather",
            f"{_safe(breakdown_col)} AS breakdown",
            *(
                f"{_safe(category_cols[key])} AS {key}"
                for key in ("gf", "fm", "s", "u")
            ),
            f"{_safe(event_category_col)} AS event_category",
            f"{_safe(event_category_source_col)} AS event_category_source",
            f"{event_duration_sql} AS event_duration",
        ]
        query = (
            f"SELECT {', '.join(select_cols)} FROM `{table}` {where}"
        )
        with connection.cursor() as cursor:
            cursor.execute(query, params)
            data_rows = cursor.fetchall()
            description = [column[0].lower() for column in cursor.description]
        return [dict(zip(description, row)) for row in data_rows]

    for table in generation_tables:
        generation_rows.extend(read_table_rows(table, is_breakdown=False))
    for table in breakdown_tables:
        breakdown_rows.extend(read_table_rows(table, is_breakdown=True))

    if site:
        selected_site_key = _weather_site_key(site)
        matching_generation_rows = [
            row for row in generation_rows
            if selected_site_key in {
                _weather_site_key(row.get("site")),
                _weather_site_key(row.get("weather_site")),
            }
        ]
        related_site_keys = {selected_site_key}
        for row in matching_generation_rows:
            related_site_keys.update({
                _weather_site_key(row.get("site")),
                _weather_site_key(row.get("weather_site")),
            })
        generation_rows = matching_generation_rows
        breakdown_rows = [
            row for row in breakdown_rows
            if related_site_keys.intersection({
                _weather_site_key(row.get("site")),
                _weather_site_key(row.get("weather_site")),
            })
        ]

    for row in generation_rows + breakdown_rows:
        date_val = _parse_date(row.get("dt"))
        if not date_val:
            continue
        site_value = row.get("site")
        if not str(site_value or "").strip():
            site_value = row.get("weather_site")
        site_val = str(site_value or "Unknown").strip() or "Unknown"
        all_sites.add(site_val)
        all_years.add(date_val.year)
        all_months.add(date_val.month)

    weather_by_site_date = defaultdict(lambda: defaultdict(int))
    weather_by_date = defaultdict(lambda: defaultdict(int))
    for row in breakdown_rows:
        date_val = _parse_date(row.get("dt"))
        weather = _norm(row.get("weather"))
        if date_val and weather:
            weather_by_site_date[
                (_weather_site_key(row.get("weather_site")), date_val)
            ][weather] += 1
            weather_by_date[date_val][weather] += 1

    has_generation_hours = any(
        row.get("gen") is not None and str(row.get("gen")).strip()
        for row in generation_rows
    )
    has_event_hours = any(
        row.get("event_duration") is not None
        and str(row.get("event_duration")).strip()
        for row in breakdown_rows
    )
    weather_metric = (
        "generation_hours"
        if has_generation_hours
        else "breakdown_hours" if has_event_hours else "events"
    )

    if has_generation_hours:
        for row in generation_rows:
            date_val = _parse_date(row.get("dt"))
            if not date_val:
                continue
            site_key = _weather_site_key(row.get("weather_site"))
            weather = _norm(row.get("weather"))
            if not weather:
                site_weather = weather_by_site_date.get((site_key, date_val), {})
                if site_weather:
                    weather = max(site_weather, key=site_weather.get)
                else:
                    date_weather = weather_by_date.get(date_val, {})
                    if len(date_weather) == 1:
                        weather = next(iter(date_weather))
            weather_sum[weather or "Unknown"] += _to_hours(row.get("gen"))
    else:
        for row in breakdown_rows:
            weather = _norm(row.get("weather"))
            if not weather:
                continue
            weather_sum[weather] += (
                _to_hours(row.get("event_duration"))
                if has_event_hours
                else 1
            )

    breakdown_source_rows = breakdown_rows or generation_rows
    for row in breakdown_source_rows:
        date_val = _parse_date(row.get("dt"))
        if not date_val:
            continue
        s_name = str(row.get("site") or row.get("weather_site") or "Unknown").strip() or "Unknown"
        l_name = str(row.get("loc_name") or row.get("weather_site") or s_name).strip() or s_name

        breakdown = _norm(row.get("breakdown"))
        if breakdown:
            breakdown_count[breakdown] += 1

        raw_category_hours = {
            category: _to_hours(row.get(category))
            for category in ("gf", "fm", "s", "u")
        }
        row_dt = 0.0
        if any(hours > 0 for hours in raw_category_hours.values()):
            gf_total += raw_category_hours["gf"]
            fm_total += raw_category_hours["fm"]
            s_total += raw_category_hours["s"]
            u_total += raw_category_hours["u"]
            row_dt = sum(raw_category_hours.values())
        else:
            category_source = str(row.get("event_category_source") or "").upper()
            category = str(row.get("event_category") or "").upper()
            duration = _to_hours(row.get("event_duration"))
            if category_source == "GF":
                gf_total += duration
                row_dt = duration
            elif category_source == "FM":
                fm_total += duration
                row_dt = duration
            elif category_source == "S" or category == "SCHEDULED":
                s_total += duration
                row_dt = duration
            elif category_source == "U" or category in {
                "UNSCHEDULED",
                "FORCED_MAJOR",
            }:
                u_total += duration
                row_dt = duration
            elif category == "EXTERNAL_FORCE_MAJEURE":
                fm_total += duration
                row_dt = duration

        site_dt_totals[s_name] += row_dt
        loc_dt_totals[l_name]["site"] = s_name
        loc_dt_totals[l_name]["dt"] += row_dt

    site_summary = sorted(
        [{"site": k, "downtime_hrs": round(v, 2)} for k, v in site_dt_totals.items()],
        key=lambda x: x["downtime_hrs"], reverse=True
    )
    location_summary = sorted(
        [{"location": k, "site": v["site"], "downtime_hrs": round(v["dt"], 2)} for k, v in loc_dt_totals.items()],
        key=lambda x: x["downtime_hrs"], reverse=True
    )

    weather_list = sorted(
        [{"label": k, "value": round(v, 2)} for k, v in weather_sum.items()],
        key=lambda x: x["value"], reverse=True
    )[:15]

    breakdown_list = sorted(
        [{"label": k, "count": v} for k, v in breakdown_count.items()],
        key=lambda x: x["count"], reverse=True
    )[:15]

    return JsonResponse({
        "sites": sorted(all_sites),
        "weather_data": weather_list,
        "weather_metric": weather_metric,
        "breakdown_data": breakdown_list,
        "site_summary": site_summary,
        "location_summary": location_summary,
        "years": sorted(all_years),
        "months": sorted(all_months),
        "kpis": {
            "gf": round(gf_total, 2),
            "fm": round(fm_total, 2),
            "s":  round(s_total, 2),
            "u":  round(u_total, 2),
        }
    })


@login_required
def solar_brekdown_genration_whether_dashboard(request):
    f_ctx = get_solar_filter_context(request.user, request)
    return render(request, "solar_brekdown_genration_whether_dashboard.html", f_ctx)


@login_required
def api_brekdown_genration_whether_dashboard(request):
    data = get_solar_breakdown_generation_weather_data(
        request.user,
        year=request.GET.get("year"),
        month=request.GET.get("month"),
        day=request.GET.get("day"),
        **_solar_api_filters(request),
    )
    return JsonResponse(data)


@login_required
def solar_generation_by_day(request):
    f_ctx = get_solar_filter_context(request.user, request)
    context = get_solar_generation_by_day_dropdowns(request.user)
    return render(request, "solar_generation_by_day.html", {**context, **f_ctx})


@login_required
def api_generation_by_day(request):
    data = get_solar_generation_by_day_data(
        request.user,
        year=request.GET.get("year"),
        month=request.GET.get("month"),
        day=request.GET.get("day"),
        forecast_days=int(request.GET.get("forecast_days") or 10),
        **_solar_api_filters(request),
    )
    return JsonResponse(data, safe=True)


@login_required
def solar_trend_analysis(request):
    f_ctx = get_solar_filter_context(request.user, request)
    return render(request, "solar_trend_analysis.html", f_ctx)


@login_required
def api_trend_analysis(request):
    data = get_solar_trend_analysis_data(
        request.user,
        year=request.GET.get("year"),
        month=request.GET.get("month"),
        day=request.GET.get("day"),
        **_solar_api_filters(request),
    )
    return JsonResponse(data)


@login_required
def solar_summary_dashboard(request):
    f_ctx = get_solar_filter_context(request.user, request)
    return render(request, "solar_summary_dashboard.html", f_ctx)


@login_required
def api_solar_summary_dashboard(request):
    data = get_solar_summary_dashboard_data(
        request.user,
        year=request.GET.get("year"),
        quarter=request.GET.get("quarter"),
        month=request.GET.get("month"),
        **_solar_api_filters(request),
    )
    return JsonResponse(data)


@login_required
def solar_generation_report(request):
    f_ctx = get_solar_filter_context(request.user, request)
    return render(request, "solar_generation_report.html", f_ctx)


@login_required
def api_generation_report(request):
    data = get_solar_generation_report_data(
        request.user,
        year=request.GET.get("year"),
        quarter=request.GET.get("quarter"),
        month=request.GET.get("month"),
        day=request.GET.get("day"),
        **_solar_api_filters(request),
    )
    return JsonResponse(data)


@login_required
def solar_overall_breakdown_analysis(request):
    request.session["selected_energy_type"] = "solar"
    f_ctx = get_solar_filter_context(request.user, request)
    return render(request, "solar_overall_breakdown_analysis.html", {
        "days": range(1, 32),
        **f_ctx,
    })


@login_required
def api_overall_breakdown_analysis(request):
    year_filter = request.GET.get("year")
    quarter = request.GET.get("quarter")
    month_filter = request.GET.get("month")   # ✅ Month
    day_filter = request.GET.get("day")

    qmap = {
        "Q1": [1, 2, 3],
        "Q2": [4, 5, 6],
        "Q3": [7, 8, 9],
        "Q4": [10, 11, 12]
    }
    allowed_months = qmap.get(quarter)

    username = request.user.username.lower()

    # ---- discover ONLY this user's solar tables ----
    with connection.cursor() as cursor:
        cursor.execute("SHOW TABLES;")
        tables = [r[0] for r in cursor.fetchall()]

    solar_tables = [
        t for t in tables
        if t.lower().startswith(username + "_")
        and (
            t.lower().endswith("_solar")
            or t.lower().endswith("_solar_breakdowndata")
        )
    ]
    breakdown_tables = [
        table for table in solar_tables
        if table.lower().endswith("_solar_breakdowndata")
    ]
    breakdown_sources = breakdown_tables or solar_tables
    weather_sources = solar_tables

    # ---- accumulators (HOURS) ----
    gf_total = fm_total = s_total = u_total = 0.0
    breakdown_counter = defaultdict(int)
    weather_counter = defaultdict(int)
    weather_seen = set()
    years_set = set()
    ob_site_dt = defaultdict(float)
    ob_loc_dt = defaultdict(lambda: {"site": "", "dt": 0.0})

    # ---- process each user's solar table ----
    for table in solar_tables:
        is_breakdown_source = table in breakdown_sources
        is_weather_source = table in weather_sources
        with connection.cursor() as cursor:
            cursor.execute(f"SHOW COLUMNS FROM `{table}`;")
            cols = [c[0] for c in cursor.fetchall()]
        col_map = {c.lower(): c for c in cols}

        date_col = _pick(
            col_map, "date", "reading_date", "generation_date", "gen_date",
            "event_date",
        )
        gf_col = _pick(
            col_map, "gf", "gf_hrs", "gf_hours", "grid_failure",
            "grid_failure_hrs", "grid_failure_hours",
        )
        fm_col = _pick(
            col_map, "fm", "fm_hrs", "fm_hours", "forced_major",
            "forced_major_hrs", "force_majeure",
        )
        s_col = _pick(
            col_map, "s", "s_hrs", "s_hours", "scheduled",
            "scheduled_hrs", "scheduled_hours",
        )
        u_col = _pick(
            col_map, "u", "u_hrs", "u_hours", "unscheduled",
            "unscheduled_hrs", "unscheduled_hours",
        )

        weather_col = _pick(
            col_map, "weather condition", "weather_condition", "weather",
        )
        site_col = _pick(
            col_map, "parent_site", "location", "site", "site_name", "loc_no",
        )
        parent_site_col = _pick(
            col_map, "site", "site_name", "sitename", "parent_site", "location", "loc_no",
        )
        loc_col = _pick(
            col_map, "loc_no", "location", "solar_location_no", "site", "site_name", "parent_site",
        )
        bd_col = _pick(
            col_map, "breakdown details", "breakdown_details",
            "breakdown_remarks", "unnamed_19",
        )
        event_category_col = _pick(col_map, "event_category")
        event_category_source_col = _pick(col_map, "event_category_source")
        mapped_category_cols = {
            "gf": _pick(col_map, "event_category_gf"),
            "fm": _pick(col_map, "event_category_fm"),
            "s": _pick(col_map, "event_category_s"),
            "u": _pick(col_map, "event_category_u"),
        }
        duration_cols = [
            column
            for column in (
                _pick(col_map, "capacity_weighted_hrs"),
                _pick(col_map, "duration_hrs"),
                _pick(col_map, "actual_equipment_hrs"),
            )
            if column
        ]
        duration_sql = (
            "COALESCE("
            + ", ".join(f"NULLIF(`{column}`, 0)" for column in duration_cols)
            + ", 0)"
            if duration_cols
            else "NULL"
        )

        if not date_col:
            continue

        where = []
        params = []

        if year_filter:
            where.append(f"YEAR(`{date_col}`) = %s")
            params.append(int(year_filter))

        if month_filter:
            where.append(f"MONTH(`{date_col}`) = %s")
            params.append(int(month_filter))

        if day_filter:
            where.append(f"DAY(`{date_col}`) = %s")
            params.append(int(day_filter))

        where_sql = "WHERE " + " AND ".join(where) if where else ""

        select_cols = [
            f"`{date_col}` AS dt",
        ]
        if parent_site_col:
            select_cols.append(f"`{parent_site_col}` AS scope_site")
        if loc_col:
            select_cols.append(f"`{loc_col}` AS scope_loc")

        if is_breakdown_source:
            if gf_col:
                select_cols.append(f"`{gf_col}` AS gf")
            if fm_col:
                select_cols.append(f"`{fm_col}` AS fm")
            if s_col:
                select_cols.append(f"`{s_col}` AS s")
            if u_col:
                select_cols.append(f"`{u_col}` AS u")
            if bd_col:
                select_cols.append(f"`{bd_col}` AS bd")
            if event_category_col:
                select_cols.append(f"`{event_category_col}` AS event_category")
            if event_category_source_col:
                select_cols.append(
                    f"`{event_category_source_col}` AS event_category_source"
                )
            for category, column in mapped_category_cols.items():
                if column:
                    select_cols.append(f"`{column}` AS category_{category}")
            if duration_cols:
                select_cols.append(f"{duration_sql} AS event_duration")
        if weather_col and is_weather_source:
            select_cols.append(f"`{weather_col}` AS weather")
            if site_col:
                select_cols.append(f"`{site_col}` AS weather_site")

        query = f"""
            SELECT {", ".join(select_cols)}
            FROM `{table}`
            {where_sql}
        """

        with connection.cursor() as cursor:
            cursor.execute(query, params)
            rows = cursor.fetchall()
            desc = [d[0].lower() for d in cursor.description]

        for r in rows:
            row = dict(zip(desc, r))

            dt = _parse_date(row.get("dt"))
            if not dt:
                continue

            # ✅ Quarter logic
            if allowed_months and dt.month not in allowed_months:
                continue

            years_set.add(dt.year)

            if is_weather_source and row.get("weather"):
                w = str(row["weather"]).strip().lower()
                w = " ".join(w.split())
                site_key = (
                    _weather_site_key(row.get("weather_site"))
                    or table.lower().replace("_breakdowndata", "")
                )
                weather_record_key = (site_key, dt, w)
                if weather_record_key not in weather_seen:
                    weather_seen.add(weather_record_key)
                    weather_counter[w] += 1

            if is_breakdown_source:
                s_val = str(row.get("scope_site") or row.get("weather_site") or "Unknown").strip() or "Unknown"
                l_val = str(row.get("scope_loc") or row.get("weather_site") or s_val).strip() or s_val
                row_dt = 0.0
                category_source = str(
                    row.get("event_category_source") or ""
                ).strip().upper()
                category = str(row.get("event_category") or "").strip().upper()
                duration = _to_hours(row.get("event_duration"))
                if category_source in {"GF", "FM", "S", "U"} and duration > 0:
                    if category_source == "GF":
                        gf_total += duration
                    elif category_source == "FM":
                        fm_total += duration
                    elif category_source == "S":
                        s_total += duration
                    else:
                        u_total += duration
                    row_dt = duration
                else:
                    raw_category_hours = {
                        "gf": _to_hours(row.get("gf")),
                        "fm": _to_hours(row.get("fm")),
                        "s": _to_hours(row.get("s")),
                        "u": _to_hours(row.get("u")),
                    }
                    mapped_category_hours = {
                        category_key: _to_hours(row.get(f"category_{category_key}"))
                        for category_key in mapped_category_cols
                    }
                    if any(hours > 0 for hours in raw_category_hours.values()):
                        gf_total += raw_category_hours["gf"]
                        fm_total += raw_category_hours["fm"]
                        s_total += raw_category_hours["s"]
                        u_total += raw_category_hours["u"]
                        row_dt = sum(raw_category_hours.values())
                    elif any(
                        hours > 0 for hours in mapped_category_hours.values()
                    ):
                        gf_total += mapped_category_hours["gf"]
                        fm_total += mapped_category_hours["fm"]
                        s_total += mapped_category_hours["s"]
                        u_total += mapped_category_hours["u"]
                        row_dt = sum(mapped_category_hours.values())
                    else:
                        if category_source == "GF":
                            gf_total += duration
                            row_dt = duration
                        elif category_source == "FM" or category in {
                            "EXTERNAL_FORCE_MAJEURE",
                            "FORCED_MAJOR",
                        }:
                            fm_total += duration
                            row_dt = duration
                        elif category_source == "S" or category == "SCHEDULED":
                            s_total += duration
                            row_dt = duration
                        elif category_source == "U" or category == "UNSCHEDULED":
                            u_total += duration
                            row_dt = duration

                ob_site_dt[s_val] += row_dt
                ob_loc_dt[l_val]["site"] = s_val
                ob_loc_dt[l_val]["dt"] += row_dt

                if row.get("bd"):
                    b = str(row["bd"]).strip().lower()
                    b = " ".join(b.split())
                    breakdown_counter[b] += 1

    ob_site_summary = sorted(
        [{"site": k, "breakdown_hrs": round(v, 2)} for k, v in ob_site_dt.items()],
        key=lambda x: x["breakdown_hrs"], reverse=True
    )
    ob_loc_summary = sorted(
        [{"location": k, "site": v["site"], "breakdown_hrs": round(v["dt"], 2)} for k, v in ob_loc_dt.items()],
        key=lambda x: x["breakdown_hrs"], reverse=True
    )

    # ================= KPI =================
    breakdown_hours = gf_total + fm_total + s_total + u_total

    grid_failure_share_percentage = (
        round(gf_total / breakdown_hours * 100, 2)
        if breakdown_hours
        else 0
    )

    return JsonResponse({
        "status": "ok",
        "kpis": {
            "grid_failure_share_percentage": grid_failure_share_percentage,
            "gt_breakdown_percentage": grid_failure_share_percentage,
            "total_breakdown_hours": round(breakdown_hours, 2),
            "generation_hours_total": 0.0,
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
        "site_summary": ob_site_summary,
        "location_summary": ob_loc_summary,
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
    })


@login_required
def solar_grid_and_plant(request):
    f_ctx = get_solar_filter_context(request.user, request)
    return render(request, "solar_grid_availability.html", {
        "page_mode": "combined",
        "page_title": "Grid & Plant Availability (Combined View)",
        "page_subtitle": "Combined monthly Plant Availability % vs Grid OK % trajectory across solar sites",
        **f_ctx,
    })


@login_required
def solar_plant_availability(request):
    f_ctx = get_solar_filter_context(request.user, request)
    return render(request, "solar_grid_availability.html", {
        "page_mode": "plant",
        "page_title": "Plant Availability Average",
        "page_subtitle": "Site-wise and monthly Plant Availability % performance monitoring",
        **f_ctx,
    })


@login_required
def solar_grid_availability(request):
    f_ctx = get_solar_filter_context(request.user, request)
    return render(request, "solar_grid_availability.html", {
        "page_mode": "grid",
        "page_title": "Grid Availability (Grid OK %)",
        "page_subtitle": "Utility grid uptime % and feeder stability analytics across solar plants",
        **f_ctx,
    })


@login_required
def api_solar_grid_availability(request):
    data = get_solar_grid_availability_data(
        request.user,
        year=request.GET.get("year"),
        month=request.GET.get("month"),
        day=request.GET.get("day"),
        **_solar_api_filters(request),
    )
    return JsonResponse(data)
