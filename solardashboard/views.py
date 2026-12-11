from django.contrib.auth.decorators import login_required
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
)


def _solar_api_filters(request) -> dict:
    f_ctx = get_solar_filter_context(request.user, request)
    return solar_filter_kwargs_from_context(f_ctx)


@login_required
def solar_dashboard(request):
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


@login_required
def solar_weather_breakdown_dashboard(request):
    f_ctx = get_solar_filter_context(request.user, request)
    return render(request, "solar_weather_breakdown_dashboard.html", f_ctx)


@login_required
def api_weather_breakdown(request):
    data = get_solar_weather_breakdown_data(
        request.user,
        year=request.GET.get("year"),
        month=request.GET.get("month"),
        day=request.GET.get("day"),
        **_solar_api_filters(request),
    )
    return JsonResponse(data)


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
    f_ctx = get_solar_filter_context(request.user, request)
    return render(request, "solar_overall_breakdown_analysis.html", {
        "days": range(1, 32),
        **f_ctx,
    })


@login_required
def api_overall_breakdown_analysis(request):
    data = get_solar_overall_breakdown_data(
        request.user,
        year=request.GET.get("year"),
        quarter=request.GET.get("quarter"),
        month=request.GET.get("month"),
        day=request.GET.get("day"),
        **_solar_api_filters(request),
    )
    return JsonResponse(data)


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
