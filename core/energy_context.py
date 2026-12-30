"""Shared Solar vs Wind workspace context helpers."""


def resolve_energy_context(request, default: str = "wind") -> str:
    """
    Determine whether the current request belongs to the Solar or Wind workspace.
    Priority: explicit ?energy= param -> URL path -> session -> HTTP_REFERER -> default.
    """
    explicit = ""
    if hasattr(request, "GET"):
        explicit = (request.GET.get("energy") or "").strip().lower()
    if not explicit and getattr(request, "method", "") == "POST" and hasattr(request, "POST"):
        explicit = (request.POST.get("energy") or "").strip().lower()

    if explicit in ("solar", "wind"):
        if hasattr(request, "session") and request.session.get("active_energy") != explicit:
            request.session["active_energy"] = explicit
        return explicit

    path = (getattr(request, "path", "") or "").lower()
    if path.startswith("/solar"):
        if hasattr(request, "session") and request.session.get("active_energy") != "solar":
            request.session["active_energy"] = "solar"
        return "solar"
    if path.startswith("/customer/wind") or path in ("/", "/core/", "/wind/"):
        if hasattr(request, "session") and request.session.get("active_energy") != "wind":
            request.session["active_energy"] = "wind"
        return "wind"

    if hasattr(request, "session") and request.session.get("active_energy") in ("solar", "wind"):
        return request.session["active_energy"]

    referer = (request.META.get("HTTP_REFERER") or "").lower() if hasattr(request, "META") else ""
    if "/solar" in referer:
        return "solar"

    return default if default in ("solar", "wind") else "wind"


def get_base_template(energy: str) -> str:
    return "basesolar.html" if energy == "solar" else "basewind.html"
