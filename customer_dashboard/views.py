import csv

from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.db import connection
from django.urls import reverse
from core.energy_context import get_base_template, resolve_energy_context

@login_required
def wind_dashboard(request):
    request.session["selected_energy_type"] = "wind"
    from customer_dashboard.data_service import get_wind_dashboard_data, get_filter_context
    f_ctx = get_filter_context(request.user, request)
    data = get_wind_dashboard_data(
        request.user,
        date_from=f_ctx["date_from"],
        date_to=f_ctx["date_to"],
        providers=f_ctx["selected_providers"],
        customers=f_ctx["selected_customers"],
        sites=f_ctx["selected_sites"],
        states=f_ctx["selected_states"],
        wtgs=f_ctx["selected_wtgs"],
    )
    return render(request, 'wind_dashboard.html', {**data, **f_ctx})

from django.shortcuts import render
from django.db import connection
from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.db import connection
from django.urls import reverse
from core.energy_context import get_base_template, resolve_energy_context
from django.db.utils import ProgrammingError

from django.shortcuts import render
from django.db import connection
from django.contrib.auth.decorators import login_required
from django.db.utils import ProgrammingError

@login_required
def wind_summary1(request):
    import json
    from customer_dashboard.data_service import get_installation_summary_data
    inst_data = get_installation_summary_data(request.user)

    # Regional Capacity Raw
    capacity_by_state_raw = [("Maharashtra", 30.0, 20), ("Kerala", 16.0, 8), ("Gujarat", 6.3, 3)]
    total_capacity = sum(c[1] for c in capacity_by_state_raw)  # 52.3 MW
    total_wtgs = sum(c[2] for c in capacity_by_state_raw)      # 31 WTGs

    capacity_by_state = []
    for state, cap, wtgs in capacity_by_state_raw:
        pct = round((cap / total_capacity) * 100, 1) if total_capacity else 0
        capacity_by_state.append({
            "state": state,
            "capacity_mw": f"{cap:.1f} MW",
            "capacity_val": cap,
            "wtg_count": wtgs,
            "pct": pct
        })

    # Land Type
    land_type_raw = [("Maharashtra", "Revenue", 20), ("Kerala", "Private", 8), ("Gujarat", "Private", 3)]
    land_type_by_state = []
    for state, land, count in land_type_raw:
        pct = round((count / total_wtgs) * 100, 1) if total_wtgs else 0
        land_type_by_state.append({
            "state": state,
            "land": land,
            "count": count,
            "pct": pct
        })

    # WTG Generation list formatted cleanly
    raw_wtgs = inst_data.get("wtg_locations", [])
    wtg_generation = []
    wtg_chart_labels = []
    wtg_chart_values = []

    total_est_gen = 0.0
    for idx, w in enumerate(raw_wtgs):
        loc = str(w[0])
        try:
            val = float(w[1])
        except (ValueError, TypeError):
            val = 0.0
        total_est_gen += val
        wtg_generation.append({
            "rank": idx + 1,
            "location": loc,
            "avg_gen_raw": val,
            "avg_gen": f"{val:,.1f}",
            "avg_gen_int": f"{int(round(val)):,}"
        })
        if len(wtg_chart_labels) < 10:
            wtg_chart_labels.append(loc)
            wtg_chart_values.append(round(val, 1))

    avg_gen_per_wtg = round(total_est_gen / len(raw_wtgs), 1) if raw_wtgs else 0.0

    # Power Sale details
    power_sale = [
        {
            "detail": "SECI Offtake (ISTS Central Grid)",
            "state": "Maharashtra",
            "capacity": "30.0 MW",
            "category": "Central Sovereign Utility",
            "counterparty": "Solar Energy Corporation of India",
            "tenure": "25 Years PPA",
            "badge_class": "bg-success-subtle text-success border border-success-subtle"
        },
        {
            "detail": "Private Commercial PPA",
            "state": "Kerala",
            "capacity": "16.0 MW",
            "category": "Bilateral Commercial / Industrial",
            "counterparty": "High-Tension Captive Offtakers",
            "tenure": "15 Years Bilateral",
            "badge_class": "bg-primary-subtle text-primary border border-primary-subtle"
        },
        {
            "detail": "State Grid Discom Offtake",
            "state": "Gujarat",
            "capacity": "6.3 MW",
            "category": "State Utility (GETCO / GUVNL)",
            "counterparty": "Gujarat Urja Vikas Nigam Ltd",
            "tenure": "25 Years Tariff PPA",
            "badge_class": "bg-warning-subtle text-warning border border-warning-subtle"
        },
    ]

    oem_breakup = inst_data.get("oem_breakup", [])

    # Legacy fallback dictionary
    legacy_data = {
        "capacity_by_state": [("Kerala", "16.0 MW"), ("Maharashtra", "30.0 MW"), ("Gujarat", "6.3 MW")],
        "land_type_by_state": [("Kerala", "Private", 8), ("Maharashtra", "Revenue", 20), ("Gujarat", "Private", 3)],
        "wtg_generation": raw_wtgs,
        "power_sale": [("Private PPA", "Kerala"), ("SECI", "Maharashtra"), ("State Grid", "Gujarat")],
    }

    context = {
        "data": legacy_data,
        "capacity_by_state": capacity_by_state,
        "land_type_by_state": land_type_by_state,
        "wtg_generation": wtg_generation,
        "power_sale": power_sale,
        "oem_breakup": oem_breakup,
        "total_capacity": round(total_capacity, 1),
        "total_wtgs": total_wtgs,
        "total_est_gen": round(total_est_gen, 1),
        "total_est_gen_display": f"{int(round(total_est_gen)):,}",
        "avg_gen_per_wtg": f"{avg_gen_per_wtg:,.1f}",
        "state_count": len(capacity_by_state_raw),
        "capacity_labels_json": json.dumps([c["state"] for c in capacity_by_state]),
        "capacity_values_json": json.dumps([c["capacity_val"] for c in capacity_by_state]),
        "wtg_chart_labels_json": json.dumps(wtg_chart_labels),
        "wtg_chart_values_json": json.dumps(wtg_chart_values),
        "table_exists": True,
        "table_name": "installation_summary_wind"
    }
    return render(request, "wind_summary1.html", context)

@login_required
def wind_installation_summary2(request):
    import json
    from customer_dashboard.data_service import get_installation_summary_data
    inst_data = get_installation_summary_data(request.user)

    raw_json = json.loads(inst_data.get("data", "{}")) if isinstance(inst_data.get("data"), str) else inst_data.get("data", {})
    ps_labels = raw_json.get("power_sale_labels", ["Captive / PPA", "State Grid", "Third Party"])
    ps_counts = raw_json.get("power_sale_counts", [18, 10, 3])
    land_labels = raw_json.get("land_labels", ["Private Land", "Revenue Land", "Forest Land"])
    land_counts = raw_json.get("land_counts", [20, 8, 3])

    total_wtgs = sum(ps_counts) if ps_counts else 31

    # Offtake rows with percentages
    power_sale_rows = []
    for label, count in zip(ps_labels, ps_counts):
        pct = round((count / total_wtgs) * 100, 1) if total_wtgs else 0
        power_sale_rows.append({
            "label": label,
            "count": count,
            "pct": pct
        })

    # Land rows with percentages
    total_land = sum(land_counts) if land_counts else total_wtgs
    land_rows = []
    for label, count in zip(land_labels, land_counts):
        pct = round((count / total_land) * 100, 1) if total_land else 0
        land_rows.append({
            "label": label,
            "count": count,
            "pct": pct
        })

    # WTG Locations formatted
    raw_wtgs = inst_data.get("wtg_locations", [])
    max_gen = max([w[1] for w in raw_wtgs], default=1.0)
    wtg_locations_formatted = []
    for idx, w in enumerate(raw_wtgs, 1):
        loc_name = str(w[0])
        gen_val = float(w[1]) if w[1] else 0.0
        pct = round((gen_val / max_gen) * 100, 1) if max_gen else 0
        wtg_locations_formatted.append({
            "rank": idx,
            "loc": loc_name,
            "gen_val": round(gen_val, 2),
            "gen_display": f"{gen_val:,.2f}",
            "pct": pct
        })

    # OEM Breakup formatted
    raw_oems = inst_data.get("oem_breakup", [])
    total_oem_wtgs = sum(r[3] for r in raw_oems) if raw_oems else total_wtgs
    total_cap = 0.0
    oem_breakup_formatted = []
    for r in raw_oems:
        try:
            val = float(str(r[0]).replace("MW", "").strip())
            total_cap += val * int(r[3])
        except Exception:
            pass
        cnt = r[3]
        pct = round((cnt / total_oem_wtgs) * 100, 1) if total_oem_wtgs else 0
        oem_breakup_formatted.append({
            "capacity": str(r[0]),
            "firm": str(r[1]),
            "make": str(r[2]),
            "count": cnt,
            "pct": pct
        })
    if not total_cap:
        total_cap = 52.3

    context = {
        **inst_data,
        "total_wtgs": total_wtgs,
        "total_capacity": round(total_cap, 1),
        "power_sale_labels_json": json.dumps(ps_labels),
        "power_sale_counts_json": json.dumps(ps_counts),
        "land_labels_json": json.dumps(land_labels),
        "land_counts_json": json.dumps(land_counts),
        "power_sale_rows": power_sale_rows,
        "land_rows": land_rows,
        "wtg_locations_formatted": wtg_locations_formatted,
        "oem_breakup_formatted": oem_breakup_formatted,
        "dominant_offtake": power_sale_rows[0]["label"] if power_sale_rows else "Captive / PPA",
        "dominant_offtake_count": power_sale_rows[0]["count"] if power_sale_rows else 18,
        "dominant_offtake_pct": power_sale_rows[0]["pct"] if power_sale_rows else 58.1,
        "dominant_land": land_rows[0]["label"] if land_rows else "Private Land",
        "dominant_land_count": land_rows[0]["count"] if land_rows else 20,
        "dominant_land_pct": land_rows[0]["pct"] if land_rows else 64.5,
    }
    return render(request, "wind_installation_summary2.html", context)

from django.shortcuts import render
from django.db import connection
from django.contrib.auth.decorators import login_required
import json
from django.shortcuts import render
from django.db import connection
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from accounts.models import Provider, EnergyType

import json
from django.shortcuts import render
from django.db import connection
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
import json
from collections import defaultdict
from django.http import HttpResponse
from django.shortcuts import render
from django.db import connection
from django.contrib.auth.decorators import login_required
import re
import json
from collections import defaultdict
from django.http import HttpResponse
from django.db import connection
from django.contrib.auth.decorators import login_required

import json
import re
from collections import defaultdict
from django.shortcuts import render
from django.db import connection
from django.contrib.auth.decorators import login_required


import json
import re
from collections import defaultdict
from django.shortcuts import render
from django.db import connection
from django.contrib.auth.decorators import login_required


def normalize(col):
    """Normalize column name for comparison"""
    return re.sub(r'[^a-z0-9]+', '_', col.lower()).strip('_')


def _pick(col_map, *candidates):
    """Match candidate names against actual columns (case/space/dot insensitive)."""
    for cand in candidates:
        cand_norm = normalize(cand)
        for k, v in col_map.items():
            if normalize(k) == cand_norm:
                return v
    return None


import json
import re
from collections import defaultdict
from django.shortcuts import render
from django.db import connection
from django.contrib.auth.decorators import login_required


def normalize(col):
    """Normalize column name for comparison"""
    return re.sub(r'[^a-z0-9]+', '_', col.lower()).strip('_')


def _pick(col_map, *candidates):
    """Match candidate names against actual columns (case/space/dot insensitive)."""
    for cand in candidates:
        cand_norm = normalize(cand)
        for k, v in col_map.items():
            if normalize(k) == cand_norm:
                return v
    return None


@login_required
def wind_generation_kwh(request):
    from customer_dashboard.data_service import get_generation_kwh_data, get_filter_context
    f_ctx = get_filter_context(request.user, request)
    data = get_generation_kwh_data(
        request.user,
        date_from=f_ctx["date_from"],
        date_to=f_ctx["date_to"],
        providers=f_ctx["selected_providers"],
        customers=f_ctx["selected_customers"],
        sites=f_ctx["selected_sites"],
        states=f_ctx["selected_states"],
        wtgs=f_ctx["selected_wtgs"],
    )
    context = {
        **data,
        **f_ctx,
        "no_data": data["wtg_count"] == 0,
        "no_data_msg": "No wind generation data found for the selected filters." if data["wtg_count"] == 0 else "",
    }
    return render(request, "wind_generation_kwh.html", context)

from collections import defaultdict
from datetime import datetime, date  # ✅ keep original classes
from django.shortcuts import render
from django.db import connection
from django.contrib.auth.decorators import login_required
import json

def _pick(col_map, *candidates):
    """Return actual-cased column name if it matches any candidate"""
    for c in candidates:
        lc = c.lower()
        if lc in col_map:
            return col_map[lc]
    return None

def parse_date_like(v):
    """Parse date/datetime strings or objects into date object (SAFE)"""
    # ✅ DO NOT overwrite 'date' or 'datetime'
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    if v is None:
        return None

    s = str(v).strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%d-%b-%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except:
            continue
    return None  # ✅ return None if no format matches






def parse_hours(val):
    """Convert numeric or hh:mm:ss style strings to float hours"""
    if val is None:
        return 0.0
    if isinstance(val, (int, float)):
        return float(val)

    s = str(val).strip()
    if " " in s:
        parts = s.split(" ")
        try:
            days = int(parts[0])
        except:
            days = 0
        hms = parts[1] if len(parts) > 1 else "0:0:0"
    else:
        days = 0
        hms = s

    try:
        hms_parts = [int(p) for p in hms.split(":")]
    except:
        hms_parts = [0, 0, 0]

    hours = days * 24 + hms_parts[0] + hms_parts[1] / 60 + hms_parts[2] / 3600
    return hours

def parse_hours(val):
    """Convert numeric or hh:mm:ss style strings to float hours"""
    if val is None:
        return 0.0
    if isinstance(val, (int, float)):
        return float(val)

    s = str(val).strip()
    if " " in s:
        parts = s.split(" ")
        try:
            days = int(parts[0])
        except:
            days = 0
        hms = parts[1] if len(parts) > 1 else "0:0:0"
    else:
        days = 0
        hms = s

    try:
        hh, mm, ss = map(int, hms.split(":"))
    except:
        hh, mm, ss = 0, 0, 0

    return days * 24 + hh + mm / 60 + ss / 3600


def parse_date_like(val):
    """Parse DB date formats safely"""
    if isinstance(val, date):
        return val
    try:
        return datetime.strptime(str(val), "%Y-%m-%d").date()
    except:
        try:
            return datetime.strptime(str(val), "%d-%m-%Y").date()
        except:
            return None


@login_required
def wind_generation_hours(request):
    from customer_dashboard.data_service import get_generation_hours_data, get_filter_context
    f_ctx = get_filter_context(request.user, request)
    data = get_generation_hours_data(
        request.user,
        date_from=f_ctx["date_from"],
        date_to=f_ctx["date_to"],
        providers=f_ctx["selected_providers"],
        customers=f_ctx["selected_customers"],
        sites=f_ctx["selected_sites"],
        states=f_ctx["selected_states"],
        wtgs=f_ctx["selected_wtgs"],
    )
    return render(request, "wind_genration_hovers.html", {**data, **f_ctx})









from collections import defaultdict
from django.http import HttpResponse
from django.shortcuts import render
from django.db import connection
from django.contrib.auth.decorators import login_required
import json
from collections import defaultdict
from django.http import HttpResponse
from django.shortcuts import render
from django.db import connection
from django.contrib.auth.decorators import login_required


def _pick(col_map, *candidates):
    """Return actual-cased column name if it matches any of the candidates"""
    for c in candidates:
        lc = c.lower()
        if lc in col_map:
            return col_map[lc]
    return None


@login_required
def wind_avg_genration(request):
    from customer_dashboard.data_service import get_avg_generation_data, get_filter_context
    f_ctx = get_filter_context(request.user, request)
    data = get_avg_generation_data(
        request.user,
        date_from=f_ctx["date_from"],
        date_to=f_ctx["date_to"],
        providers=f_ctx["selected_providers"],
        customers=f_ctx["selected_customers"],
        sites=f_ctx["selected_sites"],
        states=f_ctx["selected_states"],
        wtgs=f_ctx["selected_wtgs"],
    )
    return render(request, "wind_avg_genration.html", {**data, **f_ctx})



from collections import defaultdict
from datetime import datetime, date
from django.http import HttpResponse
from django.shortcuts import render
from django.db import connection
from django.contrib.auth.decorators import login_required
import json

from collections import defaultdict
from datetime import datetime, date, timedelta
from django.shortcuts import render
from django.db import connection
from django.contrib.auth.decorators import login_required
import json


def _pick(col_map, *candidates):
    def normalize(name):
        return (
            name.lower()
            .replace(".", "")
            .replace("%", "")
            .replace(" ", "")
            .replace("_", "")
            .strip()
        )
    for c in candidates:
        norm_c = normalize(c)
        for actual in col_map:
            if normalize(actual) == norm_c:
                return col_map[actual]
    return None


def parse_date_like(v):
    if isinstance(v, date):
        return v
    if isinstance(v, datetime):
        return v.date()

    formats = ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d-%b-%Y", "%d.%m.%Y")
    for fmt in formats:
        try:
            return datetime.strptime(str(v).strip(), fmt).date()
        except:
            continue

    try:
        parts = str(v).replace("/", "-").replace(".", "-").split("-")
        if len(parts) == 3:
            if len(parts[0]) == 4:
                return date(int(parts[0]), int(parts[1]), int(parts[2]))
            else:
                return date(int(parts[2]), int(parts[1]), int(parts[0]))
    except:
        pass

    return None


def to_hours(value):
    try:
        val = float(value)
        if 0 <= val <= 24:
            return val
        if 24 < val <= 1440:
            return val / 60.0
    except:
        return 0.0
    return 0.0


@login_required
def wind_Grid_Availability_and_Machine(request):
    from customer_dashboard.data_service import get_grid_and_machine_data, get_filter_context
    f_ctx = get_filter_context(request.user, request)
    data = get_grid_and_machine_data(
        request.user,
        date_from=f_ctx["date_from"],
        date_to=f_ctx["date_to"],
        providers=f_ctx["selected_providers"],
        customers=f_ctx["selected_customers"],
        sites=f_ctx["selected_sites"],
        states=f_ctx["selected_states"],
        wtgs=f_ctx["selected_wtgs"],
    )
    return render(request, "wind_Grid_Availability_and_Machine.html", {**data, **f_ctx})

from collections import defaultdict
from datetime import datetime, date
from django.shortcuts import render
from django.db import connection
from django.contrib.auth.decorators import login_required
import json


def _pick(col_map, *candidates):
    """Find actual column name from possible variants with normalization."""
    def normalize(name):
        return (
            name.lower()
            .replace(".", "")
            .replace("%", "")
            .replace(" ", "")
            .replace("_", "")
            .strip()
        )
    for c in candidates:
        norm_c = normalize(c)
        for actual in col_map:
            if normalize(actual) == norm_c:
                return col_map[actual]
    return None


def parse_date_like(v):
    """Return a date object or None."""
    if v is None:
        return None
    if isinstance(v, date) and not isinstance(v, datetime):
        return v
    if isinstance(v, datetime):
        return v.date()
    formats = ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d-%b-%Y", "%d.%m.%Y", "%Y/%m/%d")
    s = str(v).strip()
    for fmt in formats:
        try:
            return datetime.strptime(s, fmt).date()
        except Exception:
            continue
    # try smart split (Y-M-D or D-M-Y)
    try:
        parts = s.replace("/", "-").replace(".", "-").split("-")
        if len(parts) == 3:
            if len(parts[0]) == 4:  # yyyy-mm-dd
                return datetime(int(parts[0]), int(parts[1]), int(parts[2])).date()
            else:  # dd-mm-yyyy
                return datetime(int(parts[2]), int(parts[1]), int(parts[0])).date()
    except Exception:
        pass
    return None


def parse_hours(value):
    """Convert Operating Hours into float hours. Accepts 'HH:MM:SS', numeric, etc."""
    if value is None or value == "":
        return 0.0
    try:
        if isinstance(value, (int, float)):
            return float(value)
        s = str(value).strip()
        # some spreadsheets show "00:00" or "24:00:00"
        parts = s.split(":")
        if len(parts) == 3:
            h, m, sec = parts
            return float(h) + float(m) / 60.0 + float(sec) / 3600.0
        elif len(parts) == 2:
            h, m = parts
            return float(h) + float(m) / 60.0
        else:
            # try direct float
            return float(s)
    except Exception:
        return 0.0


def safe_float(v):
    """Try to coerce value to float, return 0.0 on failure."""
    try:
        if v is None or v == "":
            return 0.0
        return float(v)
    except Exception:
        return 0.0


@login_required
def wind_drill_down(request):
    from customer_dashboard.data_service import get_drill_down_data, get_filter_context
    f_ctx = get_filter_context(request.user, request)
    selected_wtg = request.GET.get("wtg")
    if not selected_wtg and f_ctx["selected_wtgs"]:
        selected_wtg = f_ctx["selected_wtgs"][0]
    data = get_drill_down_data(
        request.user,
        selected_wtg=selected_wtg,
        date_from=f_ctx["date_from"],
        date_to=f_ctx["date_to"],
        providers=f_ctx["selected_providers"],
        customers=f_ctx["selected_customers"],
        sites=f_ctx["selected_sites"],
        states=f_ctx["selected_states"],
        wtgs=f_ctx["selected_wtgs"],
    )
    return render(request, "wind_drill_down.html", {**data, **f_ctx})


from collections import defaultdict
from datetime import datetime, date
from django.shortcuts import render
from django.db import connection
from django.contrib.auth.decorators import login_required
import json


def _pick(col_map, *candidates):
    """Return the actual column name if it matches any of the candidates"""
    for c in candidates:
        lc = c.lower()
        if lc in col_map:
            return col_map[lc]
    return None


def parse_date_like(v):
    """Parse various date formats to datetime.date"""
    if isinstance(v, datetime): 
        return v.date()
    if isinstance(v, date): 
        return v
    if v is None: 
        return None
    s = str(v).strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%d-%b-%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except:
            continue
    return None

from collections import defaultdict
from django.db import connection
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator, EmptyPage, PageNotAnInteger
from django.shortcuts import render
import json

@login_required
def wind_Avg_Machine_Availability(request):
    from customer_dashboard.data_service import get_machine_availability_data, get_filter_context
    f_ctx = get_filter_context(request.user, request)
    data = get_machine_availability_data(
        request.user,
        date_from=f_ctx["date_from"],
        date_to=f_ctx["date_to"],
        providers=f_ctx["selected_providers"],
        customers=f_ctx["selected_customers"],
        sites=f_ctx["selected_sites"],
        states=f_ctx["selected_states"],
        wtgs=f_ctx["selected_wtgs"],
    )
    return render(request, "wind_Avg_Machine_Availability.html", {**data, **f_ctx})



from django.shortcuts import render, redirect
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.files.storage import FileSystemStorage
from django.db import connection
from django.contrib.auth.models import User
from django.utils.timezone import now

import os
import re
import traceback
import pandas as pd
import numpy as np

import os, re, traceback
import pandas as pd
import numpy as np
from django.shortcuts import render, redirect
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.files.storage import FileSystemStorage
from django.db import connection
from django.contrib.auth.models import User
from django.utils.timezone import now



from django.shortcuts import render, redirect
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.files.storage import FileSystemStorage
from django.db import connection
from django.contrib.auth.models import User
from django.utils.timezone import now

import os
import re
import traceback
import pandas as pd
import numpy as np

import os, re, traceback
import pandas as pd
import numpy as np
from django.shortcuts import render, redirect
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.files.storage import FileSystemStorage
from django.db import connection
from django.contrib.auth.models import User
from django.utils.timezone import now

import os, re, traceback
import pandas as pd
import numpy as np
from datetime import datetime, date
from django.shortcuts import render, redirect
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.files.storage import FileSystemStorage
from django.db import connection
from django.utils.timezone import now
from accounts.models import Provider, EnergyType
from accounts.models import ProviderColumnMapping
from accounts.breakdown_mapping import (
    SOLAR_EVENT_CATEGORY_FIELDS,
    canonicalize_breakdown_dataframe,
    extract_solar_banner_location,
    fill_solar_unnamed_headers,
    has_solar_main_columns,
    has_required_breakdown_sources,
    is_solar_breakdown_only_upload,
    is_summary_sheet,
    required_breakdown_fields,
    resolve_solar_breakdown_mappings,
)
from accounts.breakdown_ingestion import (
    ensure_breakdown_deduplication,
    insert_canonical_breakdown_rows,
    insert_mapped_breakdown_rows,
)
from core.models import UploadMetadata


def clean_col(col: str) -> str:
    return re.sub(r'\W+', '_', str(col).strip()).lower().strip('_')


def normalize_date(val):
    """Convert any date-like value to proper YYYY-MM-DD date."""
    if val is None or str(val).strip().lower() in ["", "nan", "nat"]:
        return None
    try:
        if isinstance(val, (datetime, pd.Timestamp)):
            return val.date()
        if isinstance(val, date):  # ✅ handle pure date
            return val
        if isinstance(val, (int, float)):
            return (datetime(1899, 12, 30) + pd.to_timedelta(val, unit='D')).date()
        parsed = pd.to_datetime(str(val), errors='coerce')
        if pd.notna(parsed):
            return parsed.date()
        return None
    except Exception:
        return None


def normalize_hours(val):
    """Convert time strings or day-hour formats into float hours."""
    if val is None or str(val).strip().lower() in ["", "nan", "nat"]:
        return 0.0
    try:
        if isinstance(val, (int, float)):
            return float(val)
        s = str(val).strip().replace(".", ":")
        if "day" in s:
            parts = s.split()
            days = float(parts[0])
            h, m, sec = [float(x) for x in parts[-1].split(":")]
            return days * 24 + h + m / 60 + sec / 3600
        if ":" in s:
            parts = s.split(":")
            h, m = float(parts[0]), float(parts[1]) if len(parts) > 1 else 0
            sec = float(parts[2]) if len(parts) > 2 else 0
            return h + m / 60 + sec / 3600
        return float(s)
    except Exception:
        return 0.0


def sanitize_value(val):
    if val is None:
        return None
    try:
        if pd.isna(val):
            return None
    except Exception:
        pass
    if isinstance(val, (np.floating, float)) and (np.isnan(val) or np.isinf(val)):
        return None
    if str(val).strip().lower() in ["nan", "nat", "none", ""]:
        return None
    return val


def detect_header_row(df):
    """Detect first row that looks like a real header, skip meta rows like 'WEC Wise Report'."""
    for i, row in df.iterrows():
        row_values = [str(x).strip().lower() for x in row.values if pd.notna(x)]
        if not row_values:
            continue
        if any("wec wise report" in val for val in row_values):
            continue
        keywords = ["date", "wec", "generation"]
        if any(kw in val for val in row_values for kw in keywords):
            return i
    return 0


def read_excel_multi(file_path, ext, is_solar=False, solar_sheet=None):
    """Read multi-sheet Excel, CSV, or HTML-based XLS and skip meta header rows."""
    from core.solar_excel import read_excel_sheets
    return read_excel_sheets(
        file_path,
        ext,
        is_solar=bool(is_solar or solar_sheet),
        preserve_display_headers=bool(solar_sheet and not is_solar),
    )

# =================== MAIN VIEW =================== #
def normalize_percentage(val):
    """Correctly normalize PLF, Plant Availability, Grid OK values from Excel."""
    if val is None or str(val).strip() in ["", "nan", "None"]:
        return None

    s = str(val).strip()

    # 1️⃣ Direct % format (e.g., "18.99%")
    if s.endswith("%"):
        try:
            return float(s.replace("%", "").strip())
        except:
            return None

    # 2️⃣ Do NOT convert times like "00:00"
    if ":" in s:
        return s

    try:
        f = float(s)

        # 3️⃣ Excel stores 100% as 1.0 → convert to 100
        if f == 1:
            return 100.0

        # 4️⃣ Excel stores percentages as decimals (0.1899 → 18.99)
        if 0 < f < 1:
            return round(f * 100, 4)

        # 5️⃣ Already in correct integer/float form
        return round(f, 4)

    except:
        return None



@login_required
def customer_upload(request):
    energy = resolve_energy_context(request)
    username = request.user.username.lower()
    providers = Provider.objects.all()
    energy_types = EnergyType.objects.all()

    # =====================================================
    # FETCH LOGGED-IN USER TABLES
    # =====================================================
    with connection.cursor() as cursor:
        cursor.execute("SHOW TABLES;")
        db_tables = [row[0] for row in cursor.fetchall()]

    user_tables = []
    for table in db_tables:
        if table.startswith(username + "_"):
            tl = table.lower()
            if energy == "solar" and "solar" not in tl:
                continue
            if energy == "wind" and "wind" not in tl:
                continue
            parts = table.split("_")
            provider_slug = "_".join(parts[1:-1])
            energy_slug = parts[-1]
            label = f"{username} - {provider_slug.replace('_',' ').title()} - {energy_slug.title()}"
            user_tables.append({"name": table, "label": label})

    # =====================================================
    # POST REQUEST (UPLOAD)
    # =====================================================
    if request.method == "POST":
        table_name = request.POST.get("table_name", "").strip()
        provider_name = request.POST.get("provider_name", "").strip()
        energy_type_name = request.POST.get("energy_type", "").title()
        data_file = request.FILES.get("data_file")

        if not table_name or not provider_name or not data_file:
            messages.error(request, "❌ Table, provider and file are required.")
            return redirect("customer_upload")

        fs = FileSystemStorage()
        filename = fs.save(data_file.name, data_file)
        file_path = fs.path(filename)
        source_filename = data_file.name

        is_solar_table = "solar" in table_name.lower()

        try:
            ext = os.path.splitext(filename)[1].lower()
            sheets = read_excel_multi(file_path, ext, is_solar=is_solar_table)
            uploaded_sheets = []

            for sheet_name, df in sheets.items():
                if is_summary_sheet(sheet_name):
                    continue
                if df.empty:
                    continue

                solar_banner_location = df.attrs.get("solar_banner_location")
                # ----- CLEAN COLUMNS -----
                df.columns = [clean_col(c) for c in df.columns]
                source_headers = list(df.columns)

                breakdown_table = (
                    table_name
                    if table_name.lower().endswith("_breakdowndata")
                    else f"{table_name}_breakdowndata"
                )
                breakdown_mappings = []
                if breakdown_table in db_tables:
                    breakdown_mappings = list(
                        ProviderColumnMapping.objects.filter(
                            table_name=breakdown_table
                        ).order_by("id")
                    )
                configured_breakdown_mappings = breakdown_mappings
                breakdown_mapping_owner = (
                    configured_breakdown_mappings[0]
                    if configured_breakdown_mappings
                    else None
                )
                if "solar" in table_name.lower():
                    breakdown_mappings = resolve_solar_breakdown_mappings(
                        df.columns,
                        configured_breakdown_mappings,
                    )
                is_mapped_breakdown_sheet = has_required_breakdown_sources(
                    df.columns,
                    breakdown_mappings,
                )
                solar_category_sources = {
                    mapping.source_header
                    for mapping in breakdown_mappings
                    if is_mapped_breakdown_sheet
                    and mapping.canonical_header in SOLAR_EVENT_CATEGORY_FIELDS
                }

                # =====================================================
                # NORMALIZATION
                # =====================================================
                for col in df.columns:
                    col_l = col.lower().strip()
                    if col in solar_category_sources:
                        continue

                    if (
                        (("start" in col_l or "end" in col_l) and "time" in col_l)
                        or col_l.endswith("_datetime")
                    ):
                        df[col] = pd.to_datetime(df[col], errors="coerce")
                        continue

                    if any(k in col_l for k in ["date", "gen_date", "generation_date", "dt"]):
                        df[col] = df[col].apply(normalize_date)
                        df[col] = df[col].apply(
                            lambda x: x.strftime("%Y-%m-%d")
                            if isinstance(x, (datetime, date)) else x
                        )
                        continue

                    if any(k in col_l for k in ["plf", "availability", "grid", "%", "gf", "pa"]):
                        df[col] = df[col].apply(normalize_percentage)
                        continue

                    if any(k in col_l for k in ["hr", "hour", "hrs", "duration", "time"]):
                        df[col] = df[col].apply(normalize_hours)
                        continue

                # =====================================================
                # SANITIZE
                # =====================================================
                df = df.replace({
                    pd.NaT: None,
                    np.nan: None,
                    "": None,
                    "nan": None,
                    "NaN": None,
                    np.inf: None,
                    -np.inf: None
                })
                df = df.dropna(how="all")

                # =====================================================
                # TARGET TABLE
                # =====================================================
                sname = sheet_name.lower()
                solar_breakdown_only_sheet = is_solar_breakdown_only_upload(
                    table_name,
                    is_mapped_breakdown_sheet,
                    df.columns,
                )
                is_mapped_dgr_source = (
                    is_mapped_breakdown_sheet
                    and (
                        (
                            "breakdown" not in sname
                            and "month" not in sname
                        )
                        or solar_breakdown_only_sheet
                    )
                    and table_name.lower() != breakdown_table.lower()
                )
                source_breakdown_df = df.copy() if is_mapped_dgr_source else None
                if "breakdown" in sname or solar_breakdown_only_sheet:
                    target_table = breakdown_table
                elif "month" in sname or "monthly" in sname:
                    target_table = f"{table_name}_monthly"
                else:
                    target_table = table_name

                if target_table not in db_tables:
                    continue

                has_canonical_mapping = False
                mapping_owner = breakdown_mapping_owner if is_mapped_dgr_source else None
                if "breakdowndata" in target_table.lower():
                    configured_mappings = breakdown_mappings
                    if configured_mappings:
                        has_canonical_mapping = True
                        mapping_owner = breakdown_mapping_owner
                        try:
                            df, _ = canonicalize_breakdown_dataframe(
                                df,
                                configured_mappings,
                                solar_banner_location=solar_banner_location,
                                source_filename=source_filename,
                            )
                        except ValueError as error:
                            messages.error(
                                request,
                                f"Breakdown sheet '{sheet_name}': {error}",
                            )
                            continue
                    else:
                        legacy_aliases = {
                            "loaction": "location",
                            "loc": "location",
                            "location ": "location",
                        }
                        df.rename(
                            columns=lambda column: legacy_aliases.get(
                                column.lower(), column.lower()
                            ),
                            inplace=True,
                        )
                else:
                    alias_map = {
                        "loaction": "location",
                        "loc": "location",
                        "location ": "location",
                    }
                    if not is_mapped_dgr_source:
                        df.rename(
                            columns=lambda c: alias_map.get(c.lower(), c.lower()),
                            inplace=True,
                        )

                # =====================================================
                # GET TABLE COLUMNS
                # =====================================================
                if has_canonical_mapping:
                    ensure_breakdown_deduplication(target_table)
                with connection.cursor() as cursor:
                    cursor.execute(f"SHOW COLUMNS FROM `{target_table}`")
                    table_columns = [c[0].lower() for c in cursor.fetchall()]

                if "solar" in table_name.lower():
                    merge_cols = [
                        "weather_condition_breakdown_details",
                        "weather_condition__breakdown_details",
                        "breakdown_details_weather_condition",
                        "breakdown_details__weather_condition",
                    ]
                    for mc in merge_cols:
                        if mc in df.columns:
                            df["weather_condition"] = df[mc].apply(
                                lambda x: x if isinstance(x, str) and not any(ch.isdigit() for ch in x) else "Nil"
                            )
                            df["breakdown_details"] = df[mc].apply(
                                lambda x: x if isinstance(x, str) and any(ch.isdigit() for ch in x) else "Nil"
                            )
                            df.drop(columns=[mc], errors="ignore", inplace=True)

                # =====================================================
                # FILTER VALID COLUMNS
                # =====================================================
                is_breakdown_table = target_table.lower().endswith(
                    "_breakdowndata"
                )
                valid_cols = [
                    column for column in df.columns
                    if column in table_columns
                    and not (
                        is_breakdown_table
                        and str(column).strip().lower() == "energy_type"
                    )
                ]
                df = df[valid_cols]
                if has_canonical_mapping:
                    required_fields = list(
                        required_breakdown_fields(configured_mappings)
                    )
                    df = df.dropna(subset=required_fields)
                    if df.empty:
                        messages.error(
                            request,
                            f"Breakdown sheet '{sheet_name}' has no rows with a date, "
                            "machine ID, and remarks.",
                        )
                        continue

                # =====================================================
                # ADD METADATA
                # =====================================================
                if "uploaded_by" in table_columns:
                    df["uploaded_by"] = username
                if "provider" in table_columns:
                    df["provider"] = provider_name
                if (
                    "energy_type" in table_columns
                    and not is_breakdown_table
                ):
                    df["energy_type"] = energy_type_name
                if mapping_owner and "user_id" in table_columns:
                    df["user_id"] = mapping_owner.user_id
                if mapping_owner and "provider_id" in table_columns:
                    df["provider_id"] = mapping_owner.provider_id

                if has_canonical_mapping:
                    inserted, duplicates = insert_canonical_breakdown_rows(
                        target_table, df
                    )
                    if inserted:
                        UploadMetadata.objects.update_or_create(
                            table_name=target_table,
                            defaults={"last_modified": now()},
                        )
                    uploaded_sheets.append(
                        f"{sheet_name} → {inserted} new rows queued for classification; "
                        f"{duplicates} duplicates discarded"
                    )
                    continue

                # =====================================================
                # 🔥 SOLAR SAFETY: DROP NULLS + DEFAULT SITE/LOCATION + DEDUPE
                # =====================================================
                is_solar = "solar" in table_name.lower() and "breakdowndata" not in target_table.lower()
                is_solar_breakdown_only = is_solar_breakdown_only_upload(
                    table_name,
                    is_mapped_dgr_source,
                    source_breakdown_df.columns if source_breakdown_df is not None else df.columns,
                )

                if is_solar and not is_solar_breakdown_only:
                    if "date" not in df.columns:
                        detected_headers = ", ".join(
                            f"`{column}`" for column in source_headers[:20]
                        ) or "(none)"
                        messages.error(
                            request,
                            f"❌ Solar sheet '{sheet_name}' is missing required "
                            f"column 'date'. Detected headers: {detected_headers}."
                        )
                        continue
                    df = df.dropna(subset=["date"])
                    if df.empty:
                        continue
                    default_site = (
                        sheet_name.strip()
                        if str(sheet_name).strip().lower() not in {"main", "sheet", "sheet1"}
                        else (provider_name or "Default Site")
                    )
                    if "site" in table_columns:
                        if "site" not in df.columns:
                            df["site"] = default_site
                        else:
                            df["site"] = df["site"].fillna(default_site).replace("", default_site)
                    if "location" in table_columns:
                        if "location" not in df.columns:
                            df["location"] = df["site"] if "site" in df.columns else default_site
                        else:
                            fallback_loc = df["site"] if "site" in df.columns else default_site
                            df["location"] = df["location"].fillna(fallback_loc)
                            df.loc[df["location"] == "", "location"] = fallback_loc
                    dedupe_cols = [c for c in ["date", "site", "location"] if c in df.columns]
                    if dedupe_cols:
                        df = df.drop_duplicates(subset=dedupe_cols, keep="last")

                if df.empty and not is_solar_breakdown_only:
                    continue

                # =====================================================
                # UPSERT / INSERT
                # =====================================================
                if not is_solar_breakdown_only:
                    final_cols = list(df.columns)
                    col_sql = ", ".join(f"`{c}`" for c in final_cols)
                    placeholder_sql = ", ".join(["%s"] * len(final_cols))

                    update_cols = [
                        c for c in final_cols
                        if c not in ["date", "site", "location"]
                    ]
                    if is_solar and update_cols:
                        update_clause = ", ".join(
                            f"`{c}` = VALUES(`{c}`)" for c in update_cols
                        )
                        sql = f"""
                            INSERT INTO `{target_table}` ({col_sql})
                            VALUES ({placeholder_sql})
                            ON DUPLICATE KEY UPDATE {update_clause};
                        """
                    else:
                        sql = f"""
                            INSERT INTO `{target_table}` ({col_sql})
                            VALUES ({placeholder_sql});
                        """

                    values = [
                        tuple(sanitize_value(v) for v in row)
                        for row in df.values
                    ]

                    with connection.cursor() as cursor:
                        cursor.executemany(sql, values)
                        affected = cursor.rowcount

                    if affected > 0:
                        UploadMetadata.objects.update_or_create(
                            table_name=target_table,
                            defaults={"last_modified": now()},
                        )
                        uploaded_sheets.append(f"{sheet_name} → {affected} rows")

                if is_mapped_dgr_source:
                    breakdown_inserted, breakdown_duplicates = (
                        insert_mapped_breakdown_rows(
                            breakdown_table,
                            source_breakdown_df,
                            breakdown_mappings,
                            {
                                "provider": provider_name,
                                "uploaded_by": username,
                                "user_id": (
                                    mapping_owner.user_id if mapping_owner else None
                                ),
                                "provider_id": (
                                    mapping_owner.provider_id if mapping_owner else None
                                ),
                            },
                            solar_banner_location=solar_banner_location,
                            source_filename=source_filename,
                        )
                    )
                    if breakdown_inserted:
                        UploadMetadata.objects.update_or_create(
                            table_name=breakdown_table,
                            defaults={"last_modified": now()},
                        )
                    uploaded_sheets.append(
                        f"{sheet_name} → {breakdown_inserted} breakdown rows queued "
                        f"for classification; {breakdown_duplicates} duplicates discarded"
                    )

            if uploaded_sheets:
                messages.success(request, "✔ Upload Success:\n" + "\n".join(uploaded_sheets))
            else:
                messages.error(request, "❌ No sheets uploaded. Check Excel format.")

        except Exception as e:
            traceback.print_exc()
            messages.error(request, f"❌ Upload failed: {e}")

        finally:
            fs.delete(filename)

        return redirect(f"/customer/customer_upload/?energy={energy}")

    return render(request, "customer_upload.html", {
        "user_tables": user_tables,
        "providers": providers,
        "energy_types": energy_types,
        "energy_type": energy,
        "base_template": get_base_template(energy),
    })


@login_required
def breakdown_classification_results(request):
    from django.http import Http404

    if not request.user.is_staff:
        raise Http404("Breakdown classification results not found.")

    table_name = request.GET.get("table", "").strip()
    if not re.fullmatch(r"[a-zA-Z0-9_]+_breakdowndata", table_name, re.IGNORECASE):
        raise Http404("Breakdown table not found.")

    with connection.cursor() as cursor:
        cursor.execute("SHOW TABLES")
        existing_tables = {row[0].lower() for row in cursor.fetchall()}
        if table_name.lower() not in existing_tables:
            raise Http404("Breakdown table not found.")

        cursor.execute(f"SHOW COLUMNS FROM `{table_name}`")
        columns = {row[0].lower() for row in cursor.fetchall()}
        required_columns = {
            "rds_code",
            "system_name",
            "standard_component",
            "classification_status",
        }
        if required_columns - columns:
            return render(request, "breakdown_classification_results.html", {
                "table_name": table_name,
                "setup_missing": True,
                "base_template": "base.html",
            })

        cursor.execute(
            "SELECT COALESCE(`rds_code`, 'UNCATEGORIZED'), "
            "COALESCE(`system_name`, 'Unclassified'), "
            "COALESCE(`standard_component`, 'Unmapped'), COUNT(*) "
            f"FROM `{table_name}` "
            "WHERE `classification_status` IN ('CLASSIFIED', 'LOW_CONFIDENCE') "
            "GROUP BY `rds_code`, `system_name`, `standard_component` "
            "ORDER BY COUNT(*) DESC, `rds_code`, `system_name`, `standard_component`"
        )
        mapping_summary = [
            {
                "rds_code": row[0],
                "system_name": row[1],
                "standard_component": row[2],
                "record_count": row[3],
            }
            for row in cursor.fetchall()
        ]
    total_records = sum(item["record_count"] for item in mapping_summary)
    max_count = max((item["record_count"] for item in mapping_summary), default=0)
    for item in mapping_summary:
        item["bar_width"] = round(item["record_count"] * 100 / max_count) if max_count else 0

    return render(request, "breakdown_classification_results.html", {
        "table_name": table_name,
        "mapping_summary": mapping_summary,
        "total_records": total_records,
        "base_template": "base.html",
    })

from django.shortcuts import render, redirect
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import connection
from datetime import datetime, timedelta, time as datetime_time

from django.shortcuts import render, redirect
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import connection
from datetime import datetime

from django.shortcuts import render, redirect
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import connection
from datetime import datetime
from accounts.breakdown_event_category import (
    BREAKDOWN_DISPLAY_CATEGORIES,
    classify_breakdown_display_category,
)



@login_required
def wind_wtg_plf(request):
    from customer_dashboard.data_service import get_wtg_plf_data, get_filter_context
    f_ctx = get_filter_context(request.user, request)
    data = get_wtg_plf_data(
        request.user,
        date_from=f_ctx["date_from"],
        date_to=f_ctx["date_to"],
        providers=f_ctx["selected_providers"],
        customers=f_ctx["selected_customers"],
        sites=f_ctx["selected_sites"],
        states=f_ctx["selected_states"],
        wtgs=f_ctx["selected_wtgs"],
    )
    return render(request, "wind_wtg_plf.html", {**data, **f_ctx})


from collections import defaultdict
from datetime import datetime, date, timedelta
from django.db import connection
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator, EmptyPage, PageNotAnInteger
from django.shortcuts import render
import json
import re


def to_float(value):
    """
    Safely convert database values to float.
    Handles '', None, '-', 'NA', etc.
    """
    try:
        if value in (None, "", "-", "NA", "null", "NULL"):
            return 0
        return float(value)
    except:
        return 0


def _pick(col_map, *candidates):
    """Return the actual column name if it matches any of the candidates"""
    for c in candidates:
        if not c:
            continue
        lc = c.lower()
        if lc in col_map:
            return col_map[lc]
    return None

def parse_date_like(v):
    """Parse various date formats to datetime.date (returns ISO string for SQL)."""
    if v is None:
        return None
    if isinstance(v, date) and not isinstance(v, datetime):
        return v.isoformat()
    if isinstance(v, datetime):
        return v.date().isoformat()
    s = str(v).strip()
    if not s:
        return None
    fmts = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%d-%b-%Y", "%d %b %Y")
    for fmt in fmts:
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except Exception:
            continue
    # As fallback, try ISO-like or dateutil style by slicing
    try:
        return datetime.fromisoformat(s).date().isoformat()
    except Exception:
        return None

def parse_numeric(v):
    """Safe numeric parsing. Handles numbers, strings like '24' or '24.0', and '1 day 00:00:00' (returns hours)."""
    if v is None:
        return None
    # If already numeric
    try:
        return float(v)
    except Exception:
        pass
    s = str(v).strip()
    if s == "":
        return None
    # handle "1 day 00:00:00" or "0 days 12:00:00"
    m = re.match(r'(?:(\d+)\s*day[s]?\s*)?(\d{1,2}):(\d{2})(?::(\d{2}))?', s)
    if m:
        days = int(m.group(1)) if m.group(1) else 0
        hrs = int(m.group(2))
        mins = int(m.group(3))
        secs = int(m.group(4)) if m.group(4) else 0
        total_hours = days * 24 + hrs + (mins / 60.0) + (secs / 3600.0)
        return float(total_hours)
    # handle values like "24 Hrs", "24.0"
    m2 = re.search(r'[-+]?\d*\.?\d+', s)
    if m2:
        try:
            return float(m2.group(0))
        except:
            return None
    return None



@login_required
def wind_Grid_Availability(request):
    from customer_dashboard.data_service import get_grid_availability_data, get_filter_context
    f_ctx = get_filter_context(request.user, request)
    data = get_grid_availability_data(
        request.user,
        date_from=f_ctx["date_from"],
        date_to=f_ctx["date_to"],
        providers=f_ctx["selected_providers"],
        customers=f_ctx["selected_customers"],
        sites=f_ctx["selected_sites"],
        states=f_ctx["selected_states"],
        wtgs=f_ctx["selected_wtgs"],
    )
    return render(request, "wind_Grid_Availability.html", {**data, **f_ctx})





from collections import defaultdict
from datetime import datetime
from django.shortcuts import render
from django.db import connection
from django.contrib.auth.decorators import login_required
import json, re

# ---------- Improved Column Picker ----------
def _normalize(name):
    """Simplify column name for matching"""
    return re.sub(r'[^a-z0-9]', '', name.lower())

def _pick(col_map, *candidates):
    """
    Return the actual-cased column name if it matches any of the candidates.
    Handles dots, spaces, underscores, and case insensitivity.
    """
    normalized_map = {_normalize(k): v for k, v in col_map.items()}
    for c in candidates:
        norm_c = _normalize(c)
        if norm_c in normalized_map:
            return normalized_map[norm_c]
    return None


def _user_breakdown_tables(tables, username):
    username_prefix = f"{username.strip().lower()}_"
    return [
        table for table in tables
        if table.lower().startswith(username_prefix)
        and (
            table.lower().endswith("_wind")
            or table.lower().endswith("_breakdowndata")
        )
    ]


def _user_breakdown_tables_for_energy_type(tables, username, energy_type):
    energy_suffix = f"_{energy_type.strip().lower()}_breakdowndata"
    return [
        table
        for table in _user_breakdown_tables(tables, username)
        if table.lower().endswith(energy_suffix)
    ]


def _breakdown_provider_from_table(table_name, username, energy_type=None):
    table_name = str(table_name).strip().lower()
    username_prefix = f"{str(username).strip().lower()}_"
    if not table_name.startswith(username_prefix):
        return None

    if energy_type:
        normalized_energy = energy_type.strip().lower()
        suffixes = [
            f"_{normalized_energy}_breakdowndata",
            f"_{normalized_energy}",
        ]
    else:
        suffixes = ["_wind_breakdowndata", "_solar_breakdowndata", "_wind"]
    for suffix in suffixes:
        if table_name.endswith(suffix):
            provider = table_name[len(username_prefix):-len(suffix)].strip("_")
            return provider or None
    return None


def _user_wind_breakdown_tables(tables, username):
    return [
        table
        for table in _user_breakdown_tables(tables, username)
        if table.lower().endswith("_wind")
        or table.lower().endswith("_wind_breakdowndata")
    ]


def _latest_breakdown_table(table_names):
    metadata = (
        UploadMetadata.objects.filter(table_name__in=table_names)
        .order_by("-last_modified")
        .first()
    )
    return metadata.table_name if metadata else sorted(table_names)[-1]


def _breakdown_column(columns, *candidates):
    normalized_columns = {_normalize(column): column for column in columns}
    for candidate in candidates:
        actual = normalized_columns.get(_normalize(candidate))
        if actual:
            return actual
    return None


def _load_breakdown_analysis_table(
    table_name, header_aliases, optional_header_aliases
):
    with connection.cursor() as cursor:
        escaped_table_name = table_name.replace("`", "``")
        cursor.execute(f"SHOW COLUMNS FROM `{escaped_table_name}`")
        table_columns = [str(row[0]).strip() for row in cursor.fetchall()]

    selected_columns = {}
    for canonical, aliases in header_aliases.items():
        actual = _breakdown_column(table_columns, *aliases)
        if actual:
            selected_columns[canonical] = actual

    missing_headers = set(header_aliases) - set(selected_columns)
    if missing_headers:
        return None, missing_headers

    for canonical, aliases in optional_header_aliases.items():
        actual = _breakdown_column(table_columns, *aliases)
        if actual:
            selected_columns[canonical] = actual

    select_parts = [
        f"`{actual.replace('`', '``')}` AS `{canonical}`"
        for canonical, actual in selected_columns.items()
    ]
    with connection.cursor() as cursor:
        cursor.execute(
            f"SELECT {', '.join(select_parts)} FROM `{escaped_table_name}`"
        )
        rows = cursor.fetchall()
        columns = [column[0] for column in cursor.description]

    return pd.DataFrame(rows, columns=columns), set()


def _load_solar_generation_history(breakdown_tables, all_tables):
    history_frames = []
    generation_aliases = {
        "date": ("date", "gen_date", "generation_date"),
        "location": ("location", "loc_no", "site_id", "plant_location"),
        "daily_generation": (
            "daily_generation",
            "daily_gen",
            "generation_kwh",
            "gen_kwh_day",
            "gen_kwh",
            "generation",
        ),
    }
    optional_aliases = {
        "site": ("site", "site_name", "plant", "plant_name"),
        "plant_availability": (
            "plant_availability",
            "availability",
            "availability_percent",
        ),
        "weather_condition": ("weather_condition", "weather", "irradiance"),
    }
    table_lookup = {table.lower(): table for table in all_tables}
    for breakdown_table in breakdown_tables:
        suffix = "_breakdowndata"
        lower_name = breakdown_table.lower()
        if lower_name.endswith(suffix):
            generation_table = table_lookup.get(
                breakdown_table[:-len(suffix)].lower()
            )
        elif lower_name.endswith("_solar"):
            generation_table = breakdown_table
        else:
            continue
        if not generation_table:
            continue
        frame, missing = _load_breakdown_analysis_table(
            generation_table,
            generation_aliases,
            optional_aliases,
        )
        if not missing and not frame.empty:
            history_frames.append(frame)
    if not history_frames:
        return pd.DataFrame(columns=[
            "date",
            "site",
            "location",
            "daily_generation",
            "plant_availability",
            "weather_condition",
        ])
    return pd.concat(history_frames, ignore_index=True, sort=False)


def _paginate_breakdown_alerts(request, alerts, page_size=10):
    paginator = Paginator(alerts, page_size)
    page_obj = paginator.get_page(request.GET.get("alert_page", 1))
    query_params = request.GET.copy()
    query_params.pop("alert_page", None)
    return page_obj.object_list, page_obj, query_params.urlencode()


def _build_breakdown_management_visuals(alerts, btype):
    extended = btype == "extended"
    asset_counts = {}
    asset_hours = {}
    component_counts = {}
    component_hours = {}
    component_dates = {}
    month_counts = {}
    severity_counts = {}
    duration_bands = {
        "Under 24 hours": 0,
        "1-7 days": 0,
        "7-30 days": 0,
        "Over 30 days": 0,
    }
    recorded_hours = []
    repeat_gaps = []
    extended_events_by_asset = {}

    def clean_label(value, fallback):
        if value is None or pd.isna(value):
            return fallback
        value = str(value).strip()
        return value or fallback

    for alert in alerts:
        asset = clean_label(alert.get("machine"), "Unknown WTG")
        asset_counts[asset] = asset_counts.get(asset, 0) + 1

        component = next(
            (
                label
                for label in (
                    clean_label(alert.get("component"), ""),
                    clean_label(alert.get("standard_component"), ""),
                    clean_label(alert.get("subsystem_name"), ""),
                    clean_label(alert.get("system_name"), ""),
                    clean_label(alert.get("rds_code"), ""),
                )
                if label
            ),
            "Unclassified",
        )
        component_counts[component] = component_counts.get(component, 0) + 1

        event_date = pd.to_datetime(alert.get("date"), errors="coerce")
        if not pd.isna(event_date):
            month = event_date.strftime("%Y-%m")
            month_counts[month] = month_counts.get(month, 0) + 1
            component_dates.setdefault(component, set()).add(
                event_date.strftime("%Y-%m-%d")
            )

        severity = clean_label(alert.get("severity"), "Unknown")
        severity_counts[severity] = severity_counts.get(severity, 0) + 1

        duration = pd.to_numeric(alert.get("duration_hours"), errors="coerce")
        if not pd.isna(duration) and duration >= 0:
            duration = float(duration)
            recorded_hours.append(duration)
            asset_hours[asset] = asset_hours.get(asset, 0.0) + duration
            component_hours[component] = (
                component_hours.get(component, 0.0) + duration
            )
            if duration < 24:
                duration_bands["Under 24 hours"] += 1
            elif duration < 7 * 24:
                duration_bands["1-7 days"] += 1
            elif duration < 30 * 24:
                duration_bands["7-30 days"] += 1
            else:
                duration_bands["Over 30 days"] += 1

        gap = pd.to_numeric(alert.get("day_gap"), errors="coerce")
        if not pd.isna(gap) and gap >= 0:
            repeat_gaps.append(float(gap))
        if extended:
            event_date = pd.to_datetime(alert.get("date"), errors="coerce")
            event_end_date = pd.to_datetime(
                alert.get("end_date", alert.get("date")),
                errors="coerce",
            )
            if pd.notna(event_date):
                provider = clean_label(alert.get("provider_label"), "")
                event_key = (provider, asset)
                extended_events_by_asset.setdefault(event_key, []).append(
                    (
                        event_date,
                        event_end_date if pd.notna(event_end_date) else event_date,
                    )
                )

    extended_gaps = []
    if extended:
        for events in extended_events_by_asset.values():
            events.sort(key=lambda event: event[0])
            for previous, current in zip(events, events[1:]):
                gap_days = (current[0] - previous[1]).total_seconds() / 86400
                if gap_days >= 0:
                    extended_gaps.append(gap_days)

    mtbf_gaps = repeat_gaps or extended_gaps

    def ranked_data(counts, hours):
        labels = set(counts) | set(hours)
        rows = [
            {
                "label": label,
                "count": counts.get(label, 0),
                "hours": round(hours.get(label, 0.0), 2),
            }
            for label in labels
        ]
        sort_field = "hours" if extended else "count"
        return sorted(
            rows,
            key=lambda row: (-row[sort_field], row["label"].casefold()),
        )

    if month_counts:
        month_range = pd.period_range(
            min(month_counts),
            max(month_counts),
            freq="M",
        )
        monthly_data = [
            {
                "label": month.strftime("%b %Y"),
                "count": month_counts.get(str(month), 0),
            }
            for month in month_range
        ]
    else:
        monthly_data = []
    total_hours = sum(recorded_hours)
    component_data = ranked_data(component_counts, component_hours)
    for row in component_data:
        row["dates"] = sorted(component_dates.get(row["label"], set()))

    return {
        "management_monthly_data": monthly_data,
        "management_asset_data": ranked_data(asset_counts, asset_hours),
        "management_component_data": component_data,
        "management_severity_data": [
            {"label": severity, "count": severity_counts.get(severity, 0)}
            for severity in ("Critical", "High", "Medium", "Low", "Unknown")
            if severity_counts.get(severity, 0)
        ],
        "management_duration_data": [
            {"label": label, "count": count}
            for label, count in duration_bands.items()
            if count
        ],
        "management_kpis": {
            "average_repeat_gap_days": (
                round(sum(repeat_gaps) / len(repeat_gaps), 1)
                if repeat_gaps
                else None
            ),
            "mean_time_to_repair_hours": (
                round(total_hours / len(recorded_hours), 1)
                if recorded_hours
                else None
            ),
            "mean_time_between_failures_days": (
                round(sum(mtbf_gaps) / len(mtbf_gaps), 1)
                if mtbf_gaps
                else None
            ),
            "recorded_duration_hours": round(total_hours, 1),
            "average_duration_hours": (
                round(total_hours / len(recorded_hours), 1)
                if recorded_hours
                else None
            ),
            "average_alerts_per_wtg": (
                round(len(alerts) / len(asset_counts), 1)
                if asset_counts
                else 0
            ),
        },
    }


def _duration_hours_from_bounds(start, end):
    if start is None or end is None:
        return None
    try:
        if isinstance(start, datetime_time) and isinstance(end, datetime_time):
            start_at = datetime.combine(datetime.today().date(), start)
            end_at = datetime.combine(datetime.today().date(), end)
            if end_at < start_at:
                end_at += timedelta(days=1)
        else:
            start_at = start if isinstance(start, datetime) else datetime.fromisoformat(str(start))
            end_at = end if isinstance(end, datetime) else datetime.fromisoformat(str(end))
        elapsed = (end_at - start_at).total_seconds() / 3600
        return elapsed if elapsed >= 0 else None
    except (TypeError, ValueError):
        return None


def _duration_hours_until_now(start):
    if start is None or pd.isna(start):
        return None
    try:
        from django.utils import timezone

        start_at = pd.Timestamp(pd.to_datetime(start, errors="raise"))
        now = pd.Timestamp(timezone.now())
        if start_at.tzinfo is None and now.tzinfo is not None:
            start_at = start_at.tz_localize(timezone.get_current_timezone())
        elif start_at.tzinfo is not None and now.tzinfo is None:
            now = now.tz_localize(start_at.tzinfo)
        elapsed = (now - start_at).total_seconds() / 3600
        return elapsed if elapsed >= 0 else None
    except (TypeError, ValueError, OverflowError):
        return None


def _build_breakdown_hours_dashboard_data(
    breakdown_hours,
    incident_counts,
    provider_by_wtg,
    monthly_hours,
    cause_hours,
):
    ranked_wtgs = sorted(
        breakdown_hours.items(),
        key=lambda item: (-item[1], item[0]),
    )
    total_hours = sum(breakdown_hours.values())
    total_wtgs = len(ranked_wtgs)
    total_incidents = sum(incident_counts.values())
    table_data = []

    for rank, (wtg, hours) in enumerate(ranked_wtgs, start=1):
        incidents = incident_counts.get(wtg, 0)
        table_data.append({
            "rank": rank,
            "wtg": wtg,
            "wtg_no": wtg,
            "oem": provider_by_wtg.get(wtg) or "Unknown",
            "hours": round(hours, 2),
            "breakdown": round(hours, 2),
            "incidents": incidents,
            "avg_incident_dur": (
                round(hours / incidents, 2) if incidents else 0
            ),
            "status": (
                "Critical" if hours >= 1500
                else "Moderate" if hours >= 500
                else "Normal"
            ),
        })

    average_incidents_per_asset = (
        total_incidents / total_wtgs if total_wtgs else 0
    )
    average_event_duration = (
        total_hours / total_incidents if total_incidents else 0
    )
    priority_order = {
        "Recurring + prolonged": 0,
        "Recurring": 1,
        "Prolonged": 2,
        "Within fleet average": 3,
    }

    def get_decision_signal(row):
        is_recurring = row["incidents"] > average_incidents_per_asset
        is_prolonged = row["avg_incident_dur"] > round(average_event_duration, 2)
        if is_recurring and is_prolonged:
            return "Recurring + prolonged"
        if is_recurring:
            return "Recurring"
        if is_prolonged:
            return "Prolonged"
        return "Within fleet average"

    priority_rows = sorted(
        table_data,
        key=lambda row: (
            priority_order[get_decision_signal(row)],
            -row["incidents"],
            -row["avg_incident_dur"],
            -row["hours"],
            row["wtg"],
        ),
    )
    priority_table_data = [
        {
            **row,
            "priority_rank": rank,
            "decision_signal": get_decision_signal(row),
        }
        for rank, row in enumerate(priority_rows, start=1)
    ]

    monthly_categories = []
    monthly_values = []
    monthly_trend_data = []
    if monthly_hours:
        first_month = datetime.strptime(min(monthly_hours), "%Y-%m")
        latest_month = datetime.strptime(max(monthly_hours), "%Y-%m")
        first_month_index = first_month.year * 12 + first_month.month - 1
        latest_month_index = latest_month.year * 12 + latest_month.month - 1
        for month_index in range(first_month_index, latest_month_index + 1):
            year, month = divmod(month_index, 12)
            month_key = f"{year:04d}-{month + 1:02d}"
            monthly_trend_data.append({
                "month": month_key,
                "hours": round(monthly_hours.get(month_key, 0), 2),
            })

        for offset in range(11, -1, -1):
            month_index = latest_month.year * 12 + latest_month.month - 1 - offset
            year, month = divmod(month_index, 12)
            month_key = f"{year:04d}-{month + 1:02d}"
            monthly_categories.append(
                datetime(year, month + 1, 1).strftime("%b %Y")
            )
            monthly_values.append(round(monthly_hours.get(month_key, 0), 2))

    all_causes = [
        {"cause": cause, "hours": round(hours, 2)}
        for cause, hours in sorted(
            cause_hours.items(),
            key=lambda item: (-item[1], item[0]),
        )
        if hours > 0
    ]
    top_causes = all_causes[:5]
    all_wtgs = [
        {
            "wtg": row["wtg"],
            "hours": row["hours"],
            "incidents": row["incidents"],
            "avg_incident_dur": row["avg_incident_dur"],
        }
        for row in table_data
    ]
    legacy_chart_data = [
        {"wtg": row["wtg"], "breakdown": row["breakdown"]}
        for row in table_data
    ]
    repeat_asset_count = sum(
        1 for row in table_data if row["incidents"] > 1
    )

    return {
        "all_wtgs_json": json.dumps(all_wtgs),
        "monthly_cats_json": json.dumps(monthly_categories),
        "monthly_bd_json": json.dumps(monthly_values),
        "monthly_trend_json": json.dumps(monthly_trend_data),
        "top_causes_json": json.dumps(top_causes),
        "all_causes_json": json.dumps(all_causes),
        "chart_data": json.dumps(legacy_chart_data),
        "table_data": table_data,
        "priority_table_data": priority_table_data,
        "total_breakdown": round(total_hours, 2),
        "kpi_total_hrs": round(total_hours, 2),
        "kpi_worst_hrs": round(ranked_wtgs[0][1], 2) if ranked_wtgs else 0,
        "kpi_worst_wtg": ranked_wtgs[0][0] if ranked_wtgs else "N/A",
        "kpi_avg_hrs": round(total_hours / total_wtgs, 2) if total_wtgs else 0,
        "kpi_total_incidents": total_incidents,
        "kpi_total_wtgs": total_wtgs,
        "kpi_top_cause": top_causes[0]["cause"] if top_causes else "N/A",
        "kpi_top_cause_hrs": top_causes[0]["hours"] if top_causes else 0,
        "kpi_repeat_assets": repeat_asset_count,
        "kpi_repeat_asset_share": (
            round(repeat_asset_count / total_wtgs * 100, 1)
            if total_wtgs else 0
        ),
        "kpi_avg_trip_dur": (
            round(total_hours / total_incidents, 2) if total_incidents else 0
        ),
        "category_cards": _build_breakdown_category_cards({}, {}),
    }


def _build_breakdown_category_cards(category_counts, category_hours):
    return [
        {
            "code": code,
            "label": label,
            "count": int(category_counts.get(code, 0) or 0),
            "hours": round(float(category_hours.get(code, 0) or 0), 2),
        }
        for code, label in BREAKDOWN_DISPLAY_CATEGORIES.items()
    ]


@login_required
def wind_breakdown_hours(request):
    from customer_dashboard.data_service import get_breakdown_hours_data, get_filter_context
    f_ctx = get_filter_context(request.user, request)
    data = get_breakdown_hours_data(
        request.user,
        date_from=f_ctx["date_from"],
        date_to=f_ctx["date_to"],
        providers=f_ctx["selected_providers"],
        customers=f_ctx["selected_customers"],
        sites=f_ctx["selected_sites"],
        states=f_ctx["selected_states"],
        wtgs=f_ctx["selected_wtgs"],
    )
    return render(request, "wind_breakdown_hours.html", {**data, **f_ctx})



























# views.py
import json
import re
from collections import defaultdict
from datetime import datetime, date
from django.db import connection
from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.core.paginator import Paginator, EmptyPage, PageNotAnInteger

# -------------------------
# Helpers
# -------------------------
def _normalize_key(s: str):
    return re.sub(r'[\s\._\-()%]', '', (s or "").lower())

def _pick(col_map, *candidates):
    """
    Pick actual column name from col_map by comparing normalized forms.
    col_map: dict mapping original_column_name -> original_column_name
    candidates: possible names to match
    Returns actual original column name or None
    """
    # Create normalized map: norm -> original
    norm_map = { _normalize_key(k): k for k in col_map.keys() }
    for c in candidates:
        if not c:
            continue
        norm = _normalize_key(c)
        if norm in norm_map:
            return norm_map[norm]
    # fallback: try partial match (candidate contained in column)
    for c in candidates:
        if not c:
            continue
        norm = _normalize_key(c)
        for k in col_map.keys():
            if norm in _normalize_key(k):
                return k
    return None

def parse_date_like(value):
    """Return date object or None. Accepts many formats."""
    if value is None:
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    s = str(value).strip()
    if not s:
        return None
    fmts = ["%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%d-%b-%Y", "%d %b %Y"]
    for f in fmts:
        try:
            return datetime.strptime(s, f).date()
        except Exception:
            continue
    # try ISO parse
    try:
        return datetime.fromisoformat(s).date()
    except Exception:
        return None

def parse_time_to_hours(v):
    """
    Convert a value representing hours/time to float hours.
    Handles:
     - numeric strings / ints / floats -> returned as float
     - "1 day 02:30:00" -> days*24 + hours + minutes/60 + seconds/3600
     - "02:30" or "2:30" -> hours + minutes/60
     - "hh:mm:ss"
     - "24" -> 24.0
    Returns None if cannot parse.
    """
    if v is None:
        return None
    # if already numeric
    try:
        return float(v)
    except Exception:
        pass
    s = str(v).strip()
    if not s:
        return None

    # pattern: "X day(s) HH:MM:SS" or "X day HH:MM"
    m = re.match(r'(?:(\d+)\s*day[s]?\s*)?(\d{1,2}):(\d{1,2})(?::(\d{1,2}))?$', s, re.IGNORECASE)
    if m:
        days = int(m.group(1)) if m.group(1) else 0
        hrs = int(m.group(2))
        mins = int(m.group(3))
        secs = int(m.group(4)) if m.group(4) else 0
        return days * 24.0 + hrs + mins / 60.0 + secs / 3600.0

    # pattern like "1 day" or "2 days"
    m2 = re.match(r'^(\d+)\s*day[s]?$', s, re.IGNORECASE)
    if m2:
        return float(int(m2.group(1)) * 24)

    # pattern like "HH:MM:SS"
    m3 = re.match(r'^(\d{1,2}):(\d{1,2}):(\d{1,2})$', s)
    if m3:
        hrs = int(m3.group(1))
        mins = int(m3.group(2))
        secs = int(m3.group(3))
        return hrs + mins / 60.0 + secs / 3600.0

    # pattern like "HH:MM"
    m4 = re.match(r'^(\d{1,2}):(\d{1,2})$', s)
    if m4:
        hrs = int(m4.group(1))
        mins = int(m4.group(2))
        return hrs + mins / 60.0

    # fallback: extract first numeric token
    m5 = re.search(r'[-+]?\d*\.?\d+', s)
    if m5:
        try:
            return float(m5.group(0))
        except:
            return None

    return None

@login_required
def wind_breakdown_log(request):
    from customer_dashboard.data_service import get_breakdown_log_data, get_filter_context
    from django.http import JsonResponse

    f_ctx = get_filter_context(request.user, request)
    uploaded_by = request.GET.getlist("uploaded_by")

    bd_result = get_breakdown_log_data(
        request.user,
        date_from=f_ctx["date_from"],
        date_to=f_ctx["date_to"],
        providers=f_ctx["selected_providers"],
        customers=f_ctx["selected_customers"],
        states=f_ctx["selected_states"],
        sites=f_ctx["selected_sites"],
        wtgs=f_ctx["selected_wtgs"],
        uploaded_by=uploaded_by,
    )

    all_records = bd_result["records"]
    total_records = bd_result["total_records"]

    # Handle DataTables server-side AJAX requests (pagination, search, sort)
    if request.GET.get("draw") or request.headers.get("x-requested-with") == "XMLHttpRequest" or request.GET.get("format") == "json":
        draw = int(request.GET.get("draw", 1))
        start = int(request.GET.get("start", 0))
        length = int(request.GET.get("length", 10))
        search_val = request.GET.get("search[value]", "").strip().lower()

        # Search across fields
        if search_val:
            filtered = [
                r for r in all_records
                if search_val in r["date"].lower()
                or search_val in str(r["state"]).lower()
                or search_val in str(r["site"]).lower()
                or search_val in str(r["wtg"]).lower()
                or search_val in str(r["provider"]).lower()
                or search_val in str(r["uploaded_by"]).lower()
                or search_val in str(r["remark"]).lower()
                or search_val in str(r["breakdown_hours"])
            ]
        else:
            filtered = all_records

        # Sorting
        order_col_idx = request.GET.get("order[0][column]", "0")
        order_dir = request.GET.get("order[0][dir]", "desc")
        col_keys = ["sort_date", "state", "site", "wtg", "provider", "uploaded_by", "remark", "breakdown_hours"]
        try:
            sort_key = col_keys[int(order_col_idx)]
        except (ValueError, IndexError):
            sort_key = "sort_date"

        reverse = (order_dir == "desc")
        if sort_key == "sort_date":
            filtered.sort(key=lambda x: x["sort_date"], reverse=reverse)
        elif sort_key == "breakdown_hours":
            filtered.sort(key=lambda x: x["breakdown_hours"], reverse=reverse)
        else:
            filtered.sort(key=lambda x: str(x.get(sort_key) or "").lower(), reverse=reverse)

        # Slice page
        page_records = filtered[start : start + length] if length > 0 else filtered

        return JsonResponse({
            "draw": draw,
            "recordsTotal": total_records,
            "recordsFiltered": len(filtered),
            "data": [
                {
                    "date": r["date"],
                    "state": r["state"],
                    "site": r["site"],
                    "wtg": r["wtg"],
                    "provider": r["provider"],
                    "uploaded_by": r["uploaded_by"],
                    "remark": r["remark"],
                    "breakdown_hours": r["breakdown_hours"]
                }
                for r in page_records
            ]
        })

    # Standard browser GET (Initial HTML page render)
    return render(request, "wind_breakdown_log.html", {
        **f_ctx,
        "total_hours": bd_result["total_hours"],
        "total_records": total_records,
        "total_wtgs_affected": bd_result["total_wtgs_affected"],
        "total_sites_count": bd_result["total_sites_count"],
        "total_states_count": bd_result["total_states_count"],
        "data": [],
        "no_data": total_records == 0,
        "no_data_msg": "No breakdown records found for selected filters." if total_records == 0 else "",
    })






import json
import re
from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.db import connection
import json
import re
from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.db import connection


def _canonical_overall_breakdown_context(request, table_names):
    date_from = request.GET.get("date_from", "")
    date_to = request.GET.get("date_to", "")
    providers = request.GET.getlist("provider")
    wtgs = request.GET.getlist("wtg")
    breakdown_hours = defaultdict(float)
    incident_counts = defaultdict(int)
    provider_by_wtg = {}
    monthly_hours = defaultdict(float)
    cause_hours = defaultdict(float)
    provider_options = set()
    wtg_options = set()
    category_counts = defaultdict(int)
    category_hours = defaultdict(float)

    for table_name in table_names:
        with connection.cursor() as cursor:
            cursor.execute(f"SHOW COLUMNS FROM `{table_name}`")
            columns = [row[0] for row in cursor.fetchall()]

        wtg_col = _breakdown_column(
            columns, "loc_no", "location_no", "wtg", "wtg_no", "wec", "machine"
        )
        date_col = _breakdown_column(
            columns, "gen_date", "date", "breakdown_date", "event_date"
        )
        duration_col = _breakdown_column(
            columns, "duration_hrs", "duration_hours", "breakdown_hours", "duration"
        )
        start_col = _breakdown_column(
            columns, "start_time", "breakdown_start", "start_datetime"
        )
        end_col = _breakdown_column(
            columns, "end_time", "breakdown_end", "end_datetime"
        )
        loss_col = _breakdown_column(
            columns, "lhrs", "loss_hours", "loss_hrs", "duration_lost"
        )
        genhrs_col = _breakdown_column(columns, "genhrs", "generation_hours", "gen_hours")
        ohrs_col = _breakdown_column(columns, "ohrs", "operating_hours", "opr_hrs")
        provider_col = _breakdown_column(columns, "provider", "oem", "manufacturer")
        table_provider = _breakdown_provider_from_table(
            table_name,
            getattr(getattr(request, "user", None), "username", ""),
            request.GET.get("energy_type") or None,
        )
        system_col = _breakdown_column(columns, "system_name", "system")
        subsystem_col = _breakdown_column(columns, "subsystem_name", "subsystem")
        component_col = _breakdown_column(
            columns, "standard_component", "component", "equipment_component"
        )
        category_col = _breakdown_column(
            columns, "event_category", "category", "breakdown_category"
        )
        category_source_col = _breakdown_column(columns, "event_category_source")
        rds_code_col = _breakdown_column(columns, "rds_code")
        remarks_col = _breakdown_column(
            columns, "breakdown_remarks", "remarks", "remark", "description"
        )
        if not wtg_col:
            continue
        if providers and not provider_col and table_provider not in providers:
            continue

        has_unattributed_rows = False
        if provider_col and table_provider:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"SELECT 1 FROM `{table_name}` "
                    f"WHERE `{provider_col}` IS NULL "
                    f"OR TRIM(`{provider_col}`) = '' LIMIT 1"
                )
                has_unattributed_rows = bool(cursor.fetchall())

        conditions = []
        params = []
        if date_col and date_from:
            conditions.append(f"`{date_col}` >= %s")
            params.append(date_from)
        if date_col and date_to:
            conditions.append(f"`{date_col}` < DATE_ADD(%s, INTERVAL 1 DAY)")
            params.append(date_to)
        for column, values in ((provider_col, providers), (wtg_col, wtgs)):
            if column and values:
                placeholders = ", ".join(["%s"] * len(values))
                if (
                    column == provider_col
                    and table_provider in values
                    and has_unattributed_rows
                ):
                    conditions.append(
                        f"(`{column}` IN ({placeholders}) "
                        f"OR `{column}` IS NULL OR TRIM(`{column}`) = '')"
                    )
                else:
                    conditions.append(f"`{column}` IN ({placeholders})")
                params.extend(values)
        where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

        if duration_col and start_col and end_col:
            hours_expression = (
                f"CASE WHEN COALESCE(`{duration_col}`, 0) = 0 "
                f"AND `{start_col}` IS NOT NULL AND `{end_col}` IS NOT NULL "
                f"THEN GREATEST(TIMESTAMPDIFF(SECOND, `{start_col}`, `{end_col}`) / 3600, 0) "
                f"ELSE COALESCE(`{duration_col}`, 0) END"
            )
        elif duration_col:
            hours_expression = f"COALESCE(`{duration_col}`, 0)"
        elif start_col and end_col:
            hours_expression = (
                f"GREATEST(TIMESTAMPDIFF(SECOND, `{start_col}`, `{end_col}`) / 3600, 0)"
            )
        elif loss_col:
            hours_expression = f"COALESCE(`{loss_col}`, 0)"
        elif genhrs_col and ohrs_col:
            hours_expression = f"(`{ohrs_col}` - `{genhrs_col}`)"
        else:
            continue

        provider_expression = f"MAX(`{provider_col}`)" if provider_col else "NULL"
        with connection.cursor() as cursor:
            cursor.execute(
                f"""
                SELECT `{wtg_col}`, SUM({hours_expression}), COUNT(*),
                       {provider_expression}
                FROM `{table_name}`
                {where_clause}
                GROUP BY `{wtg_col}`
                """,
                params,
            )
            for wtg, hours, incidents, provider in cursor.fetchall():
                if wtg is None:
                    continue
                wtg_key = str(wtg)
                breakdown_hours[wtg_key] += float(hours or 0)
                incident_counts[wtg_key] += int(incidents or 0)
                if provider or table_provider:
                    provider_by_wtg[wtg_key] = str(provider or table_provider)

        category_expressions = [
            f"`{category_col}`" if category_col else "NULL",
            f"`{category_source_col}`" if category_source_col else "NULL",
            f"`{remarks_col}`" if remarks_col else "NULL",
            f"`{rds_code_col}`" if rds_code_col else "NULL",
        ]
        with connection.cursor() as cursor:
            cursor.execute(
                f"""
                SELECT {", ".join(category_expressions)}, {hours_expression}
                FROM `{table_name}`
                {where_clause}
                """,
                params,
            )
            for category, category_source, remarks, rds_code, hours in cursor.fetchall():
                display_category = classify_breakdown_display_category(
                    category=category,
                    category_source=category_source,
                    raw_remark=remarks,
                    rds_code=rds_code,
                    duration_hrs=hours,
                )
                category_counts[display_category] += 1
                category_hours[display_category] += max(float(hours or 0), 0)

        if date_col:
            month_expression = f"DATE_FORMAT(`{date_col}`, '%%Y-%%m')"
            month_conditions = conditions + [f"{month_expression} IS NOT NULL"]
            month_where_clause = f"WHERE {' AND '.join(month_conditions)}"
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT {month_expression}, SUM({hours_expression})
                    FROM `{table_name}`
                    {month_where_clause}
                    GROUP BY {month_expression}
                    """,
                    params,
                )
                for month, hours in cursor.fetchall():
                    if month:
                        monthly_hours[str(month)] += float(hours or 0)

        taxonomy_columns = [
            column for column in (system_col, subsystem_col, component_col)
            if column
        ]
        cause_expressions = []
        if taxonomy_columns:
            taxonomy_parts = [
                f"NULLIF(TRIM(`{column}`), '')"
                for column in taxonomy_columns
            ]
            cause_expressions.append(
                "NULLIF(CONCAT_WS(' / ', "
                + ", ".join(taxonomy_parts)
                + "), '')"
            )
        for column in (category_col, rds_code_col, remarks_col):
            if column and column not in taxonomy_columns:
                cause_expressions.append(f"NULLIF(TRIM(`{column}`), '')")
        cause_expression = (
            f"COALESCE({', '.join(cause_expressions)}, 'Unclassified')"
            if cause_expressions else "'Unclassified'"
        )
        with connection.cursor() as cursor:
            cursor.execute(
                f"""
                SELECT {cause_expression}, SUM({hours_expression})
                FROM `{table_name}`
                {where_clause}
                GROUP BY {cause_expression}
                """,
                params,
            )
            for cause, hours in cursor.fetchall():
                if cause:
                    cause_hours[str(cause)] += float(hours or 0)

        for column, values in (
            (provider_col, provider_options),
            (wtg_col, wtg_options),
        ):
            if column:
                with connection.cursor() as cursor:
                    cursor.execute(
                        f"SELECT DISTINCT `{column}` FROM `{table_name}` "
                        f"WHERE `{column}` IS NOT NULL ORDER BY `{column}`"
                    )
                    values.update(
                        str(row[0]) for row in cursor.fetchall() if row[0]
                    )
        if table_provider and (not provider_col or has_unattributed_rows):
            provider_options.add(table_provider)

    dashboard_data = _build_breakdown_hours_dashboard_data(
        breakdown_hours,
        incident_counts,
        provider_by_wtg,
        monthly_hours,
        cause_hours,
    )
    dashboard_data["category_cards"] = _build_breakdown_category_cards(
        category_counts,
        category_hours,
    )
    return {
        **dashboard_data,
        "providers": sorted(provider_options),
        "wtgs": sorted(wtg_options),
        "selected_providers": providers,
        "selected_wtgs": wtgs,
        "date_from": date_from,
        "date_to": date_to,
        "no_data": not bool(dashboard_data["table_data"]),
        "no_data_msg": (
            "No breakdown data found for the selected filters."
            if not dashboard_data["table_data"] else ""
        ),
    }


@login_required
def dashboard_breakdown(request):
    user = request.user.username.lower()
    energy_type = _selected_energy_type(request)
    if energy_type not in {"wind", "solar"}:
        energy_type = "wind"

    # --- Find this user's breakdown tables
    with connection.cursor() as cursor:
        cursor.execute("SHOW TABLES;")
        db_tables = [row[0] for row in cursor.fetchall()]
    user_tables = _user_breakdown_tables_for_energy_type(
        db_tables,
        user,
        energy_type,
    )
    if energy_type == "wind":
        user_tables.extend(
            table
            for table in _user_wind_breakdown_tables(db_tables, user)
            if table.lower().endswith("_wind")
        )
    canonical_tables = [
        table for table in user_tables
        if table.lower().endswith("_breakdowndata")
    ]
    if canonical_tables:
        canonical_providers = {
            _breakdown_provider_from_table(table, user, energy_type)
            for table in canonical_tables
        }
        additional_legacy_tables = [
            table
            for table in user_tables
            if table.lower().endswith("_wind")
            and _breakdown_provider_from_table(table, user, "wind")
            and _breakdown_provider_from_table(table, user, "wind")
            not in canonical_providers
        ]
        context = _canonical_overall_breakdown_context(
            request,
            canonical_tables + additional_legacy_tables,
        )
        context["energy_type"] = energy_type
        return render(request, "dashboard_breakdown.html", context)

    table_names = [
        table for table in user_tables if table.lower().endswith("_wind")
    ]

    if not table_names:
        context = _build_breakdown_hours_dashboard_data({}, {}, {}, {}, {})
        return render(request, "dashboard_breakdown.html", {
            **context,
            "providers": [],
            "wtgs": [],
            "selected_providers": request.GET.getlist("provider"),
            "selected_wtgs": request.GET.getlist("wtg"),
            "date_from": request.GET.get("date_from", ""),
            "date_to": request.GET.get("date_to", ""),
            "energy_type": energy_type,
            "no_data": True,
            "no_data_msg": "No breakdown data found for your account.",
        })

    if len(table_names) > 1:
        provider_tables = [
            table for table in table_names
            if _breakdown_provider_from_table(table, user, "wind")
        ]
        if provider_tables:
            context = _canonical_overall_breakdown_context(
                request,
                provider_tables,
            )
            context["energy_type"] = energy_type
            return render(request, "dashboard_breakdown.html", context)

    table_name = sorted(table_names)[-1]

    # --- Get table columns
    with connection.cursor() as cursor:
        cursor.execute(f"SHOW COLUMNS FROM `{table_name}`;")
        cols = [r[0] for r in cursor.fetchall()]
    col_map = {c.lower(): c for c in cols}

    def _pick(col_map, *candidates):
        def normalize(s):
            return s.lower().replace(" ", "").replace(".", "").replace("_", "").replace("(", "").replace(")", "")
        norm_map = {normalize(k): k for k in col_map.keys()}
        for c in candidates:
            nc = normalize(c)
            if nc in norm_map:
                return norm_map[nc]
        return None

    # --- Auto map required columns
    col_oem = _pick(col_map, "oem", "provider", "manufacturer", "make", "client")
    col_customer = _pick(col_map, "customer name", "customer", "client")
    col_state = _pick(col_map, "state")
    col_site = _pick(col_map, "site", "location")
    col_wtg = _pick(col_map, "wtg", "loc no", "loc_no", "turbine", "wec")
    col_date = _pick(col_map, "date", "reading date", "entry date", "gen date", "generation date")

    if not col_wtg:
        context = _build_breakdown_hours_dashboard_data({}, {}, {}, {}, {})
        return render(request, "dashboard_breakdown.html", {
            **context,
            "providers": [],
            "wtgs": [],
            "selected_providers": request.GET.getlist("provider"),
            "selected_wtgs": request.GET.getlist("wtg"),
            "date_from": request.GET.get("date_from", ""),
            "date_to": request.GET.get("date_to", ""),
            "no_data": True,
            "no_data_msg": "No turbine identifier column found in the breakdown table.",
        })

    # --- Handle breakdown columns (Suzlon vs WindWorld)
    col_gf = _pick(col_map, "gf", "grid failure")
    col_fm = _pick(col_map, "fm", "force majeure")
    col_s = _pick(col_map, "s", "schedule", "scheduled services", "gs", "grid shutdown")
    col_u = _pick(col_map, "u", "unscheduled services", "unscheduled", "uptime", "avail")
    col_event_category = _pick(
        col_map, "event category", "event_category", "breakdown category", "category"
    )
    col_event_category_source = _pick(col_map, "event category source")
    col_rds_code = _pick(col_map, "rds code", "rds_code")
    col_duration = _pick(
        col_map, "duration hours", "duration_hrs", "breakdown hours", "duration"
    )
    category_columns = [
        column for column in (col_gf, col_fm, col_s, col_u) if column
    ]
    has_breakdown = bool(category_columns)

    # --- Filters
    f_providers = request.GET.getlist("provider")
    f_customer = request.GET.get("customer")
    f_state = request.GET.get("state")
    f_site = request.GET.get("site")
    f_wtgs = request.GET.getlist("wtg")
    f_date_from = request.GET.get("date_from")
    f_date_to = request.GET.get("date_to")

    filters = []
    params = []
    if f_providers and col_oem:
        placeholders = ", ".join(["%s"] * len(f_providers))
        filters.append(f"`{col_oem}` IN ({placeholders})")
        params.extend(f_providers)
    if f_customer and col_customer:
        filters.append(f"`{col_customer}` = %s")
        params.append(f_customer)
    if f_state and col_state:
        filters.append(f"`{col_state}` = %s")
        params.append(f_state)
    if f_site and col_site:
        filters.append(f"`{col_site}` = %s")
        params.append(f_site)
    if f_wtgs and col_wtg:
        placeholders = ", ".join(["%s"] * len(f_wtgs))
        filters.append(f"`{col_wtg}` IN ({placeholders})")
        params.extend(f_wtgs)
    if f_date_from and col_date:
        filters.append(f"`{col_date}` >= %s")
        params.append(f_date_from)
    if f_date_to and col_date:
        filters.append(f"`{col_date}` < DATE_ADD(%s, INTERVAL 1 DAY)")
        params.append(f_date_to)

    where_clause = "WHERE " + " AND ".join(filters) if filters else ""

    # --- Distincts for dropdown filters
    with connection.cursor() as cursor:
        distincts = {}
        for name, col in [
            ("providers", col_oem),
            ("customers", col_customer),
            ("states", col_state),
            ("sites", col_site),
            ("wtgs", col_wtg),
        ]:
            if col:
                cursor.execute(f"SELECT DISTINCT `{col}` FROM `{table_name}` ORDER BY `{col}`;")
                distincts[name] = [r[0] for r in cursor.fetchall() if r[0]]
            else:
                distincts[name] = []

    # --- Data aggregation
    legacy_incident_counts = defaultdict(int)
    legacy_monthly_hours = defaultdict(float)
    category_counts = defaultdict(int)
    category_hours = defaultdict(float)
    with connection.cursor() as cursor:
        if has_breakdown:
            label_col = col_oem or col_customer
            label_expression = f"`{label_col}`" if label_col else "'Unknown'"
            category_sums = [
                f"COALESCE(SUM(`{column}`), 0)" for column in category_columns
            ]
            cursor.execute(f"""
                SELECT {label_expression}, `{col_wtg}`,
                       {", ".join(category_sums)}
                FROM `{table_name}` {where_clause}
                GROUP BY {label_expression}, `{col_wtg}`;
            """, params)
            treemap_data = []
            category_keys = {
                col_gf: "gf",
                col_fm: "fm",
                col_s: "s",
                col_u: "u",
            }
            for row in cursor.fetchall():
                entry = {"oem": row[0] or "Unknown", "wtg": row[1]}
                for index, column in enumerate(category_columns, start=2):
                    entry[category_keys[column]] = float(row[index] or 0)
                for key in ("gf", "fm", "s", "u"):
                    entry.setdefault(key, 0)
                treemap_data.append(entry)

            cursor.execute(f"""
                SELECT {", ".join(f"COALESCE(SUM(`{column}`), 0)" for column in category_columns)}
                FROM `{table_name}` {where_clause};
            """, params)
            totals = cursor.fetchone()
            summary = dict.fromkeys(
                ("total_gf", "total_fm", "total_s", "total_u"), 0
            )
            for index, column in enumerate(category_columns):
                summary[f"total_{category_keys[column]}"] = float(totals[index] or 0)
                category_hours[category_keys[column]] = float(totals[index] or 0)

            count_expressions = [
                f"SUM(CASE WHEN COALESCE(`{column}`, 0) > 0 THEN 1 ELSE 0 END)"
                for column in category_columns
            ]
            cursor.execute(
                f"SELECT {', '.join(count_expressions)} "
                f"FROM `{table_name}` {where_clause}",
                params,
            )
            category_row_counts = cursor.fetchone() or ()
            for index, column in enumerate(category_columns):
                category_counts[category_keys[column]] = int(
                    category_row_counts[index] or 0
                )

            active_category_checks = [
                f"COALESCE(`{column}`, 0) > 0" for column in category_columns
            ]
            cursor.execute(
                f"""
                SELECT `{col_wtg}`,
                       SUM(CASE WHEN {" OR ".join(active_category_checks)}
                           THEN 1 ELSE 0 END)
                FROM `{table_name}` {where_clause}
                GROUP BY `{col_wtg}`
                """,
                params,
            )
            legacy_incident_counts.update({
                str(wtg): int(count or 0)
                for wtg, count in cursor.fetchall() if wtg is not None
            })

            if col_date:
                monthly_expression = (
                    " + ".join(f"COALESCE(`{column}`, 0)" for column in category_columns)
                )
                month_expression = f"DATE_FORMAT(`{col_date}`, '%%Y-%%m')"
                cursor.execute(
                    f"""
                    SELECT {month_expression}, SUM({monthly_expression})
                    FROM `{table_name}` {where_clause}
                    GROUP BY {month_expression}
                    """,
                    params,
                )
                for month, hours in cursor.fetchall():
                    if month:
                        legacy_monthly_hours[str(month)] += float(hours or 0)

        else:
            # --- WindWorld-style data with remarks ---
            col_remarks = _pick(col_map, "remarks", "remark", "observation", "comments", "remark(s)")
            treemap_data = []
            summary = {"total_gf": 0, "total_fm": 0, "total_s": 0, "total_u": 0}

            if col_remarks or col_event_category:
                def extract_hours(text):
                    if not text:
                        return 0
                    text = str(text).lower()
                    total = 0.0
                    for h, m in re.findall(r'(\d{1,2})[:](\d{1,2})\s*hrs?', text):
                        total += int(h) + int(m) / 60.0
                    if total == 0:
                        for h in re.findall(r'(\d{1,3})\s*hrs?\b', text):
                            total += int(h)
                    return round(total, 2)

                select_col_for_label = col_customer or col_oem or col_wtg
                date_expression = f"`{col_date}`" if col_date else "NULL"
                optional_expressions = [
                    f"`{column}`" if column else "NULL"
                    for column in (
                        col_event_category,
                        col_event_category_source,
                        col_rds_code,
                        col_duration,
                    )
                ]
                remarks_expression = f"`{col_remarks}`" if col_remarks else "NULL"
                cursor.execute(f"""
                    SELECT `{select_col_for_label}`, `{col_wtg}`,
                           {", ".join(optional_expressions)}, {remarks_expression},
                           {date_expression}
                    FROM `{table_name}` {where_clause};
                """, params)
                rows = cursor.fetchall()

                # --- Build raw list
                for row in rows:
                    label, wtg_val = row[:2]
                    category, category_source, rds_code, duration = row[2:6]
                    remarks, event_date = row[6:8]
                    code = classify_breakdown_display_category(
                        category=category,
                        category_source=category_source,
                        raw_remark=remarks,
                        rds_code=rds_code,
                        duration_hrs=duration,
                    )
                    remark_hours = extract_hours(remarks)
                    try:
                        duration_hours = parse_time_to_hours(duration)
                    except (TypeError, ValueError):
                        duration_hours = 0
                    hours = remark_hours or duration_hours or 1
                    category_counts[code] += 1
                    category_hours[code] += hours
                    summary[f"total_{code.lower()}"] += hours
                    if wtg_val is not None:
                        legacy_incident_counts[str(wtg_val)] += 1
                    parsed_date = parse_date_like(event_date)
                    if parsed_date:
                        month_key = parsed_date.strftime("%Y-%m")
                        legacy_monthly_hours[month_key] += hours

                    gf = fm = s = u = 0.0
                    if code == "GF":
                        gf = hours
                    elif code == "FM":
                        fm = hours
                    elif code == "S":
                        s = hours
                    else:
                        u = hours

                    treemap_data.append({
                        "oem": label or "Unknown",
                        "wtg": wtg_val,
                        "gf": round(gf, 2),
                        "fm": round(fm, 2),
                        "s": round(s, 2),
                        "u": round(u, 2),
                    })

                # ✅ Aggregate by WTG to avoid duplicate treemap blocks
                agg_map = {}
                for entry in treemap_data:
                    key = (entry["oem"], entry["wtg"])
                    if key not in agg_map:
                        agg_map[key] = entry
                    else:
                        agg_map[key]["gf"] += entry["gf"]
                        agg_map[key]["fm"] += entry["fm"]
                        agg_map[key]["s"] += entry["s"]
                        agg_map[key]["u"] += entry["u"]

                treemap_data = list(agg_map.values())

            else:
                # --- Simple fallback (if no remarks)
                label_col = col_customer or col_oem or col_wtg
                cursor.execute(f"""
                    SELECT `{label_col}`, `{col_wtg}`, SUM(`generation`)
                    FROM `{table_name}` {where_clause}
                    GROUP BY `{label_col}`, `{col_wtg}`;
                """, params)
                treemap_data = [
                    {"oem": r[0] or "Unknown", "wtg": r[1],
                     "gf": 0, "fm": 0, "s": 0, "u": 0, "generation": r[2] or 0}
                    for r in cursor.fetchall()
                ]
                summary = {"total_gf": 0, "total_fm": 0, "total_s": 0, "total_u": 0}

    # --- Context for template
    context = {
        "table_name": table_name,
        "treemap_data": json.dumps(treemap_data),
        "donut_data": json.dumps(treemap_data),
        "summary": summary,
        **distincts,
        "filters": {
            "provider": f_providers,
            "customer": f_customer,
            "state": f_state,
            "site": f_site,
            "wtg": f_wtgs,
            "date_from": f_date_from,
            "date_to": f_date_to,
        },
    }

    breakdown_hours = defaultdict(float)
    provider_by_wtg = {}
    cause_hours = {
        "Grid failure": float(summary.get("total_gf", 0) or 0),
        "Force majeure": float(summary.get("total_fm", 0) or 0),
        "Scheduled": float(summary.get("total_s", 0) or 0),
        "Unscheduled": float(summary.get("total_u", 0) or 0),
    }
    for row in treemap_data:
        if row.get("wtg") is None:
            continue
        wtg_key = str(row["wtg"])
        row_hours = sum(float(row.get(key, 0) or 0) for key in ("gf", "fm", "s", "u"))
        breakdown_hours[wtg_key] += row_hours
        if row.get("oem"):
            provider_by_wtg[wtg_key] = str(row["oem"])

    dashboard_data = _build_breakdown_hours_dashboard_data(
        breakdown_hours,
        legacy_incident_counts,
        provider_by_wtg,
        legacy_monthly_hours,
        cause_hours,
    )
    dashboard_data["category_cards"] = _build_breakdown_category_cards(
        category_counts,
        category_hours,
    )
    context.update(dashboard_data)
    context.update({
        "providers": distincts["providers"],
        "wtgs": distincts["wtgs"],
        "selected_providers": request.GET.getlist("provider"),
        "selected_wtgs": request.GET.getlist("wtg"),
        "date_from": f_date_from or "",
        "date_to": f_date_to or "",
        "no_data": not bool(dashboard_data["table_data"]),
        "no_data_msg": (
            "No breakdown data found for the selected filters."
            if not dashboard_data["table_data"] else ""
        ),
        "energy_type": energy_type,
    })

    return render(request, "dashboard_breakdown.html", context)














from django.shortcuts import render, redirect
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import connection
from datetime import datetime

from django.shortcuts import render, redirect
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import connection
from datetime import datetime

from django.shortcuts import render, redirect
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import connection
from datetime import datetime

from django.shortcuts import render, redirect
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import connection
  # ✅ safer import


@login_required
def Modifydata(request):
    energy = resolve_energy_context(request)
    user = request.user

    # --- Fetch all tables belonging to this user ---
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = DATABASE()
              AND table_name LIKE %s
        """, [f"{user.username}_%"])
        all_tables = [row[0] for row in cursor.fetchall()]

    tables = [
        t for t in all_tables
        if (energy == "solar" and "solar" in t.lower())
        or (energy == "wind" and "wind" in t.lower())
    ] or all_tables

    expected_tables = [{'name': t, 'label': t.replace('_', ' - ')} for t in tables]

    if request.method == "POST":
        table_name = request.POST.get('table_name')
        start_date = request.POST.get('start_date')
        end_date = request.POST.get('end_date')

        # --- Validation checks ---
        if not all([table_name, start_date, end_date]):
            messages.error(request, "⚠️ All fields are required.")
            return redirect('Modifydata')

        if table_name not in tables:
            messages.error(request, "❌ Invalid table selected.")
            return redirect('Modifydata')

        try:
            # --- Convert date strings to datetime.date objects ---
            start_dt = datetime.strptime(start_date, "%Y-%m-%d").date()
            end_dt = datetime.strptime(end_date, "%Y-%m-%d").date()

            if start_dt > end_dt:
                messages.error(request, "⚠️ Start date cannot be after end date.")
                return redirect('Modifydata')

            # --- Detect date column name dynamically ---
            with connection.cursor() as cursor:
                cursor.execute(f"SHOW COLUMNS FROM `{table_name}`;")
                columns = [row[0].lower() for row in cursor.fetchall()]

            date_col = None
            for candidate in ["tdate", "gen_date", "date"]:
                if candidate.lower() in columns:
                    date_col = candidate
                    break

            if not date_col:
                messages.error(request, "❌ No valid date column found in the selected table.")
                return redirect('Modifydata')

            # --- Perform delete operation ---
            with connection.cursor() as cursor:
                query = f"""
                    DELETE FROM `{table_name}`
                    WHERE `{date_col}` BETWEEN %s AND %s
                """
                cursor.execute(query, [start_date, end_date])
                rows_deleted = cursor.rowcount

            # --- Feedback message ---
            if rows_deleted > 0:
                messages.success(
                    request,
                    f"✅ Deleted {rows_deleted} rows from {table_name} "
                    f"between {start_date} and {end_date}."
                )
            else:
                messages.warning(
                    request,
                    f"⚠️ No rows found in {table_name} between {start_date} and {end_date}."
                )

            return redirect(f"/customer/Modifydata/?energy={energy}")

        except Exception as e:
            messages.error(request, f"❌ Error occurred: {str(e)}")
            return redirect(f"/customer/Modifydata/?energy={energy}")

    return render(request, 'Modifydata.html', {
        'expected_tables': expected_tables,
        'energy_type': energy,
        'base_template': get_base_template(energy),
    })





from datetime import date, timedelta, datetime
from django.utils.timezone import now

def auto_reset_completed_tasks(username=None):
    """
    Automatically reset completed monthly/quarterly/yearly checkpoints 
    when a new period starts.
    """
    from datetime import date
    today = date.today()

    with connection.cursor() as cursor:
        # Example: reset Monthly checkpoints older than 30 days
        cursor.execute(f"""
            UPDATE preventive_maintenance_with_wtg
            SET status='Pending', completed_on=NULL
            WHERE checkpoints_period='Monthly'
            AND status='Completed'
            AND completed_on IS NOT NULL
            AND completed_on <= DATE_SUB(CURDATE(), INTERVAL 30 DAY)
            {f"AND username='{username}'" if username else ""}
        """)

        # Quarterly reset example (older than 90 days)
        cursor.execute(f"""
            UPDATE preventive_maintenance_with_wtg
            SET status='Pending', completed_on=NULL
            WHERE checkpoints_period='Quarterly'
            AND status='Completed'
            AND completed_on IS NOT NULL
            AND completed_on <= DATE_SUB(CURDATE(), INTERVAL 90 DAY)
            {f"AND username='{username}'" if username else ""}
        """)

        # Yearly reset example (older than 365 days)
        cursor.execute(f"""
            UPDATE preventive_maintenance_with_wtg
            SET status='Pending', completed_on=NULL
            WHERE checkpoints_period='Yearly'
            AND status='Completed'
            AND completed_on IS NOT NULL
            AND completed_on <= DATE_SUB(CURDATE(), INTERVAL 365 DAY)
            {f"AND username='{username}'" if username else ""}
        """)

    print(f"🔁 Auto-reset executed for {username or 'all users'} ✅")




PM_TABLE_NAME = "preventive_maintenance_data"
PM_WTG_TABLE = "preventive_maintenance_with_wtg"

def ensure_wtg_table():
    """Ensure WTG table exists and unique constraint is correctly applied."""
    with connection.cursor() as cursor:
        cursor.execute("SHOW TABLES;")
        tables = [r[0] for r in cursor.fetchall()]

        if PM_WTG_TABLE not in tables:
            cursor.execute(f"""
                CREATE TABLE `{PM_WTG_TABLE}` (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    user_id INT,
                    username TEXT,
                    wtg_no TEXT,
                    site TEXT,
                    state TEXT,
                    energy_type TEXT,
                    mw TEXT,
                    checkpoints_period TEXT,
                    category TEXT,
                    sub_category TEXT,
                    duration TEXT,
                    status VARCHAR(50) NOT NULL DEFAULT 'Pending',
                    remarks TEXT,
                    completed_on DATE,
                    FOREIGN KEY (user_id) REFERENCES auth_user(id) ON DELETE CASCADE
                );
            """)

        # 🧹 Drop any old conflicting constraints
        for idx in ["unique_wtg_checkpoint", "unique_wtg_checkpoint_per_unit", "unique_wtg_checkpoint_final"]:
            try:
                cursor.execute(f"ALTER TABLE `{PM_WTG_TABLE}` DROP INDEX {idx};")
            except Exception:
                pass

        # 🔍 Remove internal duplicates automatically (same WTG + same checkpoint)
        try:
            cursor.execute(f"""
                DELETE t1 FROM `{PM_WTG_TABLE}` t1
                JOIN `{PM_WTG_TABLE}` t2
                ON t1.id > t2.id
                AND t1.username = t2.username
                AND t1.wtg_no = t2.wtg_no
                AND t1.category = t2.category
                AND t1.sub_category = t2.sub_category
                AND t1.duration = t2.duration
                AND t1.checkpoints_period = t2.checkpoints_period
                AND t1.mw = t2.mw;
            """)
        except Exception:
            pass

        # ✅ Add the final unique key
        try:
            cursor.execute(f"""
                ALTER TABLE `{PM_WTG_TABLE}`
                ADD UNIQUE KEY unique_wtg_checkpoint_final
                (`username`(50), `wtg_no`(50), `category`(100),
                 `sub_category`(100), `duration`(50),
                 `checkpoints_period`(50), `mw`(50));
            """)
        except Exception:
            pass

from django.contrib.auth.decorators import login_required
from django.shortcuts import render, redirect
from django.contrib import messages
from django.db import connection

PM_TABLE_NAME = "preventive_maintenance_data"
PM_WTG_TABLE = "preventive_maintenance_with_wtg"


@login_required
def my_preventive_maintenance(request):
    """
    User-side page: view, upload, and manage user's own preventive maintenance records.
    Also allows registering WTGs to create per-WTG checklists.
    """
    energy = resolve_energy_context(request)
    user = request.user
    username = user.username
    ensure_wtg_table()
    auto_reset_completed_tasks(request.user.username)

    # ------------------ REGISTER WTG ------------------ #
    if request.method == "POST" and request.POST.get("register_wtg") == "1":
        wtg_no = request.POST.get("wtg_no", "").strip()
        site = request.POST.get("site", "").strip()
        state = request.POST.get("state", "").strip()

        if not wtg_no or not site or not state:
            messages.error(request, "Please fill all WTG details.")
            return redirect("my_preventive_maintenance")

        try:
            # Fetch all user checkpoints from PM table
            with connection.cursor() as cursor:
                cursor.execute(f"""
                    SELECT energy_type, mw, checkpoints_period, category, sub_category, duration
                    FROM `{PM_TABLE_NAME}`
                    WHERE username = %s
                """, [username])
                rows = cursor.fetchall()

            if not rows:
                messages.warning(request, "No maintenance checkpoints found to copy.")
                return redirect("my_preventive_maintenance")

            # Insert each checkpoint — silently ignore duplicates
            with connection.cursor() as cursor:
                for r in rows:
                    energy_type, mw, period, category, sub_category, duration = r
                    cursor.execute(f"""
                        INSERT IGNORE INTO `{PM_WTG_TABLE}`
                        (user_id, username, wtg_no, site, state, energy_type, mw, checkpoints_period,
                         category, sub_category, duration, status)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'Pending')
                    """, [user.id, username, wtg_no, site, state,
                          energy_type, mw, period, category, sub_category, duration])

            messages.success(request, f"✅ WTG '{wtg_no}' registered successfully.")
        except Exception as e:
            messages.error(request, f"❌ Error registering WTG: {e}")

        return redirect("my_preventive_maintenance")

    # ------------------ FETCH USER RECORDS ------------------ #
    with connection.cursor() as cursor:
        cursor.execute(f"""
            SELECT id, category, sub_category, duration, checkpoints_period, mw, description, energy_type
            FROM `{PM_TABLE_NAME}`
            WHERE username = %s AND LOWER(COALESCE(energy_type, %s)) = %s
            ORDER BY id DESC
        """, [username, energy, energy])
        rows = cursor.fetchall()
        columns = [col[0] for col in cursor.description]
    records = [dict(zip(columns, r)) for r in rows]

    # ------------------ DELETE RECORD ------------------ #
    if request.method == "POST" and request.POST.get("delete_id"):
        delete_id = request.POST.get("delete_id")
        try:
            with connection.cursor() as cursor:
                cursor.execute(f"DELETE FROM `{PM_TABLE_NAME}` WHERE id=%s AND username=%s", [delete_id, username])
            messages.success(request, f"🗑️ Record {delete_id} deleted successfully.")
        except Exception as e:
            messages.error(request, f"❌ Delete failed: {e}")
        return redirect(f"/customer/my_preventive_maintenance?energy={energy}")

    # ------------------ EDIT RECORD ------------------ #
    if request.method == "POST" and request.POST.get("edit_id"):
        edit_id = request.POST.get("edit_id")
        cat = request.POST.get("edit_category")
        subcat = request.POST.get("edit_sub_category")
        dur = request.POST.get("edit_duration")
        desc = request.POST.get("edit_description")
        try:
            with connection.cursor() as cursor:
                cursor.execute(f"""
                    UPDATE `{PM_TABLE_NAME}`
                    SET category=%s, sub_category=%s, duration=%s, description=%s
                    WHERE id=%s AND username=%s
                """, [cat, subcat, dur, desc, edit_id, username])
            messages.success(request, f"✅ Record {edit_id} updated successfully.")
        except Exception as e:
            messages.error(request, f"❌ Update failed: {e}")
        return redirect(f"/customer/my_preventive_maintenance?energy={energy}")

    return render(request, "my_preventive_maintenance.html", {
        "records": records,
        "energy_type": energy,
        "base_template": get_base_template(energy),
    })








from django.contrib.auth.decorators import login_required
from django.shortcuts import render, redirect
from django.contrib import messages
from django.db import connection
from django.utils import timezone

from datetime import datetime, date, time, timedelta
from dateutil.relativedelta import relativedelta

PM_WTG_TABLE = "preventive_maintenance_with_wtg"


# ============================================================
# SAFE DATE → DATETIME CONVERSION
# ============================================================
def fix_datetime(dt):
    """Convert DATE → DATETIME and make timezone aware."""
    if isinstance(dt, date) and not isinstance(dt, datetime):
        dt = datetime.combine(dt, time.min)

    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt, timezone.get_current_timezone())

    return dt


# ============================================================
# REFRESH MAINTENANCE STATUS
# ============================================================
def refresh_pm_status(username):
    now = timezone.now()

    with connection.cursor() as cursor:
        cursor.execute(f"""
            SELECT id, completed_on, checkpoints_period, duration
            FROM `{PM_WTG_TABLE}`
            WHERE username=%s AND status='Completed'
        """, [username])
        rows = cursor.fetchall()

    for pm_id, completed_on, period, duration in rows:

        if not completed_on or not duration:
            continue

        # FIX CRITICAL ERROR
        completed_on = fix_datetime(completed_on)
        duration = float(duration)

        # ---- NEXT DUE CALCULATION ----
        if period == "Hourly":
            next_due = completed_on + timedelta(hours=duration)

        elif period == "Daily":
            days = int(duration)
            hours = (duration - days) * 24
            next_due = completed_on + timedelta(days=days, hours=hours)

        elif period == "Weekly":
            next_due = completed_on + timedelta(weeks=duration)

        elif period == "Monthly":
            next_due = completed_on + relativedelta(months=duration)

        elif period == "Quarterly":
            next_due = completed_on + relativedelta(months=3 * duration)

        elif period == "Yearly":
            next_due = completed_on + relativedelta(years=duration)

        else:
            continue

        # ---- UPDATE STATUS ----
        if now >= next_due:
            with connection.cursor() as cursor:
                cursor.execute(f"""
                    UPDATE `{PM_WTG_TABLE}`
                    SET status='Pending'
                    WHERE id=%s
                """, [pm_id])


# ============================================================
# HUMAN READABLE TIME
# ============================================================
def humanize_due_time(next_due):
    now = timezone.now()
    delta = next_due - now
    seconds = int(delta.total_seconds())
    overdue = seconds < 0
    seconds = abs(seconds)

    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60

    if days > 0:
        text = f"{days}d {hours}h"
    elif hours > 0:
        text = f"{hours}h {minutes}m"
    else:
        text = f"{minutes}m"

    return f"Overdue by {text}" if overdue else text


# ============================================================
# UPCOMING MAINTENANCE LIST
# ============================================================
def get_upcoming_maintenance(username, limit=10):
    now = timezone.now()
    upcoming = []

    with connection.cursor() as cursor:
        cursor.execute(f"""
            SELECT id, wtg_no, site, category, sub_category,
                   checkpoints_period, duration, completed_on
            FROM `{PM_WTG_TABLE}`
            WHERE username=%s
        """, [username])
        rows = cursor.fetchall()

    for row in rows:
        pm_id, wtg, site, cat, sub_cat, period, duration, completed_on = row

        if not completed_on or not duration:
            continue

        completed_on = fix_datetime(completed_on)
        duration = float(duration)

        # ---- NEXT DUE ----
        if period == "Hourly":
            next_due = completed_on + timedelta(hours=duration)

        elif period == "Daily":
            days = int(duration)
            hours = (duration - days) * 24
            next_due = completed_on + timedelta(days=days, hours=hours)

        elif period == "Weekly":
            next_due = completed_on + timedelta(weeks=duration)

        elif period == "Monthly":
            next_due = completed_on + relativedelta(months=duration)

        elif period == "Quarterly":
            next_due = completed_on + relativedelta(months=3 * duration)

        elif period == "Yearly":
            next_due = completed_on + relativedelta(years=duration)

        else:
            continue

        upcoming.append({
            "id": pm_id,
            "wtg": wtg,
            "site": site,
            "category": cat,
            "sub_category": sub_cat,
            "next_due": next_due,
            "due_in": humanize_due_time(next_due),
            "status": "Overdue" if next_due < now else "Upcoming"
        })

    upcoming.sort(key=lambda x: x["next_due"])
    return upcoming[:limit]


# ============================================================
# MAIN VIEW
# ============================================================
@login_required
def user_completed_maintenance(request):
    user = request.user
    username = user.username

    # AUTO-UPDATE STATUS
    refresh_pm_status(username)

    # FILTERS
    selected_energy = request.GET.get("energy_type")
    selected_mw = request.GET.get("mw")
    selected_period = request.GET.get("period")
    selected_site = request.GET.get("site")
    selected_wtg = request.GET.get("wtg_no")

    energy_types, mw_list, periods, sites, wtgs = [], [], [], [], []

    upcoming_pm = get_upcoming_maintenance(username, limit=10)

    with connection.cursor() as cursor:

        cursor.execute(
            f"SELECT DISTINCT energy_type FROM `{PM_WTG_TABLE}` WHERE username=%s",
            [username]
        )
        energy_types = [r[0] for r in cursor.fetchall() if r[0]]

        if selected_energy:
            cursor.execute(
                f"""SELECT DISTINCT mw FROM `{PM_WTG_TABLE}`
                    WHERE username=%s AND energy_type=%s""",
                [username, selected_energy]
            )
            mw_list = [r[0] for r in cursor.fetchall() if r[0]]

        if selected_energy and selected_mw:
            cursor.execute(
                f"""SELECT DISTINCT checkpoints_period FROM `{PM_WTG_TABLE}`
                    WHERE username=%s AND energy_type=%s AND mw=%s""",
                [username, selected_energy, selected_mw]
            )
            periods = [r[0] for r in cursor.fetchall() if r[0]]

        if selected_period:
            cursor.execute(
                f"""SELECT DISTINCT site FROM `{PM_WTG_TABLE}`
                    WHERE username=%s AND energy_type=%s AND mw=%s
                      AND checkpoints_period=%s""",
                [username, selected_energy, selected_mw, selected_period]
            )
            sites = [r[0] for r in cursor.fetchall() if r[0]]

        if selected_site:
            cursor.execute(
                f"""SELECT DISTINCT wtg_no FROM `{PM_WTG_TABLE}`
                    WHERE username=%s AND energy_type=%s AND mw=%s
                      AND checkpoints_period=%s AND site=%s""",
                [username, selected_energy, selected_mw, selected_period, selected_site]
            )
            wtgs = [r[0] for r in cursor.fetchall() if r[0]]

    # FETCH RECORDS
    records = []
    if all([selected_energy, selected_mw, selected_period, selected_site, selected_wtg]):
        with connection.cursor() as cursor:
            cursor.execute(f"""
                SELECT id, category, sub_category,
                       checkpoints_period, duration,
                       site, wtg_no, status, completed_on
                FROM `{PM_WTG_TABLE}`
                WHERE username=%s AND energy_type=%s AND mw=%s
                  AND checkpoints_period=%s AND site=%s AND wtg_no=%s
                ORDER BY category
            """, [
                username, selected_energy, selected_mw,
                selected_period, selected_site, selected_wtg
            ])

            cols = [c[0] for c in cursor.description]
            rows = cursor.fetchall()

            for r in rows:
                data = dict(zip(cols, r))

                if data["completed_on"]:
                    data["completed_on"] = fix_datetime(data["completed_on"])

                records.append(data)

    # MARK COMPLETE
    if request.method == "POST" and request.POST.get("complete_id"):
        complete_id = request.POST.get("complete_id")
        remarks = request.POST.get("remarks", "").strip()

        with connection.cursor() as cursor:
            cursor.execute(f"""
                UPDATE `{PM_WTG_TABLE}`
                SET status='Completed',
                    remarks=%s,
                    completed_on=%s
                WHERE id=%s AND username=%s
            """, [
                remarks, timezone.now(), complete_id, username
            ])

        messages.success(request, "Maintenance marked as completed.")
        return redirect("user_completed_maintenance")

    return render(request, "user_completed_maintenance.html", {
        "energy_types": energy_types,
        "mw_list": mw_list,
        "periods": periods,
        "sites": sites,
        "wtgs": wtgs,
        "records": records,
        "selected_energy": selected_energy,
        "selected_mw": selected_mw,
        "selected_period": selected_period,
        "selected_site": selected_site,
        "selected_wtg": selected_wtg,
        "upcoming_pm": upcoming_pm,
    })


from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.db import connection
from datetime import date

PM_WTG_TABLE = "preventive_maintenance_with_wtg"  # 🔧 replace with your actual table name


@login_required
def user_pm_report_dashboard(request):
    """User Preventive Maintenance Dashboard with ApexCharts and exportable reports."""
    energy = resolve_energy_context(request)
    base_template = get_base_template(energy)
    user = request.user
    username = user.username

    # ✅ Ensure preventive maintenance table exists
    with connection.cursor() as cursor:
        cursor.execute("SHOW TABLES;")
        tables = [r[0] for r in cursor.fetchall()]
    if PM_WTG_TABLE not in tables:
        return render(request, "user_pm_report_dashboard.html", {
            "error": "No preventive maintenance data found.",
            "energy_type": energy,
            "base_template": base_template,
        })

    with connection.cursor() as cursor:
        cursor.execute(f"SHOW COLUMNS FROM `{PM_WTG_TABLE}`")
        pm_cols = {r[0].lower() for r in cursor.fetchall()}

    energy_clause = " AND LOWER(COALESCE(energy_type, %s)) = %s" if "energy_type" in pm_cols else ""
    energy_params = [energy, energy] if "energy_type" in pm_cols else []

    # ✅ Fetch overall completed / pending counts
    with connection.cursor() as cursor:
        cursor.execute(f"""
            SELECT 
                SUM(CASE WHEN status='Completed' THEN 1 ELSE 0 END) AS completed,
                SUM(CASE WHEN status!='Completed' THEN 1 ELSE 0 END) AS pending
            FROM `{PM_WTG_TABLE}`
            WHERE username=%s{energy_clause}
        """, [username, *energy_params])
        row = cursor.fetchone()
        completed = row[0] or 0
        pending = row[1] or 0

    total = completed + pending
    completion_rate = round((completed / total) * 100, 1) if total > 0 else 0

    # ✅ WTG-wise completion stats
    with connection.cursor() as cursor:
        cursor.execute(f"""
            SELECT wtg_no,
                   SUM(CASE WHEN status='Completed' THEN 1 ELSE 0 END) AS completed,
                   SUM(CASE WHEN status!='Completed' THEN 1 ELSE 0 END) AS pending
            FROM `{PM_WTG_TABLE}`
            WHERE username=%s{energy_clause}
            GROUP BY wtg_no
        """, [username, *energy_params])
        wtg_stats = cursor.fetchall()

    wtg_labels = [r[0] for r in wtg_stats]
    wtg_completed = [r[1] for r in wtg_stats]
    wtg_pending = [r[2] for r in wtg_stats]

    # ✅ Time trend (by date)
    with connection.cursor() as cursor:
        cursor.execute(f"""
            SELECT DATE(completed_on), COUNT(*)
            FROM `{PM_WTG_TABLE}`
            WHERE username=%s AND status='Completed' AND completed_on IS NOT NULL{energy_clause}
            GROUP BY DATE(completed_on)
            ORDER BY DATE(completed_on)
        """, [username, *energy_params])
        trend_rows = cursor.fetchall()

    trend_dates = [str(r[0]) for r in trend_rows]
    trend_counts = [r[1] for r in trend_rows]

    # ✅ Fetch records for tabs (explicit columns)
    with connection.cursor() as cursor:
        # --- Completed ---
        cursor.execute(f"""
            SELECT wtg_no, site, category, status, completed_on, remarks
            FROM `{PM_WTG_TABLE}`
            WHERE username=%s AND status='Completed'{energy_clause}
            ORDER BY completed_on DESC
        """, [username, *energy_params])
        completed_records = [
            dict(zip([c[0] for c in cursor.description], r)) for r in cursor.fetchall()
        ]

        # --- Pending ---
        cursor.execute(f"""
            SELECT wtg_no, site, category, status
            FROM `{PM_WTG_TABLE}`
            WHERE username=%s AND (status!='Completed' OR status IS NULL){energy_clause}
        """, [username, *energy_params])
        pending_records = [
            dict(zip([c[0] for c in cursor.description], r)) for r in cursor.fetchall()
        ]

        # --- All Records ---
        cursor.execute(f"""
            SELECT wtg_no, site, category, status, completed_on
            FROM `{PM_WTG_TABLE}`
            WHERE username=%s{energy_clause}
        """, [username, *energy_params])
        all_records = [
            dict(zip([c[0] for c in cursor.description], r)) for r in cursor.fetchall()
        ]

    # ✅ Render final dashboard
    return render(request, "user_pm_report_dashboard.html", {
        "completed": completed,
        "pending": pending,
        "completion_rate": completion_rate,
        "wtg_labels": wtg_labels,
        "wtg_completed": wtg_completed,
        "wtg_pending": wtg_pending,
        "trend_dates": trend_dates,
        "trend_counts": trend_counts,
        "completed_records": completed_records,
        "pending_records": pending_records,
        "all_records": all_records,
        "energy_type": energy,
        "base_template": base_template,
    })





import pandas as pd
from django.shortcuts import render
from django.db import connection
from django.contrib.auth.decorators import login_required
from django.core.mail import send_mail
from django.conf import settings
from .ml_utils import BreakdownMLAnalyzer
import pandas as pd
from django.shortcuts import render
from django.db import connection
from django.contrib.auth.decorators import login_required
from django.conf import settings
from django.core.mail import send_mail
from .ml_utils import BreakdownMLAnalyzer

import pandas as pd
from django.shortcuts import render
from django.db import connection
from django.contrib.auth.decorators import login_required
from .ml_utils import BreakdownMLAnalyzer


import pandas as pd
from django.shortcuts import render
from django.db import connection
from django.contrib.auth.decorators import login_required
from .ml_utils import BreakdownMLAnalyzer
import pandas as pd
from django.shortcuts import render
from django.db import connection
from django.contrib.auth.decorators import login_required
from .ml_utils import BreakdownMLAnalyzer
import pandas as pd
from django.shortcuts import render
from django.db import connection
from django.contrib.auth.decorators import login_required
from .ml_utils import BreakdownMLAnalyzer
from core.models import UploadMetadata
import pandas as pd
from django.shortcuts import render
from django.db import connection
from django.contrib.auth.decorators import login_required
from .ml_utils import BreakdownMLAnalyzer


from django.shortcuts import render
from django.db import connection
from django.contrib.auth.decorators import login_required
import pandas as pd
from .ml_utils import (
    EXTENDED_BREAKDOWN_THRESHOLDS,
    BreakdownMLAnalyzer,
    build_consecutive_breakdown_episodes,
    detect_extended_breakdowns,
)
from .recurrence_risk import (
    RISK_TIERS,
    analyze_recurrence_risk,
    filter_recurrence_events,
    natural_sort_key,
    summarize_recurrence_details,
    summarize_risk_groups,
    summarize_wtg_risk,
)
from .predictive_analysis import (
    REGRESSION_TARGETS,
    analyze_predictive_failures,
    build_prescriptive_visualizations,
)
from .solar_analysis import (
    build_solar_breakdown_episodes,
    build_solar_prescriptions,
    build_solar_visualization_context,
    calculate_solar_financial_exposure,
    filter_solar_reliability_episodes,
    filter_solar_repeated_episodes,
    solar_equipment_unit,
    solar_dataset_end_date_for,
    solar_dataset_end_dates,
    summarize_solar_episodes,
)
from .models import PrescriptiveWorkOrder
from django.core.cache import cache


def _safe_view_cache_get(key):
    try:
        return cache.get(key)
    except Exception:
        return None


def _safe_view_cache_set(key, value, timeout=300):
    try:
        cache.set(key, value, timeout=timeout)
    except Exception:
        pass


@login_required
def breakdown_analysis(request):
    return _breakdown_analysis(request)


@login_required
def solar_breakdown_analysis(request):
    return _breakdown_analysis(request, energy_type_override="solar")


@login_required
def recurrence_risk(request):
    return _breakdown_analysis(request, recurrence_only=True)


@login_required
def solar_recurrence_risk(request):
    return _breakdown_analysis(
        request,
        recurrence_only=True,
        energy_type_override="solar",
    )


@login_required
def predictive_analysis(request):
    return _breakdown_analysis(request, default_btype="predictive")


@login_required
def solar_predictive_analysis(request):
    return _breakdown_analysis(
        request,
        default_btype="predictive",
        energy_type_override="solar",
    )


@login_required
def prescriptive_analysis(request):
    return _breakdown_analysis(request, default_btype="prescriptive")


@login_required
def solar_prescriptive_analysis(request):
    return _breakdown_analysis(
        request,
        default_btype="prescriptive",
        energy_type_override="solar",
    )


def _bd_alerts_cache_key(request):
    session_key = getattr(getattr(request, "session", None), "session_key", None) or "anon"
    user_id = getattr(getattr(request, "user", None), "pk", None) or "anon"
    return f"bd_alerts:{user_id}:{session_key}"


def _store_bd_alerts(request, alerts):
    """Store large alert lists in server cache instead of bloating the DB session row."""
    import logging
    from django.core.cache import cache

    if hasattr(request, "session") and "bd_alerts" in request.session:
        request.session.pop("bd_alerts", None)
    try:
        cache.set(_bd_alerts_cache_key(request), alerts, timeout=3600)
    except Exception:
        logging.getLogger(__name__).exception(
            "Failed to cache bd_alerts for user=%s", getattr(request.user, "username", "")
        )


def _get_bd_alerts(request):
    import logging
    from django.core.cache import cache

    try:
        cached = cache.get(_bd_alerts_cache_key(request))
        if cached is not None:
            return cached
    except Exception:
        logging.getLogger(__name__).exception(
            "Failed to read bd_alerts cache for user=%s", getattr(request.user, "username", "")
        )
    return request.session.get("bd_alerts", [])


def _selected_energy_type(request, default="wind"):
    session = getattr(request, "session", None)
    selected = session.get("selected_energy_type") if session is not None else None
    if selected not in {"wind", "solar"}:
        selected = request.GET.get("energy_type")
    selected = (selected or default).strip().lower()
    selected = selected if selected in {"wind", "solar"} else default
    if session is not None and session.get("selected_energy_type") != selected:
        session["selected_energy_type"] = selected
    return selected


def _breakdown_analysis_cache_key(
    username,
    table_names,
    analysis_variant,
    cache_namespace,
):
    import hashlib
    from django.db.models import Max
    from accounts.models import BreakdownClassificationJob

    ordered_tables = tuple(sorted(table_names))
    modified_by_table = dict(
        UploadMetadata.objects.filter(table_name__in=ordered_tables)
        .order_by("table_name")
        .values_list("table_name", "last_modified")
    )
    upload_versions = tuple(
        (table, str(modified_by_table.get(table, "")))
        for table in ordered_tables
    )
    latest_classification_update = (
        BreakdownClassificationJob.objects.filter(
            table_name__in=ordered_tables
        ).aggregate(latest=Max("updated_at"))["latest"]
    )
    version = (
        username,
        ordered_tables,
        upload_versions,
        str(latest_classification_update or ""),
        analysis_variant,
    )
    digest = hashlib.sha256(repr(version).encode("utf-8")).hexdigest()
    return f"{cache_namespace}:{digest}"


def _predictive_analysis_cache_key(
    username,
    table_names,
    regression_target,
    energy_type="wind",
    analysis_variant="predictive",
    selected_filters=None,
):
    scope_filters = tuple(sorted((selected_filters or {}).items()))
    return _breakdown_analysis_cache_key(
        username,
        table_names,
        (analysis_variant, energy_type, regression_target, scope_filters),
        "predictive-analysis",
    )


def _recurrence_analysis_cache_key(
    username,
    table_names,
    selected_filters,
    energy_type="wind",
):
    analysis_variant = (
        (
            "recurrence_provider_table_source_v2_solar_visualizations_v1_solar_filter_bar_v3",
            tuple(sorted(selected_filters.items())),
        )
        if energy_type == "solar"
        else (
            "recurrence_provider_table_source_v2",
            tuple(sorted(selected_filters.items())),
        )
    )
    return _breakdown_analysis_cache_key(
        username,
        table_names,
        analysis_variant,
        "recurrence-analysis",
    )


def _merge_solar_filter_values(
    primary_vals,
    secondary_vals=None,
    normalize_token=False,
):
    seen = {}
    for seq in (primary_vals or [], secondary_vals or []):
        for raw in seq:
            if raw is None or pd.isna(raw):
                continue
            val = str(raw).strip()
            if not val or val.casefold() in {"none", "null", "nan", "nat", "-"}:
                continue
            key = (
                re.sub(r"[^a-z0-9]+", "", val.casefold())
                if normalize_token
                else val.casefold()
            )
            if key not in seen:
                seen[key] = val
    return sorted(seen.values(), key=natural_sort_key)


def _solar_filter_options_for_request(request):
    """Fetch unified Solar filter options safely without touching DB in SimpleTestCase mocks."""
    user = getattr(request, "user", None)
    if not getattr(user, "is_authenticated", False):
        return {}
    try:
        from solardashboard.data_service import get_solar_filter_options
        return get_solar_filter_options(user) or {}
    except Exception:
        return {}


def _solar_state_lookup_for_request(request):
    """Fetch site/location/customer -> state lookup safely when authenticated."""
    user = getattr(request, "user", None)
    if not getattr(user, "is_authenticated", False):
        return {}, {}
    try:
        from solardashboard.data_service import _load_solar_state_lookup
        by_loc, by_customer, _ = _load_solar_state_lookup(user)
        return by_loc or {}, by_customer or {}
    except Exception:
        return {}, {}


def _build_solar_breakdown_filters(
    request,
    df,
    generation_history,
    selected_multi_filters,
):
    solar_opts = _solar_filter_options_for_request(request)
    gen_sites = (
        generation_history["site"].tolist()
        if isinstance(generation_history, pd.DataFrame) and "site" in generation_history
        else []
    )
    gen_locs = (
        generation_history["location"].tolist()
        if isinstance(generation_history, pd.DataFrame) and "location" in generation_history
        else []
    )
    df_providers = df["provider"].tolist() if "provider" in df else []
    df_customers = df["customer"].tolist() if "customer" in df else []
    df_states = df["state"].tolist() if "state" in df else []
    df_sites = (
        df["plant_site"].tolist()
        if "plant_site" in df
        else (df["site"].tolist() if "site" in df else [])
    )
    df_locs = (
        df["solar_location"].tolist()
        if "solar_location" in df
        else (df["parent_site"].tolist() if "parent_site" in df else [])
    )

    return {
        "providers": _merge_solar_filter_values(solar_opts.get("providers"), df_providers),
        "customers": _merge_solar_filter_values(solar_opts.get("customers"), df_customers),
        "states": _merge_solar_filter_values(solar_opts.get("states"), df_states),
        "sites": _merge_solar_filter_values(solar_opts.get("sites"), [*gen_sites, *df_sites]),
        "locations": _merge_solar_filter_values(
            solar_opts.get("locations"),
            [*gen_locs, *df_locs],
            normalize_token=True,
        ),
        "selected_providers": selected_multi_filters.get("provider", []),
        "selected_customers": selected_multi_filters.get("customer", []),
        "selected_states": selected_multi_filters.get("state", []),
        "selected_sites": selected_multi_filters.get("site", []),
        "selected_locations": selected_multi_filters.get("location", []),
    }


def _normalize_solar_generation_breakdown_rows(table_df):
    """Expand a non-_breakdowndata Solar generation table (like *_suzlon_solar) into breakdown rows."""
    from accounts.breakdown_event_category import normalize_event_category
    from accounts.breakdown_mapping import (
        SOLAR_EVENT_CATEGORY_FIELDS,
        _allocate_solar_duration,
        _solar_explicit_actual_hours,
        _solar_fault_duration_weights,
        _solar_labelled_actual_hours,
        _solar_sub_asset_from_remarks,
        _split_solar_compound_remarks,
        is_solar_non_event_remark,
        normalize_solar_location_id,
    )

    category_cols = [
        (col, SOLAR_EVENT_CATEGORY_FIELDS[canonical])
        for col, canonical in (
            ("gf", "event_category_gf"),
            ("fm", "event_category_fm"),
            ("s", "event_category_s"),
            ("u", "event_category_u"),
        )
        if col in table_df.columns
    ]
    expanded_rows = []
    for _, row_series in table_df.iterrows():
        row = row_series.to_dict()
        remarks = str(row.get("breakdown_remarks") or "").strip()
        weather = row.get("weather_condition")
        per_cat = {
            code: float(parse_time_to_hours(row.get(col)) or 0.0)
            for col, code in category_cols
        }
        non_event_tokens = {"", "-", "na", "n/a", "nil", "none", "no", "no breakdown", "no b/d"}
        has_remark_text = (
            bool(remarks)
            and remarks.casefold() not in non_event_tokens
            and not is_solar_non_event_remark(remarks)
        )
        positive_cats = [(code, hrs) for code, hrs in per_cat.items() if hrs > 0]
        if not positive_cats:
            if not has_remark_text:
                continue
            positive_cats = [("U", 0.0)]

        base_location = (
            normalize_solar_location_id(row.get("parent_site"))
            or normalize_solar_location_id(row.get("loc_no"))
            or normalize_solar_location_id(row.get("site"))
        )
        if not has_remark_text:
            cat_labels = {"GF": "Grid Fault", "FM": "Force Majeure", "S": "Scheduled Shutdown", "U": "Unscheduled Breakdown"}
            fault_remarks = [cat_labels.get(positive_cats[0][0], "Breakdown")]
        else:
            fault_remarks = _split_solar_compound_remarks(remarks)

        fault_sub_assets = [_solar_sub_asset_from_remarks(r) for r in fault_remarks]
        fault_weights = _solar_fault_duration_weights(fault_remarks)
        explicit_durations = [_solar_explicit_actual_hours(r) for r in fault_remarks]

        for category_code, duration in positive_cats:
            labelled_actual = _solar_labelled_actual_hours(remarks) if has_remark_text else None
            if labelled_actual is not None:
                actual_duration = labelled_actual
            elif all(d is not None for d in explicit_durations):
                actual_duration = sum(explicit_durations)
            else:
                actual_duration = duration

            capacity_shares = _allocate_solar_duration(duration, fault_weights)
            actual_shares = _allocate_solar_duration(actual_duration, fault_weights)
            event_category = normalize_event_category(category_code)
            if category_code == "U" and duration >= 12:
                event_category = "FORCED_MAJOR"

            for fault_remark, sub_asset, cap_hrs, act_hrs in zip(
                fault_remarks, fault_sub_assets, capacity_shares, actual_shares
            ):
                expanded = row.copy()
                full_sub_asset = (
                    f"{base_location}_{sub_asset or 'PLANT'}"
                    if base_location
                    else (row.get("loc_no") or "PLANT")
                )
                expanded["parent_site"] = base_location or row.get("parent_site")
                expanded["sub_asset_id"] = full_sub_asset
                expanded["loc_no"] = full_sub_asset
                expanded["breakdown_remarks"] = fault_remark
                expanded["raw_remark"] = fault_remark
                expanded["event_category"] = event_category
                expanded["event_category_source"] = category_code
                expanded["duration_hrs"] = cap_hrs
                expanded["capacity_weighted_hrs"] = cap_hrs
                expanded["actual_equipment_hrs"] = act_hrs
                expanded_rows.append(expanded)

    if not expanded_rows:
        return table_df.iloc[0:0].copy()
    return pd.DataFrame(expanded_rows)


def _display_recurrence_filter_value(value):
    if value is None or pd.isna(value) or not str(value).strip():
        return "Unknown"
    return str(value).strip()


def _build_analysis_scope_filters(
    events,
    selected_filters,
    provider_options=None,
):
    labels = {
        "provider": "OEM / Provider",
        "site": "Site",
        "state": "State",
    }
    if "equipment_unit" in events.columns:
        labels["equipment_unit"] = "Equipment Unit"
    scope_filters = []
    for field, label in labels.items():
        if field in events.columns:
            values = events[field].dropna().astype(str).str.strip()
            option_values = {value for value in values if value}
            has_missing = (
                events[field].isna().any()
                or events[field].astype(str).str.strip().eq("").any()
            )
        else:
            option_values = set()
            has_missing = True

        if field == "provider":
            option_values.update(
                str(value).strip()
                for value in (provider_options or [])
                if value and str(value).strip()
            )
        options = sorted(option_values, key=natural_sort_key)
        option_items = [
            {"value": value, "label": value}
            for value in options
        ]
        if has_missing:
            option_items.insert(
                0,
                {"value": "__missing__", "label": "Unknown / Not provided"},
            )
        scope_filters.append({
            "name": field,
            "label": label,
            "selected": selected_filters.get(field, ""),
            "options": option_items,
        })
    return scope_filters


def _apply_analysis_scope_filters(events, selected_filters):
    filtered = events.copy()
    for field in ("provider", "site", "state"):
        if field not in filtered.columns:
            filtered[field] = pd.NA
    return filter_recurrence_events(filtered, selected_filters)


def _attach_predictive_component_names(events, energy_type):
    result = events.copy()
    taxonomy_fields = (
        "subsystem_name",
        "system_name",
        "standard_component",
    )
    for field in taxonomy_fields:
        if field not in result:
            result[field] = pd.NA
        result[field] = result[field].replace("", pd.NA)
        placeholders = result[field].astype("string").str.strip().str.casefold().isin({
            "uncategorized",
            "uncategorised",
            "unknown",
            "unmapped",
            "unmapped remark",
            "unclassified",
        })
        if energy_type == "solar":
            raw_code = (
                result["rds_code"].astype("string").str.strip()
                if "rds_code" in result
                else pd.Series(pd.NA, index=result.index, dtype="string")
            )
            placeholders |= result[field].astype("string").str.fullmatch(
                r"[A-Za-z]{2,5}\d{2,4}",
                na=False,
            ) | result[field].astype("string").str.strip().eq(raw_code)
        result.loc[placeholders, field] = pd.NA

    if "rds_code" not in result:
        return result
    rds_codes = result["rds_code"].dropna().astype(str).str.strip().unique()
    if len(rds_codes) == 0:
        return result

    from accounts.models import RDSCatalog

    catalog = {
        code: {
            "subsystem_name": subsystem,
            "system_name": system,
            "standard_component": component,
        }
        for code, subsystem, system, component in RDSCatalog.objects.filter(
            energy_type=energy_type,
            rds_code__in=rds_codes,
        ).values_list(
            "rds_code",
            "subsystem_name",
            "system_name",
            "standard_component",
        )
    }
    for field in taxonomy_fields:
        mapped_values = result["rds_code"].map(
            lambda code: catalog.get(str(code).strip(), {}).get(field)
        )
        result[field] = result[field].where(result[field].notna(), mapped_values)
    return result


def _safe_csv_text(value):
    text = "" if value is None else str(value)
    if text.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + text
    return text


def _predictive_analysis_csv_response(analysis, energy_type):
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = (
        f'attachment; filename="predictive_analysis_{energy_type}.csv"'
    )
    response.write("\ufeff")
    writer = csv.writer(response)
    regression_header = analysis.get("regression_label", "Predicted value")
    regression_unit = analysis.get("regression_unit")
    if regression_unit:
        regression_header = f"{regression_header} ({regression_unit})"
    writer.writerow([
        "Asset / WTG",
        "Provider",
        "Site",
        "Component / system",
        "Latest failure date",
        "Failures in past 90 days",
        "30-day failure probability (%)",
        regression_header,
    ])
    for prediction in analysis.get("predictions", []):
        probability = prediction.get("probability_percent")
        predicted_value = prediction.get("predicted_value")
        writer.writerow([
            _safe_csv_text(prediction.get("asset")),
            _safe_csv_text(prediction.get("provider")),
            _safe_csv_text(prediction.get("site") or "Not recorded"),
            _safe_csv_text(prediction.get("component") or "Unclassified component"),
            _safe_csv_text(prediction.get("date")),
            prediction.get("failures_last_90d", ""),
            probability if probability is not None else "Not available",
            predicted_value if predicted_value is not None else "Not available",
        ])
    return response


def _prescriptive_analysis_csv_response(analysis, energy_type):
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = (
        f'attachment; filename="prescriptive_analysis_{energy_type}.csv"'
    )
    response.write("\ufeff")
    writer = csv.writer(response)

    if energy_type == "solar":
        writer.writerow([
            "Equipment item",
            "Provider",
            "Component",
            "Weather trigger",
            "Recommended O&M action",
            "Potential savings (INR)",
            "Target completion",
            "Risk score",
        ])
        for work_order in analysis.get("work_orders", []):
            savings = work_order.get("avoidable_loss_inr")
            writer.writerow([
                _safe_csv_text(work_order.get("asset")),
                _safe_csv_text(work_order.get("provider")),
                _safe_csv_text(
                    work_order.get("component")
                    or "Unclassified component"
                ),
                _safe_csv_text(
                    work_order.get("weather_trigger") or "Not established"
                ),
                _safe_csv_text(work_order.get("recommendation")),
                savings if savings is not None else "Unavailable",
                _safe_csv_text(work_order.get("target_sla")),
                work_order.get("risk_index", ""),
            ])
        return response

    regression_header = analysis.get("regression_label", "Predicted value")
    regression_unit = analysis.get("regression_unit")
    if regression_unit:
        regression_header = f"{regression_header} ({regression_unit})"
    writer.writerow([
        "Asset / WTG",
        "Provider",
        "Component",
        "Latest failure date",
        "30-day failure probability (%)",
        regression_header,
        "Estimated repair downtime (hours)",
        "Prescriptive recommendation",
    ])
    high_risk_threshold = analysis.get("high_risk_threshold", 0.7)
    for prediction in analysis.get("predictions", []):
        probability = prediction.get("probability")
        if probability is None:
            recommendation = "Review component history; risk score unavailable."
        elif probability >= high_risk_threshold:
            recommendation = (
                "Prioritize inspection and prepare corrective maintenance."
            )
        elif probability >= 0.4:
            recommendation = (
                "Schedule condition monitoring and a preventive inspection."
            )
        else:
            recommendation = "Continue routine monitoring and standard maintenance."
        probability_percent = prediction.get("probability_percent")
        predicted_value = prediction.get("predicted_value")
        downtime = prediction.get("predicted_mttr_hrs")
        writer.writerow([
            _safe_csv_text(prediction.get("asset")),
            _safe_csv_text(prediction.get("provider")),
            _safe_csv_text(
                prediction.get("component") or "Unclassified component"
            ),
            _safe_csv_text(prediction.get("date")),
            probability_percent if probability_percent is not None else "Not available",
            predicted_value if predicted_value is not None else "Not available",
            downtime if downtime is not None else "Not available",
            _safe_csv_text(recommendation),
        ])
    return response


def _fill_missing_solar_scope_column(df, column, fallback):
    if column not in df:
        df[column] = fallback
        return

    missing = (
        df[column].isna()
        | (df[column].astype(str).str.strip() == "")
    )
    if missing.any():
        df[column] = df[column].astype(object)
        df.loc[missing, column] = fallback.loc[missing]


def _breakdown_analysis(
    request,
    recurrence_only=False,
    default_btype=None,
    energy_type_override=None,
):
    username = request.user.username.lower().strip()
    if energy_type_override is not None:
        energy_type = energy_type_override
        if request.session.get("selected_energy_type") != energy_type:
            request.session["selected_energy_type"] = energy_type
    else:
        energy_type = _selected_energy_type(request)
    if energy_type not in {"wind", "solar"}:
        return render(
            request,
            "breakdown_analysis.html",
            {
                "alerts": [],
                "chart_data": {},
                "error_msg": "Select either Wind or Solar energy type.",
                "energy_type": "wind",
            },
        )
    btype = (
        "recurrence"
        if recurrence_only
        else default_btype or request.GET.get("btype", "repetitive")
    )
    scope_filter_fields = ("provider", "site", "state")
    if energy_type == "solar":
        scope_filter_fields += ("equipment_unit",)
    selected_scope_filters = {
        field: request.GET.get(field, "").strip()
        for field in scope_filter_fields
    }
    scope_filter_context = {"scope_filters": []}
    threshold_options = {
        option["value"]: option
        for option in EXTENDED_BREAKDOWN_THRESHOLDS
    }
    threshold_filter = request.GET.get("threshold", "p90")
    if btype == "extended" and threshold_filter not in threshold_options:
        threshold_filter = "p90"
    threshold_context = {}
    if btype == "extended":
        threshold_context = {
            "threshold_options": EXTENDED_BREAKDOWN_THRESHOLDS,
            "threshold_filter": threshold_filter,
            "threshold_display": threshold_options[threshold_filter]["display"],
        }
    template_prefix = "solar_" if energy_type_override == "solar" else ""
    if btype == "predictive":
        template_name = f"{template_prefix}predictive_analysis.html"
    elif btype == "prescriptive":
        template_name = f"{template_prefix}prescriptive_analysis.html"
    elif recurrence_only and energy_type_override == "solar":
        template_name = "solar_recurrence_risk.html"
    else:
        template_name = f"{template_prefix}breakdown_analysis.html"
    table_name = None

    # -----------------------------------------------
    # 1️⃣ FETCH ALL TABLES
    # -----------------------------------------------
    with connection.cursor() as cursor:
        cursor.execute("SHOW TABLES;")
        all_rows = cursor.fetchall()

    all_tables = [str(r[0]).strip() for r in all_rows]

    # Filter only this user's breakdown tables (fall back to legacy energy tables if needed)
    user_break_tables = _user_breakdown_tables_for_energy_type(
        all_tables,
        username,
        energy_type,
    )
    if energy_type == "solar":
        user_prefix = f"{username}_"
        existing_lower = {table.lower() for table in user_break_tables}
        extra_solar_tables = [
            table for table in all_tables
            if table.lower().startswith(user_prefix)
            and table.lower().endswith("_solar")
            and f"{table.lower()}_breakdowndata" not in existing_lower
        ]
        if extra_solar_tables:
            user_break_tables = [*user_break_tables, *extra_solar_tables]
    if not user_break_tables:
        user_prefix = f"{username}_"
        energy_suffix = f"_{energy_type}"
        user_break_tables = [
            table for table in all_tables
            if table.lower().startswith(user_prefix)
            and table.lower().endswith(energy_suffix)
        ]
    if not user_break_tables and (
        getattr(request.user, "is_superuser", False)
        or getattr(request.user, "is_staff", False)
    ):
        user_break_tables = [
            table for table in all_tables
            if table.lower().endswith(f"_{energy_type}_breakdowndata")
        ]

    if not user_break_tables:
        return render(request, template_name, {
            "alerts": [],
            "chart_data": {},
            "error_msg": f"No breakdown table found for user '{username}'.",
            "btype": btype,
            "energy_type": energy_type,
            **threshold_context,
        })

    table_name = _latest_breakdown_table(user_break_tables)
    analysis_tables = (
        user_break_tables
        if btype in {
            "repetitive",
            "extended",
            "predictive",
            "prescriptive",
            "recurrence",
        }
        else [table_name]
    )
    cache_source_tables = list(analysis_tables)
    if energy_type == "solar":
        available_tables = {table.lower(): table for table in all_tables}
        cache_source_tables.extend(
            available_tables[table[:-len("_breakdowndata")].lower()]
            for table in analysis_tables
            if table.lower().endswith("_breakdowndata")
            and table[:-len("_breakdowndata")].lower() in available_tables
        )
    cache_source_tables = sorted(set(cache_source_tables))
    breakdown_cache_key = None
    if btype in {"repetitive", "extended"}:
        breakdown_cache_key = _breakdown_analysis_cache_key(
            username,
            cache_source_tables,
            (
                "breakdown-dashboard-v7-provider-table-source-solar-live-rds-v3",
                energy_type,
                btype,
                tuple(sorted(
                    (key, tuple(values))
                    for key, values in request.GET.lists()
                )),
            ),
            "breakdown-dashboard",
        )
        cached_dashboard = _safe_view_cache_get(breakdown_cache_key)
        if cached_dashboard is not None:
            _store_bd_alerts(request, cached_dashboard["all_alerts"])
            return render(
                request,
                template_name,
                cached_dashboard["context"],
            )

    recurrence_cache_key = None
    recurrence_filter_fields = (
        ("provider", "site", "state", "equipment_unit")
        if energy_type == "solar"
        else ("provider", "site", "state", "loc_no")
    )
    selected_recurrence_filters = {
        field: request.GET.get(field, "").strip()
        for field in recurrence_filter_fields
    }
    if btype == "recurrence":
        recurrence_variant_filters = (
            {
                key: tuple(values)
                for key, values in request.GET.lists()
            }
            if energy_type == "solar"
            else selected_recurrence_filters
        )
        recurrence_cache_key = _recurrence_analysis_cache_key(
            username,
            cache_source_tables,
            recurrence_variant_filters,
            energy_type=energy_type,
        )
        cached_context = _safe_view_cache_get(recurrence_cache_key)
        if cached_context is not None:
            _store_bd_alerts(request, cached_context["alerts"])
            return render(request, template_name, cached_context)

    predictive_cache_key = None
    regression_target = None
    if btype in {"predictive", "prescriptive"}:
        regression_target = request.GET.get("target", "next_tbf_days")
        if regression_target not in REGRESSION_TARGETS:
            return render(request, template_name, {
                "error_msg": "Select a supported prediction target.",
                "dynamic_table": table_name,
                "dynamic_tables": sorted(analysis_tables),
                "regression_target": "next_tbf_days",
                "regression_target_options": REGRESSION_TARGETS,
                "predictions": [],
            })
        predictive_cache_key = _predictive_analysis_cache_key(
            username,
            cache_source_tables,
            regression_target,
            energy_type=energy_type,
            analysis_variant=(
                f"{btype}:provider-table-source-v2:solar-visualizations-v1:"
                "management-visualizations-v1:component-display-v1:"
                "scope-filters-v1:dual-regression-v1:"
                "prescriptive-visualizations-v1:provider-history-v1:"
                "solar-live-risk-30d-v1:solar-equipment-unit-v1:"
                "solar-live-rds-v1:solar-filter-bar-v2:solar-import-sync-v2"
                if energy_type == "solar"
                else (
                    f"{btype}:provider-table-source-v2:"
                    "management-visualizations-v1:"
                    "component-display-v1:scope-filters-v1:"
                    "dual-regression-v1:"
                    "prescriptive-visualizations-v1:provider-history-v1"
                )
            ),
            selected_filters=(
                {key: tuple(values) for key, values in request.GET.lists()}
                if energy_type == "solar"
                else selected_scope_filters
            ),
        )
        cached_analysis = _safe_view_cache_get(predictive_cache_key)
        if cached_analysis is not None:
            if btype == "predictive" and request.GET.get("download") == "csv":
                return _predictive_analysis_csv_response(
                    cached_analysis,
                    energy_type,
                )
            if btype == "prescriptive" and request.GET.get("download") == "csv":
                return _prescriptive_analysis_csv_response(
                    cached_analysis,
                    energy_type,
                )
            return render(request, template_name, {
                **cached_analysis,
                "dynamic_table": table_name,
                "dynamic_tables": sorted(analysis_tables),
                "regression_target_options": REGRESSION_TARGETS,
                "btype": btype,
                "energy_type": energy_type,
            })

    # -----------------------------------------------
    # 2️⃣ LOAD CANONICAL BREAKDOWN FIELDS
    # -----------------------------------------------
    header_aliases = {
        "gen_date": ("gen_date", "date", "generation_date", "breakdown_date"),
        "loc_no": (
            ("loc_no", "location_no", "wtg", "wtg_no", "wec", "machine",
             "asset_id", "machine_id", "location", "site")
            if energy_type == "solar"
            else ("loc_no", "location_no", "wtg", "wtg_no", "wec", "machine",
                  "asset_id", "machine_id")
        ),
        "breakdown_remarks": (
            "breakdown_remarks",
            "remarks",
            "remark",
            "breakdown_details",
            "description",
        ),
    }
    optional_header_aliases = {
        "provider": ("provider", "oem", "oem_provider", "manufacturer"),
        "site": ("site", "site_name", "plant", "plant_name", "location"),
        "state": ("state", "state_name", "statename"),
        "rds_code": ("rds_code", "rds_pp_code", "equipment_code"),
        "system_name": ("system_name", "system"),
        "subsystem_name": ("subsystem_name", "subsystem"),
        "standard_component": (
            "standard_component", "component", "equipment_component"
        ),
        "classification_status": ("classification_status",),
        "event_category": ("event_category", "breakdown_category", "category"),
        "gf": ("gf", "grid_failure", "event_category_gf"),
        "fm": ("fm", "force_majeure", "forced_maintenance", "event_category_fm"),
        "s": ("s", "scheduled", "shutdown", "event_category_s"),
        "u": ("u", "unscheduled", "event_category_u"),
        "parent_site": (
            ("parent_site", "parent_location", "plant_location", "location")
            if energy_type == "solar"
            else ("parent_site", "parent_location", "plant_location")
        ),
        "sub_asset_id": ("sub_asset_id", "asset_sub_id"),
        "capacity_weighted_hrs": ("capacity_weighted_hrs",),
        "actual_equipment_hrs": ("actual_equipment_hrs",),
        "weather_condition": ("weather_condition", "weather", "irradiance"),
        "start_date": ("start_date", "outage_start_date"),
        "end_date": ("end_date", "outage_end_date"),
        "raw_remark": ("raw_remark", "breakdown_remarks", "breakdown_details", "remarks"),
        "duration_hrs": (
            "duration_hrs", "duration_hours", "breakdown_hours", "duration",
            "hours", "lhrs", "loss_hours", "loss_hrs",
        ),
        "start_time": ("start_time", "breakdown_start", "start_datetime"),
        "end_time": ("end_time", "breakdown_end", "end_datetime"),
        "last_replacement_date": (
            "last_replacement_date",
            "replacement_date",
            "component_replacement_date",
        ),
    }

    table_frames = []
    for source_table in analysis_tables:
        table_df, missing_headers = _load_breakdown_analysis_table(
            source_table,
            header_aliases,
            optional_header_aliases,
        )
        if missing_headers == {"breakdown_remarks"} and not source_table.lower().endswith("_breakdowndata"):
            fallback_aliases = {k: v for k, v in header_aliases.items() if k != "breakdown_remarks"}
            table_df, missing_headers = _load_breakdown_analysis_table(
                source_table,
                fallback_aliases,
                optional_header_aliases,
            )
            if not missing_headers and table_df is not None and not table_df.empty:
                category_labels = [
                    ("gf", "Grid Fault"),
                    ("fm", "Force Majeure"),
                    ("s", "Scheduled Shutdown"),
                    ("u", "Unscheduled Breakdown"),
                ]
                synthesized_remarks = []
                for _, row in table_df.iterrows():
                    parts = []
                    for col_key, label in category_labels:
                        if col_key in table_df.columns:
                            hrs = parse_time_to_hours(row.get(col_key))
                            if hrs and hrs > 0:
                                parts.append(label)
                    synthesized_remarks.append(", ".join(parts) if parts else "")
                table_df["breakdown_remarks"] = synthesized_remarks
        if missing_headers:
            return render(request, template_name, {
                "alerts": [],
                "chart_data": {},
                "error_msg": (
                    f"Table '{source_table}' is missing required breakdown "
                    f"headers: {', '.join(sorted(missing_headers))}."
                ),
                "btype": btype,
                "energy_type": energy_type,
                **threshold_context,
            })
        if not table_df.empty:
            if not source_table.lower().endswith("_breakdowndata"):
                if energy_type == "solar":
                    table_df = _normalize_solar_generation_breakdown_rows(table_df)
                else:
                    category_cols = [c for c in ("gf", "fm", "s", "u") if c in table_df.columns]
                    if category_cols and "duration_hrs" not in table_df.columns:
                        cat_map = {
                            "gf": ("GRID_FAILURE", "GF"),
                            "fm": ("EXTERNAL_FORCE_MAJEURE", "FM"),
                            "s": ("SCHEDULED", "S"),
                            "u": ("UNSCHEDULED", "U"),
                        }
                        total_durs = []
                        derived_cats = []
                        derived_sources = []
                        for _, row in table_df.iterrows():
                            per_cat = {
                                c: float(parse_time_to_hours(row.get(c)) or 0.0)
                                for c in category_cols
                            }
                            tot = sum(per_cat.values())
                            total_durs.append(tot)
                            best_c = max(per_cat, key=per_cat.get) if tot > 0 else None
                            derived_cats.append(cat_map[best_c][0] if best_c else "UNSCHEDULED")
                            derived_sources.append(cat_map[best_c][1] if best_c else None)
                        table_df["duration_hrs"] = total_durs
                        if "event_category" not in table_df.columns:
                            table_df["event_category"] = derived_cats
                        if "event_category_source" not in table_df.columns:
                            table_df["event_category_source"] = derived_sources
                    remark_series = table_df["breakdown_remarks"].fillna("").astype(str).str.strip()
                    has_remark = ~remark_series.str.lower().isin({"", "nil", "none", "na", "n/a", "no", "-", "nan"})
                    if "duration_hrs" in table_df.columns:
                        has_dur = pd.to_numeric(table_df["duration_hrs"], errors="coerce").fillna(0) > 0
                        table_df = table_df[has_remark | has_dur].copy()
                    else:
                        table_df = table_df[has_remark].copy()
                if not table_df.empty and "rds_code" not in table_df.columns:
                    try:
                        from accounts.breakdown_classification import build_catalog_matcher
                        matcher = build_catalog_matcher(None, energy_type=energy_type)
                        remarks = table_df["breakdown_remarks"].fillna("").astype(str)
                        unique_remarks = remarks.unique().tolist()
                        batch_match = (
                            matcher.__dict__.get("match_many")
                            if hasattr(matcher, "__dict__")
                            else None
                        )
                        if callable(batch_match):
                            matched_by_remark = {
                                remark: res[0]
                                for remark, res in zip(
                                    unique_remarks,
                                    batch_match(unique_remarks),
                                )
                            }
                        else:
                            matched_by_remark = {
                                remark: matcher(remark)[0]
                                for remark in unique_remarks
                            }
                        matched = [matched_by_remark[r] for r in remarks]
                        table_df["rds_code"] = [m.rds_code for m in matched]
                        table_df["system_name"] = [m.system_name for m in matched]
                        table_df["subsystem_name"] = [m.subsystem_name for m in matched]
                        table_df["standard_component"] = [m.standard_component for m in matched]
                    except Exception:
                        pass
            if (
                energy_type == "solar"
                and not table_df.empty
                and "breakdown_remarks" in table_df.columns
            ):
                rds_series = (
                    table_df["rds_code"].fillna("").astype(str).str.strip().str.lower()
                    if "rds_code" in table_df.columns
                    else pd.Series("", index=table_df.index)
                )
                needs_rds_mask = rds_series.isin({
                    "", "uncategorized", "uncategorised", "unknown",
                    "unmapped", "unclassified", "none", "nan",
                })
                remarks_series = table_df["breakdown_remarks"].fillna("").astype(str).str.strip()
                match_mask = needs_rds_mask & (remarks_series != "")
                if match_mask.any():
                    try:
                        from accounts.breakdown_classification import build_catalog_matcher
                        matcher = build_catalog_matcher(None, energy_type="solar")
                        target_remarks = remarks_series.loc[match_mask]
                        unique_remarks = target_remarks.unique().tolist()
                        batch_match = (
                            matcher.__dict__.get("match_many")
                            if hasattr(matcher, "__dict__")
                            else None
                        )
                        if callable(batch_match):
                            matched_by_remark = {
                                remark: res[0]
                                for remark, res in zip(
                                    unique_remarks,
                                    batch_match(unique_remarks),
                                )
                            }
                        else:
                            matched_by_remark = {
                                remark: matcher(remark)[0]
                                for remark in unique_remarks
                            }
                        matched_rows = [
                            matched_by_remark[remark]
                            for remark in target_remarks
                        ]
                        for col_name, attr_name in (
                            ("rds_code", "rds_code"),
                            ("system_name", "system_name"),
                            ("subsystem_name", "subsystem_name"),
                            ("standard_component", "standard_component"),
                        ):
                            if col_name not in table_df.columns:
                                table_df[col_name] = pd.NA
                            table_df.loc[match_mask, col_name] = [
                                getattr(m, attr_name) for m in matched_rows
                            ]
                    except Exception:
                        pass
            if table_df.empty:
                continue
            table_df["source_table"] = source_table
            table_provider = _breakdown_provider_from_table(
                source_table,
                username,
                energy_type,
            )
            if table_provider:
                table_df["provider"] = table_provider
            elif "provider" not in table_df:
                table_df["provider"] = pd.NA
            table_frames.append(table_df)

    if not table_frames:
        return render(request, template_name, {
            "alerts": [],
            "chart_data": {},
            "error_msg": "Selected breakdown tables have no data.",
            "btype": btype,
            "energy_type": energy_type,
            **threshold_context,
        })

    df = pd.concat(table_frames, ignore_index=True, sort=False)
    df["gen_date"] = pd.to_datetime(df["gen_date"], errors="coerce")
    if "duration_hrs" in df:
        dur_series = df["duration_hrs"]
        unique_durs = dur_series.unique()
        dur_map = {}
        for val in unique_durs:
            if val is None or (isinstance(val, float) and np.isnan(val)):
                continue
            try:
                if pd.isna(val):
                    continue
                dur_map[val] = parse_time_to_hours(val)
            except TypeError:
                dur_map = None
                break
        if dur_map is not None:
            durations = pd.Series(
                [
                    None if (val is None or pd.isna(val)) else dur_map.get(val)
                    for val in dur_series.tolist()
                ],
                index=df.index,
            )
        else:
            durations = dur_series.map(parse_time_to_hours)
    else:
        durations = pd.Series(float("nan"), index=df.index)
    durations = pd.to_numeric(durations, errors="coerce")
    if "start_time" in df and "end_time" in df:
        needs_derived_duration = durations.isna() | (durations <= 0)
        if needs_derived_duration.any():
            derived_durations = pd.Series(float("nan"), index=df.index)
            derived_durations.loc[needs_derived_duration] = [
                _duration_hours_from_bounds(start, end)
                for start, end in zip(
                    df.loc[needs_derived_duration, "start_time"],
                    df.loc[needs_derived_duration, "end_time"],
                )
            ]
            durations = durations.where(
                ~needs_derived_duration,
                derived_durations,
            )
    if (
        btype == "extended"
        and threshold_options[threshold_filter]["minimum_duration_hours"]
        is not None
        and "start_time" in df
    ):
        if "end_time" in df:
            end_is_missing = (
                df["end_time"].isna()
                | df["end_time"].astype(str).str.strip().str.lower().isin(
                    {"", "none", "null", "nan", "nat"}
                )
            )
        else:
            end_is_missing = pd.Series(True, index=df.index)
        needs_elapsed_duration = (
            end_is_missing
            & (durations.isna() | (durations <= 0))
        )
        if needs_elapsed_duration.any():
            durations.loc[needs_elapsed_duration] = df.loc[
                needs_elapsed_duration, "start_time"
            ].map(_duration_hours_until_now)
    df["duration_hours"] = pd.to_numeric(durations, errors="coerce")
    solar_summary = None
    solar_source_events = None
    solar_dataset_end_date = {}
    data_synced_through = None
    if energy_type == "solar":
        parent_fallback = df["site"] if "site" in df else df["loc_no"]
        df["plant_site"] = df["site"] if "site" in df else pd.NA
        _fill_missing_solar_scope_column(
            df,
            "parent_site",
            parent_fallback,
        )
        _fill_missing_solar_scope_column(df, "sub_asset_id", df["loc_no"])
        df["loc_no"] = df["sub_asset_id"]
        df["solar_location"] = df["parent_site"]
        df["site"] = df["parent_site"]
        df["equipment_unit"] = df.apply(solar_equipment_unit, axis=1)
        customer_label = (
            username.title()
            if username and username.islower()
            else (username or "Customer")
        )
        if "source_table" in df.columns:
            df["customer"] = df["source_table"].map(
                lambda tbl: (
                    str(tbl).split("_", 1)[0].strip().title()
                    if tbl and "_" in str(tbl)
                    else customer_label
                )
            )
        else:
            df["customer"] = customer_label

        state_by_loc, state_by_customer = _solar_state_lookup_for_request(request)
        if state_by_loc or state_by_customer:
            if "state" not in df.columns:
                df["state"] = pd.NA
            missing_state = df["state"].isna() | (
                df["state"].astype(str).str.strip().isin({"", "None", "nan", "None"})
            )
            if missing_state.any():
                df.loc[missing_state, "state"] = [
                    state_by_loc.get(re.sub(r"[^a-z0-9]+", "", str(loc or "").casefold()))
                    or state_by_customer.get(str(cust or "").strip().casefold())
                    or pd.NA
                    for loc, cust in zip(
                        df.loc[missing_state, "solar_location"],
                        df.loc[missing_state, "customer"],
                    )
                ]

        generation_history = _load_solar_generation_history(
            analysis_tables,
            all_tables,
        )
        multi_scope_filters = {
            field: [val.strip() for val in request.GET.getlist(field) if val.strip()]
            for field in ("provider", "customer", "state", "site", "location", "equipment_unit")
        }
        solar_date_from = (
            request.GET.get("from", "").strip()
            or request.GET.get("date_from", "").strip()
        )
        solar_date_to = (
            request.GET.get("to", "").strip()
            or request.GET.get("date_to", "").strip()
        )
        provider_options = [
            _breakdown_provider_from_table(
                source_table,
                username,
                energy_type,
            )
            for source_table in analysis_tables
        ]
        solar_breakdown_filters = _build_solar_breakdown_filters(
            request,
            df,
            generation_history,
            multi_scope_filters,
        )
        scope_filter_context = {
            "scope_filters": _build_analysis_scope_filters(
                df,
                selected_scope_filters,
                provider_options=provider_options,
            ),
            "solar_breakdown_filters": solar_breakdown_filters,
            "date_from": solar_date_from,
            "date_to": solar_date_to,
            "severity_filter": request.GET.get("severity", "").strip(),
            **threshold_context,
        }
        df = filter_recurrence_events(df, multi_scope_filters)
        if solar_date_from:
            parsed_solar_from = pd.to_datetime(solar_date_from, errors="coerce")
            if not pd.isna(parsed_solar_from):
                df = df[df["gen_date"] >= parsed_solar_from.normalize()]
        if solar_date_to:
            parsed_solar_to = pd.to_datetime(solar_date_to, errors="coerce")
            if not pd.isna(parsed_solar_to):
                df = df[df["gen_date"] < parsed_solar_to.normalize() + pd.Timedelta(days=1)]

        if "capacity_weighted_hrs" not in df:
            df["capacity_weighted_hrs"] = df["duration_hours"]
        else:
            df["capacity_weighted_hrs"] = pd.to_numeric(
                df["capacity_weighted_hrs"],
                errors="coerce",
            ).fillna(df["duration_hours"])
        if "actual_equipment_hrs" not in df:
            df["actual_equipment_hrs"] = df["capacity_weighted_hrs"]
        else:
            df["actual_equipment_hrs"] = pd.to_numeric(
                df["actual_equipment_hrs"],
                errors="coerce",
            ).fillna(df["capacity_weighted_hrs"])
        df["duration_hours"] = df["actual_equipment_hrs"]
        solar_source_events = df.copy()
        df = build_solar_breakdown_episodes(df)
        solar_dataset_end_date = solar_dataset_end_dates(generation_history)
        if not solar_dataset_end_date and not df.empty:
            solar_dataset_end_date = solar_dataset_end_dates(pd.DataFrame({
                "date": df["gen_date"],
                "location": df["parent_site"],
            }))
        synced_date = solar_dataset_end_date_for(
            solar_dataset_end_date,
            (multi_scope_filters.get("location") or [None])[0]
            or selected_scope_filters.get("site"),
        )
        if synced_date is not None:
            data_synced_through = pd.Timestamp(synced_date).strftime(
                "%Y-%m-%d"
            )
        df = calculate_solar_financial_exposure(df, generation_history)
        recurrence_source = filter_solar_reliability_episodes(df)
        if btype in {"repetitive", "recurrence"}:
            recurrence_source = filter_solar_repeated_episodes(
                recurrence_source
            )
        scored_episodes = analyze_recurrence_risk(
            recurrence_source,
            dataset_end_dates=solar_dataset_end_date,
        )
        recurrence_metrics = (
            "event_start",
            "event_end",
            "previous_start",
            "previous_end",
            "previous_remark",
            "tbf_days",
            "cumulative_failure_count",
            "failures_last_30d",
            "failures_last_90d",
            "failures_last_365d",
            "mtbf_days",
            "risk_tier",
        )
        for metric in recurrence_metrics:
            df[metric] = scored_episodes[metric].reindex(df.index)
        df["risk_tier"] = df["risk_tier"].fillna("NORMAL")
        solar_summary = summarize_solar_episodes(df)
    else:
        provider_options = [
            _breakdown_provider_from_table(
                source_table,
                username,
                energy_type,
            )
            for source_table in analysis_tables
        ]
        scope_filter_context = {
            "scope_filters": _build_analysis_scope_filters(
                df,
                selected_scope_filters,
                provider_options=provider_options,
            ),
        }
        if btype != "recurrence":
            df = _apply_analysis_scope_filters(df, selected_scope_filters)

    if energy_type == "wind" and btype == "extended":
        df = build_consecutive_breakdown_episodes(df)

    if btype in {"predictive", "prescriptive"}:
        if btype == "predictive" or energy_type == "solar":
            df = _attach_predictive_component_names(df, energy_type)
        predictive_events = (
            filter_solar_reliability_episodes(df)
            if energy_type == "solar"
            else df
        )
        if energy_type == "solar":
            analysis = analyze_predictive_failures(
                predictive_events,
                regression_target,
                dataset_end_dates=solar_dataset_end_date,
            )
            if not analysis.get("predictions") and not predictive_events.empty:
                analysis = analyze_predictive_failures(
                    predictive_events,
                    regression_target,
                )
        else:
            analysis = analyze_predictive_failures(
                predictive_events,
                regression_target,
            )
        analysis.update(scope_filter_context)
        if energy_type == "solar":
            analysis["data_synced_through"] = data_synced_through
        work_orders = []
        if energy_type == "solar" and btype == "prescriptive":
            work_orders = build_solar_prescriptions(df, analysis["predictions"])
            for work_order in work_orders:
                PrescriptiveWorkOrder.objects.update_or_create(
                    user=request.user,
                    energy_type="solar",
                    provider=work_order["provider"],
                    asset_id=work_order["asset"],
                    rds_code=work_order["rds_code"],
                    defaults={
                        "component": work_order["component"],
                        "risk_index": work_order["risk_index"],
                        "failure_prob_30d": work_order["probability"],
                        "recommendation": work_order["recommendation"],
                        "last_event_date": work_order["last_event_date"],
                    },
                )
        solar_visualizations = None
        if energy_type == "solar":
            solar_visualizations = build_solar_visualization_context(
                solar_source_events,
                df,
                predictions=analysis.get("predictions", []),
                work_orders=work_orders,
                dataset_end_date=solar_dataset_end_date,
            )
            analysis["solar_visualizations"] = solar_visualizations
        if btype == "prescriptive":
            analysis["prescriptive_visualizations"] = (
                build_prescriptive_visualizations(
                    analysis.get("predictions", [])
                )
            )
        analysis["work_orders"] = work_orders
        analysis["solar_summary"] = solar_summary
        _safe_view_cache_set(
            predictive_cache_key,
            analysis,
            timeout=getattr(settings, "ANALYSIS_CACHE_TTL", 3600),
        )
        if btype == "predictive" and request.GET.get("download") == "csv":
            return _predictive_analysis_csv_response(analysis, energy_type)
        if btype == "prescriptive" and request.GET.get("download") == "csv":
            return _prescriptive_analysis_csv_response(analysis, energy_type)
        return render(request, template_name, {
            **analysis,
            "dynamic_table": table_name,
            "dynamic_tables": sorted(analysis_tables),
            "regression_target_options": REGRESSION_TARGETS,
            "btype": btype,
            "energy_type": energy_type,
            "solar_summary": solar_summary,
            **scope_filter_context,
            **(
                {"solar_visualizations": solar_visualizations}
                if solar_visualizations is not None
                else {}
            ),
        })

    if btype == "recurrence":
        if energy_type != "solar":
            df = analyze_recurrence_risk(df)
        from accounts.models import RDSCatalog

        for field in ("subsystem_name", "system_name", "standard_component"):
            if field not in df:
                df[field] = pd.NA
            df[field] = df[field].replace("", pd.NA)
        rds_codes = df["rds_code"].dropna().astype(str).str.strip().unique()
        catalog = {
            code: {
                "subsystem_name": subsystem,
                "system_name": system,
                "standard_component": component,
            }
            for code, subsystem, system, component in RDSCatalog.objects.filter(
                energy_type=energy_type,
                rds_code__in=rds_codes
            ).values_list(
                "rds_code",
                "subsystem_name",
                "system_name",
                "standard_component",
            )
        }
        for field in ("subsystem_name", "system_name", "standard_component"):
            mapped_values = df["rds_code"].map(
                lambda code: catalog.get(str(code).strip(), {}).get(field)
            )
            df[field] = df[field].where(df[field].notna(), mapped_values)
        recurrence_reference_date = (
            pd.to_datetime(
                solar_dataset_end_date.get("__default__"),
                errors="coerce",
            )
            if energy_type == "solar"
            else df["event_start"].max()
        )
    else:
        recurrence_reference_date = None
    wtg_options = sorted(df["loc_no"].dropna().astype(str).unique().tolist())
    history_df = df.copy()

    # -----------------------------------------------
    # 4️⃣ GET FILTERS (Including NEW Breakdown Type)
    # -----------------------------------------------
    if btype == "recurrence":
        recurrence_filter_labels = {
            "provider": "OEM / Provider",
            "site": "Site name",
            "state": "State name",
        }
        if energy_type == "solar":
            recurrence_filter_labels["equipment_unit"] = "Equipment Unit"
        else:
            recurrence_filter_labels["loc_no"] = "WTG number"
        recurrence_filter_options = {}
        for field in recurrence_filter_fields:
            values = (
                df[field].dropna().astype(str).str.strip()
                if field in df.columns
                else pd.Series(dtype=str)
            )
            values = [value for value in values.unique().tolist() if value]
            values.sort(key=natural_sort_key)
            has_missing_values = (
                field not in df.columns
                or df[field].isna().any()
                or (df[field].astype(str).str.strip() == "").any()
            )
            if has_missing_values:
                values.insert(0, "__missing__")
            recurrence_filter_options[field] = values
        severity_filter = ""
        wtg_filter = ""
        date_from = ""
        date_to = ""
    else:
        severity_filter = request.GET.get("severity", "")
        wtg_filter = request.GET.get("wtg", "")
        date_from = (
            request.GET.get("from", "").strip()
            or request.GET.get("date_from", "").strip()
        )
        date_to = (
            request.GET.get("to", "").strip()
            or request.GET.get("date_to", "").strip()
        )

    # -----------------------------------------------
    # 5️⃣ APPLY FILTERS
    # -----------------------------------------------
    if btype == "recurrence" and energy_type != "solar":
        df = filter_recurrence_events(df, selected_recurrence_filters)

    if btype != "recurrence" and wtg_filter:
        df = df[df["loc_no"].astype(str) == wtg_filter]

    if energy_type != "solar" and btype != "recurrence" and date_from:
        parsed_date_from = pd.to_datetime(date_from, errors="coerce")
        if pd.isna(parsed_date_from):
            return render(request, template_name, {
                "alerts": [],
                "chart_data": {},
                "error_msg": "The start date filter is invalid.",
                "btype": btype,
                "energy_type": energy_type,
                **scope_filter_context,
                **threshold_context,
            })
        if btype == "extended" and "episode_end_date" in df:
            df = df[
                df["episode_end_date"] >= parsed_date_from.normalize()
            ]
        else:
            df = df[df["gen_date"] >= parsed_date_from.normalize()]

    if energy_type != "solar" and btype != "recurrence" and date_to:
        parsed_date_to = pd.to_datetime(date_to, errors="coerce")
        if pd.isna(parsed_date_to):
            return render(request, template_name, {
                "alerts": [],
                "chart_data": {},
                "error_msg": "The end date filter is invalid.",
                "btype": btype,
                "energy_type": energy_type,
                **scope_filter_context,
                **threshold_context,
            })
        df = df[df["gen_date"] < parsed_date_to.normalize() + pd.Timedelta(days=1)]

    if energy_type == "solar" and btype == "repetitive":
        df = filter_solar_repeated_episodes(df)
    elif energy_type == "solar" and btype == "recurrence":
        df = filter_solar_repeated_episodes(
            filter_solar_reliability_episodes(df)
        )

    if energy_type == "solar":
        solar_summary = summarize_solar_episodes(df)
        solar_events_for_visualizations = solar_source_events.copy()
        if wtg_filter:
            solar_events_for_visualizations = (
                solar_events_for_visualizations[
                    solar_events_for_visualizations["loc_no"].astype(str)
                    == wtg_filter
                ]
            )
        solar_visualizations = build_solar_visualization_context(
            solar_events_for_visualizations,
            df,
            dataset_end_date=solar_dataset_end_date,
        )
    else:
        solar_visualizations = None

    if df.empty:
        return render(request, template_name, {
            "alerts": [],
            "chart_data": {},
            "error_msg": "No data for selected filters.",
            "btype": btype,
            "energy_type": energy_type,
            "wtg_options": wtg_options,
            "recurrence_filter_fields": (
                recurrence_filter_fields if btype == "recurrence" else []
            ),
            "recurrence_filter_labels": (
                recurrence_filter_labels if btype == "recurrence" else {}
            ),
            "recurrence_filter_options": (
                recurrence_filter_options if btype == "recurrence" else {}
            ),
            "selected_recurrence_filters": (
                selected_recurrence_filters if btype == "recurrence" else {}
            ),
            "risk_cards": [],
            "risk_group_data": [],
            "top_wtgs": [],
            "top_wtgs_last_90_days": [],
            "subsystem_risk_data": [],
            "recurrence_profile_data": [],
            "recurrence_reference_date": (
                recurrence_reference_date.strftime("%Y-%m-%d")
                if recurrence_reference_date is not None
                and pd.notna(recurrence_reference_date)
                else None
            ),
            "solar_summary": solar_summary,
            **scope_filter_context,
            **(
                {"solar_visualizations": solar_visualizations}
                if solar_visualizations is not None
                else {}
            ),
            **threshold_context,
        })

    # -----------------------------------------------
    # 6️⃣ EXTENDED BREAKDOWN MODE (P90 OR FIXED DURATION)
    # -----------------------------------------------
    if btype == "recurrence":
        severity_labels = {
            "CRITICAL_RECURRENCE": "Critical",
            "HIGH_RECURRENCE_RISK": "High",
            "MODERATE_RECURRENCE": "Medium",
            "NORMAL": "Low",
        }
        risk_labels = {
            "CRITICAL_RECURRENCE": "Critical recurrence",
            "HIGH_RECURRENCE_RISK": "High recurrence risk",
            "MODERATE_RECURRENCE": "Moderate recurrence",
            "NORMAL": "Normal",
        }
        tier_counts, _ = summarize_wtg_risk(df)
        risk_group_data = summarize_risk_groups(df, "provider")
        top_wtgs, subsystem_risk_data, recurrence_profile_data = (
            summarize_recurrence_details(
                df,
                (
                    solar_dataset_end_date
                    if energy_type == "solar"
                    else recurrence_reference_date
                ),
            )
        )
        top_wtgs_last_90_days = [
            item
            for item in top_wtgs
            if item["breakdowns_90d"] > 0
        ]
        risk_cards = [
            {
                "key": risk_tier,
                "label": risk_labels[risk_tier],
                "count": tier_counts[risk_tier],
                "style": {
                    "CRITICAL_RECURRENCE": "critical",
                    "HIGH_RECURRENCE_RISK": "high",
                    "MODERATE_RECURRENCE": "moderate",
                    "NORMAL": "normal",
                }[risk_tier],
            }
            for risk_tier in RISK_TIERS
        ]
        alerts = []
        for _, row in df.iterrows():
            event_start = row["event_start"]
            if pd.isna(event_start):
                continue
            risk_tier = row["risk_tier"] or "NORMAL"
            if severity_filter and risk_tier != severity_filter:
                continue
            machine = str(row["loc_no"])
            code = row.get("rds_code")
            code = None if pd.isna(code) else str(code)
            remark = row.get("breakdown_remarks")
            remark = "" if pd.isna(remark) else str(remark)
            taxonomy = {
                field: None if pd.isna(row.get(field)) else str(row.get(field))
                for field in ("system_name", "subsystem_name", "standard_component")
            }
            tbf_days = row.get("tbf_days")
            alerts.append({
                "machine": machine,
                "provider_label": _display_recurrence_filter_value(row.get("provider")),
                "site_label": _display_recurrence_filter_value(row.get("site")),
                "state_label": _display_recurrence_filter_value(row.get("state")),
                "severity": severity_labels[risk_tier],
                "risk_tier": risk_tier,
                "risk_label": risk_labels[risk_tier],
                "date": event_start.strftime("%Y-%m-%d"),
                "message": remark,
                "rds_code": code,
                **taxonomy,
                "tbf_days": round(float(tbf_days), 2) if pd.notna(tbf_days) else None,
                "cumulative_failure_count": int(row["cumulative_failure_count"]),
                "failures_last_30d": int(row["failures_last_30d"]),
                "failures_last_90d": int(row["failures_last_90d"]),
                "failures_last_365d": int(row["failures_last_365d"]),
                "mtbf_days": round(float(row["mtbf_days"]), 2)
                if pd.notna(row["mtbf_days"]) else None,
            })
        alerts.sort(
            key=lambda alert: (
                natural_sort_key(alert["provider_label"]),
                natural_sort_key(alert["site_label"]),
                natural_sort_key(alert["state_label"]),
                natural_sort_key(alert["machine"]),
                alert["date"],
            )
        )

        chart_data = {}
        for alert in alerts:
            chart_data[alert["machine"]] = chart_data.get(alert["machine"], 0) + 1

        affected_wtgs = len(chart_data)
        most_repetitive_wtg = max(chart_data, key=chart_data.get) if chart_data else None
        most_repetitions = chart_data.get(most_repetitive_wtg, 0)
        _store_bd_alerts(request, alerts)
        recurrence_context = {
            "alerts": alerts,
            "chart_data": chart_data,
            "error_msg": None,
            "severity_filter": severity_filter,
            "wtg_filter": wtg_filter,
            "date_from": solar_date_from if energy_type == "solar" else "",
            "date_to": solar_date_to if energy_type == "solar" else "",
            "total_alerts": len(alerts),
            "affected_wtgs": affected_wtgs,
            "repetition_rate": 0,
            "most_repetitive_wtg": most_repetitive_wtg,
            "most_repetitions": most_repetitions,
            "wtg_options": wtg_options,
            "dynamic_table": table_name,
            "btype": btype,
            "risk_cards": risk_cards,
            "recurrence_filter_fields": recurrence_filter_fields,
            "recurrence_filter_labels": recurrence_filter_labels,
            "recurrence_filter_options": recurrence_filter_options,
            "selected_recurrence_filters": selected_recurrence_filters,
            "risk_group_data": risk_group_data,
            "top_wtgs": top_wtgs,
            "top_wtgs_last_90_days": top_wtgs_last_90_days,
            "subsystem_risk_data": subsystem_risk_data,
            "recurrence_profile_data": recurrence_profile_data,
            "recurrence_reference_date": (
                recurrence_reference_date.strftime("%Y-%m-%d")
                if pd.notna(recurrence_reference_date)
                else None
            ),
            "energy_type": energy_type,
            "solar_summary": solar_summary,
            **scope_filter_context,
            **(
                {"solar_visualizations": solar_visualizations}
                if solar_visualizations is not None
                else {}
            ),
        }
        _safe_view_cache_set(
            recurrence_cache_key,
            recurrence_context,
            timeout=getattr(settings, "ANALYSIS_CACHE_TTL", 3600),
        )
        return render(request, template_name, recurrence_context)

    if btype == "extended":
        threshold_option = threshold_options[threshold_filter]
        alerts = detect_extended_breakdowns(
            df,
            history_df,
            minimum_duration_hours=threshold_option[
                "minimum_duration_hours"
            ],
            threshold_label=threshold_option["label"],
        )
        management_visuals = _build_breakdown_management_visuals(
            alerts,
            btype,
        )
        chart_data = {}
        for alert in alerts:
            machine = alert["machine"]
            chart_data[machine] = chart_data.get(machine, 0) + 1
        total_alerts = len(alerts)
        affected_wtgs = len(chart_data)
        most_repetitive_wtg = None
        most_repetitions = 0
        if chart_data:
            most_repetitive_wtg, most_repetitions = max(
                chart_data.items(), key=lambda item: item[1]
            )
        _store_bd_alerts(request, alerts)
        page_alerts, alert_page_obj, alert_page_query = (
            _paginate_breakdown_alerts(request, alerts)
        )
        dashboard_context = {
            "alerts": page_alerts,
            "alert_page_obj": alert_page_obj,
            "alert_page_query": alert_page_query,
            "chart_data": chart_data,
            "error_msg": None,
            "severity_filter": severity_filter,
            "wtg_filter": wtg_filter,
            "date_from": date_from,
            "date_to": date_to,
            "total_alerts": total_alerts,
            "affected_wtgs": affected_wtgs,
            "repetition_rate": 0,
            "most_repetitive_wtg": most_repetitive_wtg,
            "most_repetitions": most_repetitions,
            "wtg_options": wtg_options,
            "dynamic_table": table_name,
            "btype": btype,
            "energy_type": energy_type,
            "solar_summary": solar_summary,
            **scope_filter_context,
            **management_visuals,
            **(
                {"solar_visualizations": solar_visualizations}
                if solar_visualizations is not None
                else {}
            ),
            **threshold_context,
        }
        _safe_view_cache_set(
            breakdown_cache_key,
            {"context": dashboard_context, "all_alerts": alerts},
            timeout=(
                600
                if btype == "extended"
                else getattr(settings, "ANALYSIS_CACHE_TTL", 3600)
            ),
        )
        return render(request, template_name, dashboard_context)

    # -----------------------------------------------
    # 7️⃣ REPETITIVE BREAKDOWN MODE (NORMAL ML MODEL)
    # -----------------------------------------------
    analyzer = BreakdownMLAnalyzer(similarity_threshold=0.60, days_window=8)
    analyzer.load_dataframe(df)
    alerts = analyzer.detect_repetitions()

    if severity_filter:
        alerts = [a for a in alerts if a["severity"] == severity_filter]

    management_visuals = _build_breakdown_management_visuals(
        alerts,
        btype,
    )

    # Chart + KPIs
    chart_data = {}
    for a in alerts:
        machine = str(a.get("machine", "Unknown"))
        chart_data[machine] = chart_data.get(machine, 0) + 1

    total_alerts = len(alerts)
    affected_wtgs = len(chart_data)
    repetition_rate = round((total_alerts / affected_wtgs) * 100, 2) if affected_wtgs else 0

    most_repetitive_wtg = None
    most_repetitions = 0
    if chart_data:
        most_repetitive_wtg, most_repetitions = max(chart_data.items(), key=lambda x: x[1])

    # -----------------------------------------------
    # 8️⃣ RENDER REPETITIVE BREAKDOWN DASHBOARD
    # -----------------------------------------------
    _store_bd_alerts(request, alerts)
    page_alerts, alert_page_obj, alert_page_query = (
        _paginate_breakdown_alerts(request, alerts)
    )
    dashboard_context = {
        "alerts": page_alerts,
        "alert_page_obj": alert_page_obj,
        "alert_page_query": alert_page_query,
        "chart_data": chart_data,
        "error_msg": None,

        "severity_filter": severity_filter,
        "wtg_filter": wtg_filter,
        "date_from": date_from,
        "date_to": date_to,

        "total_alerts": total_alerts,
        "affected_wtgs": affected_wtgs,
        "repetition_rate": repetition_rate,

        "most_repetitive_wtg": most_repetitive_wtg,
        "most_repetitions": most_repetitions,
        "wtg_options": wtg_options,

        "dynamic_table": table_name,
        "btype": btype,
        "energy_type": energy_type,
        "solar_summary": solar_summary,
        **scope_filter_context,
        **management_visuals,
        **(
            {"solar_visualizations": solar_visualizations}
            if solar_visualizations is not None
            else {}
        ),
    }
    _safe_view_cache_set(
        breakdown_cache_key,
        {"context": dashboard_context, "all_alerts": alerts},
        timeout=getattr(settings, "ANALYSIS_CACHE_TTL", 3600),
    )
    return render(request, template_name, dashboard_context)




@login_required
def customer_upload_dsm(request):
    energy = resolve_energy_context(request)
    DSM_TABLE_NAME = "dsm_data"

    # Check DSM table exists
    with connection.cursor() as cursor:
        cursor.execute("SHOW TABLES;")
        tables = [r[0] for r in cursor.fetchall()]
        table_exists = DSM_TABLE_NAME in tables

    if request.method == "POST" and "data_file" in request.FILES:

        provider = request.POST.get("provider")
        energy_type = request.POST.get("energy_type")
        uploaded_by = request.user.username  # AUTO SELECT

        data_file = request.FILES["data_file"]

        if not provider or not energy_type:
            messages.error(request, "Please select provider and energy type.")
            return redirect("customer_upload_dsm")

        # Save temp file
        fs = FileSystemStorage()
        filename = fs.save(data_file.name, data_file)
        file_path = fs.path(filename)

        try:
            ext = os.path.splitext(filename)[1].lower()

            if ext == ".csv":
                df = pd.read_csv(file_path)

            elif ext == ".xls":
                xlsx_path = file_path + "x"
                convert_xls_to_xlsx(file_path, xlsx_path)
                df = pd.read_excel(xlsx_path, engine="openpyxl")
                os.remove(xlsx_path)

            elif ext in [".xlsx", ".xlsm", ".xlsb"]:
                df = pd.read_excel(file_path, engine="openpyxl")

            elif ext == ".ods":
                df = pd.read_excel(file_path, engine="odf")

            else:
                messages.error(request, "Unsupported file format.")
                return redirect("customer_upload_dsm")

            if df.empty:
                messages.error(request, "Uploaded file contains no data.")
                return redirect("customer_upload_dsm")

            df.columns = [
                re.sub(r'\W+', '_', str(c).lower()).strip("_")
                for c in df.columns
            ]

            # Add required fields
            df["username"] = uploaded_by
            df["provider"] = provider
            df["energy_type"] = energy_type
            

            df = df.astype(object).where(pd.notnull(df), None)


            with connection.cursor() as cursor:
                cols = ", ".join(f"`{c}`" for c in df.columns)
                q = ", ".join(["%s"] * len(df.columns))
                sql = f"INSERT INTO `{DSM_TABLE_NAME}` ({cols}) VALUES ({q})"

                for _, row in df.iterrows():
                    cursor.execute(sql, list(row.values))

            messages.success(request, f"{len(df)} DSM rows uploaded successfully!")

        except Exception as e:
            messages.error(request, f"Failed: {e}")

        finally:
            fs.delete(filename)

        return redirect("customer_upload_dsm")

    providers = Provider.objects.all()
    energy_types = EnergyType.objects.all()

    return render(request, "upload_customer_dsm_data.html", {
        "providers": providers,
        "energy_types": energy_types,
        "table_exists": table_exists,
        "energy_type": energy,
        "base_template": get_base_template(energy),
    })
from django.core.mail import EmailMultiAlternatives
from django.http import JsonResponse
from django.template.loader import render_to_string
from django.contrib.auth.decorators import login_required

from django.core.mail import EmailMultiAlternatives
from django.http import JsonResponse
from django.template.loader import render_to_string
from django.contrib.auth.decorators import login_required


@login_required
def email_breakdown_alerts(request):
    try:
        alerts = _get_bd_alerts(request)
        user = request.user

        if not alerts:
            return JsonResponse({"status": "error", "message": "No alerts available to send."})

        html_content = render_to_string("email_breakdown_alerts.html", {
            "alerts": alerts,
            "username": user.username,
        })

        subject = "Your Breakdown Alert Summary"
        email = EmailMultiAlternatives(
            subject,
            "",
            to=[user.email]  # user email
        )
        email.attach_alternative(html_content, "text/html")
        email.send()

        return JsonResponse({"status": "success", "message": "Breakdown alerts emailed successfully!"})

    except Exception as e:
        return JsonResponse({"status": "error", "message": str(e)})













import os, re
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")  # REQUIRED for Django
import matplotlib.pyplot as plt

import os, re
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")  # REQUIRED for Django
import matplotlib.pyplot as plt

from django.conf import settings
from django.shortcuts import render
from django.contrib import messages
from django.contrib.auth.decorators import login_required

from sklearn.ensemble import RandomForestRegressor
from sklearn.preprocessing import LabelEncoder
from sklearn.model_selection import train_test_split
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
import os, re
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

import os, re
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from django.conf import settings
from django.shortcuts import render, redirect
from django.contrib import messages
from django.contrib.auth.decorators import login_required

from sklearn.ensemble import RandomForestRegressor
from sklearn.preprocessing import LabelEncoder
from sklearn.model_selection import train_test_split
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score

from accounts.models import DSMData, DSMResult


# =====================
# CONFIG
# =====================
USE_DUMMY_DATA = True


# =====================
# HELPERS
# =====================
def clean(v):
    if v is None:
        return None
    if isinstance(v, float) and pd.isna(v):
        return None
    return float(v)


from django.shortcuts import render, redirect
from django.contrib import messages
from django.contrib.auth.decorators import login_required

from accounts.models import DSMResult  # <-- Ensure imported

import os
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from django.conf import settings

from sklearn.ensemble import RandomForestRegressor
from sklearn.preprocessing import LabelEncoder
from sklearn.model_selection import train_test_split
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score



# =====================
# CONFIG
# =====================
USE_DUMMY_DATA = True



# =====================
# DSM RATE FUNCTION
# =====================
def dsm_rate(error_pct, energy):
    energy = str(energy).lower()

    if energy == "solar":
        if error_pct <= 10: return 0
        elif error_pct <= 12: return 0.25
        elif error_pct <= 15: return 0.50
        elif error_pct <= 25: return 0.75
        else: return 1.00
    else:  # wind
        if error_pct <= 10: return 0
        elif error_pct <= 12: return 0
        elif error_pct <= 15: return 0.25
        elif error_pct <= 25: return 0.50
        else: return 1.00



# =====================
# MAIN DASHBOARD VIEW
# =====================
@login_required
def dsm_dashboard(request):
    energy = resolve_energy_context(request)
    base_template = get_base_template(energy)

    # ------------------- SAVE BUTTON -------------------
    if request.method == "POST" and request.POST.get("action") == "save":
        DSMResult.objects.create(
            user=request.user,
            total_dsm=request.POST.get("total_dsm"),
            next_month_dsm=request.POST.get("next_month_dsm"),
            mae=request.POST.get("mae"),
            rmse=request.POST.get("rmse"),
            r2=request.POST.get("r2"),
            forecast_total=request.POST.get("forecast_total"),
            forecast_avg=request.POST.get("forecast_avg"),
            forecast_max=request.POST.get("forecast_max"),
        )
        messages.success(request, "DSM result saved successfully!")
        return redirect(f"{reverse('dsm_dashboard')}?energy={energy}")

    # ===================== UPDATED GET BLOCK =====================
    if request.method == "GET":
        history = DSMResult.objects.filter(user=request.user).order_by("-created_at")
        last = history.first()

        # If last saved result exists → Load dashboard with previous data
        if last:
            context = {
                "history": history,
                "total_dsm": last.total_dsm,
                "next_month_dsm": last.next_month_dsm,
                "model_metrics": {
                    "mae": last.mae,
                    "rmse": last.rmse,
                    "r2": last.r2,
                },
                "forecast": {
                    "total_forecast": last.forecast_total,
                    "avg_forecast": last.forecast_avg,
                    "max_forecast": last.forecast_max,
                },
                "img_url": settings.MEDIA_URL + "dsm_trend.png",
                "next_img_url": settings.MEDIA_URL + "next_month_deviation.png",
                "weekly_img_url": settings.MEDIA_URL + "weekly_dsm.png",
                "energy_type": energy,
                "base_template": base_template,
            }
            return render(request, "dsm.html", context)

        # No past result → blank dashboard
        return render(request, "dsm.html", {
            "history": history,
            "energy_type": energy,
            "base_template": base_template,
        })

    # ===================== FILE UPLOAD PROCESS =====================
    if "dsm_file" not in request.FILES:
        messages.error(request, "Please upload DSM Excel file")
        return render(request, "dsm.html", {"energy_type": energy, "base_template": base_template})

    try:
        df = pd.read_excel(request.FILES["dsm_file"])
    except Exception as e:
        messages.error(request, f"Excel read error: {e}")
        return render(request, "dsm.html", {"energy_type": energy, "base_template": base_template})

    df.columns = df.columns.str.strip()

    df[['Date', 'TimeBlock']] = df['Date and Time Block'].str.split(r'\s{2,}', expand=True)
    df['Block_Start'] = df['TimeBlock'].str.split('-').str[0].str.strip()

    df['DateTime'] = pd.to_datetime(
        df['Date'] + ' ' + df['Block_Start'],
        dayfirst=True,
        errors="coerce"
    )
    df = df.dropna(subset=["DateTime"])

    df['block_of_day'] = ((df['DateTime'].dt.hour * 60 + df['DateTime'].dt.minute) // 15) + 1

    np.random.seed(42)
    if USE_DUMMY_DATA:
        df['Actual_Generation'] = df['Forecasted Schedule (MAL)'] * (1 + np.random.uniform(-0.2, 0.2, len(df)))
    else:
        df['Actual_Generation'] = df['SEM Final']

    df = df[df['Forecasted Schedule (MAL)'] != 0]

    df['Deviation_kW'] = df['Actual_Generation'] - df['Forecasted Schedule (MAL)']
    df['Error_pct'] = abs(df['Deviation_kW']) / df['Forecasted Schedule (MAL)'] * 100

    df['DSM_Rate'] = df.apply(lambda r: dsm_rate(r['Error_pct'], r['Energy type']), axis=1)
    df['DSM_Charge_Rs'] = df['DSM_Rate'] * abs(df['Deviation_kW']) * 0.25

    total_dsm = round(df['DSM_Charge_Rs'].sum(), 2)

    forecast = {
        "total_forecast": round(df['Forecasted Schedule (MAL)'].sum(), 2),
        "avg_forecast": round(df['Forecasted Schedule (MAL)'].mean(), 2),
        "max_forecast": round(df['Forecasted Schedule (MAL)'].max(), 2),
    }

    le_pool = LabelEncoder()
    le_energy = LabelEncoder()
    df['pool_code'] = le_pool.fit_transform(df['Pooling Station'])
    df['energy_code'] = le_energy.fit_transform(df['Energy type'])

    X = df[['Forecasted Schedule (MAL)', 'AVC', 'block_of_day', 'pool_code', 'energy_code']]
    y = df['Deviation_kW']

    X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.2, random_state=42)

    model = RandomForestRegressor(n_estimators=120, random_state=42)
    model.fit(X_train, y_train)
    y_pred = model.predict(X_test)

    model_metrics = {
        "mae": round(mean_absolute_error(y_test, y_pred), 2),
        "rmse": round(np.sqrt(mean_squared_error(y_test, y_pred)), 2),
        "r2": round(r2_score(y_test, y_pred), 3),
    }

    # ===================== NEXT MONTH FORECAST =====================
    days = 30
    blocks = days * 96

    future = pd.DataFrame({
        'Forecasted Schedule (MAL)': [df['Forecasted Schedule (MAL)'].mean()] * blocks,
        'AVC': [df['AVC'].mean()] * blocks,
        'block_of_day': list(range(1, 97)) * days,
        'pool_code': [df['pool_code'].mode()[0]] * blocks,
        'energy_code': [df['energy_code'].mode()[0]] * blocks
    })

    future['predicted_deviation_kw'] = model.predict(future)
    future['error_pct'] = abs(future['predicted_deviation_kw']) / future['Forecasted Schedule (MAL)'] * 100

    future['dsm_rate'] = future['error_pct'].apply(lambda x: dsm_rate(x, 'solar'))
    future['predicted_dsm_rs'] = future['dsm_rate'] * abs(future['predicted_deviation_kw']) * 0.25

    next_month_dsm = round(future['predicted_dsm_rs'].sum(), 2)

    # ===================== CHARTS =====================
    os.makedirs(settings.MEDIA_ROOT, exist_ok=True)

    plt.figure(figsize=(9, 4))
    df.groupby(df['DateTime'].dt.date)['Deviation_kW'].mean().plot()
    plt.title("Daily Deviation Trend")
    plt.tight_layout()
    plt.savefig(os.path.join(settings.MEDIA_ROOT, "dsm_trend.png"))
    plt.close()

    future["day"] = np.repeat(range(1, days + 1), 96)
    plt.figure(figsize=(9, 4))
    future.groupby("day")["predicted_deviation_kw"].mean().plot()
    plt.title("Predicted Deviation – Next Month")
    plt.tight_layout()
    plt.savefig(os.path.join(settings.MEDIA_ROOT, "next_month_deviation.png"))
    plt.close()

    df['Week'] = df['DateTime'].dt.isocalendar().week
    plt.figure(figsize=(7, 4))
    df.groupby("Week")["DSM_Charge_Rs"].sum().plot(kind="bar")
    plt.title("Weekly DSM Charges")
    plt.tight_layout()
    plt.savefig(os.path.join(settings.MEDIA_ROOT, "weekly_dsm.png"))
    plt.close()

    history = DSMResult.objects.filter(user=request.user).order_by("-created_at")
    messages.success(request, "DSM analytics processed successfully!")

    return render(request, "dsm.html", {
        "total_dsm": total_dsm,
        "forecast": forecast,
        "model_metrics": model_metrics,
        "next_month_dsm": next_month_dsm,
        "img_url": settings.MEDIA_URL + "dsm_trend.png",
        "next_img_url": settings.MEDIA_URL + "next_month_deviation.png",
        "weekly_img_url": settings.MEDIA_URL + "weekly_dsm.png",
        "history": history,
        "energy_type": energy,
        "base_template": base_template,
    })
# ======================
# HISTORY PAGE
# ======================
@login_required
def dsm_history(request):
    results = DSMResult.objects.filter(user=request.user).order_by("-created_at")
    return render(request, "dsm_history.html", {"results": results})


@login_required
def export_dsm_history(request):
    results = DSMResult.objects.filter(user=request.user).order_by("-created_at")

    if not results.exists():
        messages.error(request, "No history available to export.")
        return redirect("dsm_dashboard")

    # Convert queryset → DataFrame
    df = pd.DataFrame(list(results.values()))

    # Remove timezone from datetime columns
    for col in df.columns:
        if "date" in col or "time" in col or "created" in col:
            try:
                df[col] = pd.to_datetime(df[col]).dt.tz_localize(None)
            except:
                pass

    # Remove unneeded fields
    drop_cols = ["id", "user_id"]
    df = df.drop(columns=[c for c in drop_cols if c in df.columns], errors="ignore")

    file_path = os.path.join(settings.MEDIA_ROOT, "dsm_history_export.xlsx")
    df.to_excel(file_path, index=False)

    with open(file_path, "rb") as f:
        file_data = f.read()

    response = HttpResponse(
        file_data,
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    response["Content-Disposition"] = "attachment; filename=dsm_history.xlsx"
    return response


import os
import sys
import uuid
import subprocess

import pandas as pd

from pathlib import Path
from django.conf import settings
from django.shortcuts import render
from django.contrib import messages
from django.contrib.auth.decorators import login_required



@login_required
def scada_data(request):
    from django.utils.text import get_valid_filename

    provider_options = [
        ("inox_sadla", "INOX - Sadla"),
        ("inox_savarkundla", "INOX - Savarkundla/INOX - Bhendewadi"),
        ("suzlon", "Suzlon"),
        ("senvion", "Senvion"),
    ]

    allowed_providers = dict(provider_options)

    context = {
        "provider_options": provider_options,
        "selected_provider": "",
    }

    if request.method != "POST":
        return render(request, "customer_dashboard/scada_data.html", context)

    provider = request.POST.get("provider", "").strip()
    context["selected_provider"] = provider
    uploaded_file = request.FILES.get("scada_file")

    if provider not in allowed_providers:
        messages.error(request, "Please select a valid SCADA provider.")
        return render(request, "customer_dashboard/scada_data.html", context)

    if not uploaded_file:
        messages.error(request, "Please upload a SCADA Excel file.")
        return render(request, "customer_dashboard/scada_data.html", context)

    if not uploaded_file.name.lower().endswith(".xlsx"):
        messages.error(request, "Only .xlsx files are supported.")
        return render(request, "customer_dashboard/scada_data.html", context)

    if uploaded_file.size > 100 * 1024 * 1024:
        messages.error(request, "File size must not exceed 100 MB.")
        return render(request, "customer_dashboard/scada_data.html", context)

    run_id = uuid.uuid4().hex
    run_dir = Path(settings.MEDIA_ROOT) / "scada_runs" / run_id
    output_dir = run_dir / "results"
    output_dir.mkdir(parents=True, exist_ok=True)

    input_path = run_dir / "uploaded_file.xlsx"

    try:
        with open(input_path, "wb+") as destination:
            for chunk in uploaded_file.chunks():
                destination.write(chunk)

        script_path = (
            Path(settings.BASE_DIR)
            / "customer_dashboard"
            / "services"
            / "scada"
            / "multi_provider_scada.py"
        )

        if not script_path.is_file():
            raise RuntimeError(
                f"SCADA processor not found: {script_path}"
            )

        turbine_id = get_valid_filename(
            Path(uploaded_file.name).stem
        )[:100]

        if not turbine_id:
            turbine_id = "Turbine"

        command = [
            sys.executable,
            str(script_path),
            str(input_path),
            "--provider", provider,
            "--out", str(output_dir),
            "--turbine-id", turbine_id,
        ]

        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=900,
            cwd=str(settings.BASE_DIR),
        )

        if result.returncode != 0:
            raise RuntimeError(
                (result.stderr or result.stdout or "Unknown error")[-4000:]
            )

        report_files = list(output_dir.glob("*_analysis.xlsx"))

        if not report_files:
            raise RuntimeError("Analysis workbook was not generated.")

        report_path = report_files[0]

        # Read the existing sheets and Phase 1-5 additions, when available.
        with pd.ExcelFile(report_path) as workbook:
            sheet_names = set(workbook.sheet_names)

            def read_sheet(sheet_name):
                if sheet_name not in sheet_names:
                    return pd.DataFrame()
                return pd.read_excel(workbook, sheet_name=sheet_name)

            summary = read_sheet("Summary")
            key_readings = read_sheet("Key_Readings")
            observations = read_sheet("Observations")
            parameter_groups = read_sheet("Parameter_Groups")
            quality_log = read_sheet("Rule_Log")
            parameter_mapping = read_sheet("Parameter_Mapping")
            data_quality_checklist = read_sheet("Data_Quality_Checklist")

            # Preview limits prevent huge reports from overwhelming the browser.
            phase_groups = [
                ("Validation & Readiness", ["Validation_Summary", "Analysis_Readiness", "SCADA_Parameter_Inventory"]),
                ("Generation & Performance", ["Performance_Summary", "Daily_Performance", "Empirical_Power_Curve", "Performance_Intervals", "Performance_Notes"]),
                ("Condition Monitoring", ["Condition_Summary", "Condition_Anomalies", "Condition_Notes"]),
                ("Operational Events", ["Operational_Summary", "Potential_Stoppages", "Repeated_Events", "Operational_Notes"]),
                ("Anomaly-based Maintenance", ["Predictive_Summary", "Anomaly_Detections", "Maintenance_Indicators", "Predictive_Notes"]),
            ]
            phase_frames = []
            for group_title, names in phase_groups:
                for name in names:
                    if name in sheet_names:
                        # Use a bounded preview; complete data remains in Excel.
                        frame = pd.read_excel(workbook, sheet_name=name, nrows=100)
                        phase_frames.append((group_title, name, frame))

        def records(df):
            if df.empty:
                return []
            return df.astype(object).where(pd.notna(df), "").to_dict(
                orient="records"
            )

        def table_data(df):
            return {
                "columns": list(df.columns),
                "rows": records(df),
            }

        # Build URLs only from files generated in this run.
        from urllib.parse import quote

        media_base = settings.MEDIA_URL.rstrip("/")
        run_base = f"{media_base}/scada_runs/{run_id}/results"

        def output_url(filename):
            return f"{run_base}/{quote(filename)}"

        # Include all chart PNGs created by the current analysis run,
        # including Phase 2-5 plots; do not expose arbitrary uploaded files.
        charts = []
        for chart_path in sorted(output_dir.glob("chart_*.png")):
            if chart_path.is_file():
                chart_name = chart_path.name
                charts.append({
                    "name": chart_name.replace("chart_", "").replace(".png", "").replace("_", " ").title(),
                    "url": output_url(chart_name),
                })

        phase_sections = []
        for group_title, sheet_name, frame in phase_frames:
            phase_sections.append({
                "group": group_title,
                "title": sheet_name.replace("_", " "),
                "sheet_name": sheet_name,
                "table": table_data(frame),
                "has_rows": not frame.empty,
                "preview_limit": 100,
            })

        # Only display metrics directly supported by the report. Never
        # substitute a zero for an unavailable or unverified measurement.
        def summary_metric(sheet, terms):
            if sheet not in sheet_names:
                return None
            # Reopen the workbook: the earlier ExcelFile context is closed.
            frame = pd.read_excel(report_path, sheet_name=sheet, nrows=250)
            if frame.empty or len(frame.columns) < 2:
                return None
            first, second = frame.columns[:2]
            for _, item in frame.iterrows():
                label = str(item[first]).lower().replace("_", " ")
                if any(term in label for term in terms):
                    value = item[second]
                    if pd.notna(value) and str(value).strip():
                        return str(value)
            return None

        dashboard_metrics = []
        for title, sheet, terms, note in [
            ("SCADA observations", "Validation_Summary", ["total rows", "observations", "records"], "Source data coverage"),
            ("Candidate stoppage events", "Operational_Summary", ["candidate event count", "potential stoppage count", "stoppage events", "number of events"], "Not confirmed breakdowns"),
            ("Estimated candidate event hours", "Operational_Summary", ["estimated event hours", "potential stoppage hours", "total event hours"], "Not contractual downtime"),
            ("Anomaly observations", "Predictive_Summary", ["anomaly count", "anomalies detected", "flagged observations"], "Statistical screening only"),
        ]:
            value = summary_metric(sheet, terms)
            if value is not None:
                dashboard_metrics.append({"title": title, "value": value, "note": note})

        csv_files = list(output_dir.glob("*_long_format.csv"))

        context.update({
            "processed": True,
            "provider_name": allowed_providers[provider],
            "turbine_id": turbine_id,
            "run_id": run_id,

            "summary": records(summary),
            "key_readings": records(key_readings),
            "key_readings_table": table_data(key_readings),

            "observations": records(observations),
            "parameter_groups": records(parameter_groups),
            "quality_log": records(quality_log),

            "parameter_mapping_table": table_data(parameter_mapping),
            "quality_checklist_table": table_data(data_quality_checklist),

            "phase_sections": phase_sections,
            "dashboard_metrics": dashboard_metrics,
            "charts": charts,
            "report_url": output_url(report_path.name),
            "csv_url": (
                output_url(csv_files[0].name)
                if csv_files else None
            ),
        })

        messages.success(
            request,
            f"{allowed_providers[provider]} SCADA analysis completed successfully!"
        )

    except subprocess.TimeoutExpired:
        messages.error(
            request,
            "SCADA analysis exceeded the 15-minute processing limit."
        )

    except Exception as e:
        messages.error(
            request,
            f"SCADA processing failed: {str(e)}"
        )

    return render(
        request,
        "customer_dashboard/scada_data.html",
        context,
    )


# ==============================================================================
# 🔥 WIND TREND ANALYSIS VIEWS
# ==============================================================================

@login_required
def wind_trend_analysis(request):
    """
    Renders the Wind Trend Analysis Dashboard with full multi-year,
    monthly, and machine-wise metrics.
    """
    from customer_dashboard.data_service import get_wind_trend_analysis_data
    import json

    year_filter = request.GET.get("year", "").strip()
    month_filter = request.GET.get("month", "").strip()
    wtg_filter = request.GET.get("wtg", "").strip()
    site_filter = request.GET.get("site", "").strip()
    provider_filter = request.GET.get("provider", "").strip()
    customer_filter = request.GET.get("customer", "").strip()
    state_filter = request.GET.get("state", "").strip()
    date_from = request.GET.get("date_from", "").strip()
    date_to = request.GET.get("date_to", "").strip()

    data = get_wind_trend_analysis_data(
        request.user,
        year_filter=year_filter or None,
        month_filter=month_filter or None,
        wtg_filter=wtg_filter or None,
        site_filter=site_filter or None,
        provider_filter=provider_filter or None,
        customer_filter=customer_filter or None,
        state_filter=state_filter or None,
        date_from=date_from or None,
        date_to=date_to or None,
    )

    context = {
        **data,
        "charts_json": json.dumps(data["charts"]),
    }
    return render(request, "wind_trend_analysis.html", context)


@login_required
def api_wind_trend_analysis(request):
    """
    API endpoint for dynamic AJAX filtering on the Wind Trend Analysis Dashboard.
    """
    from customer_dashboard.data_service import get_wind_trend_analysis_data
    from django.http import JsonResponse

    year_filter = request.GET.get("year", "").strip()
    month_filter = request.GET.get("month", "").strip()
    wtg_filter = request.GET.get("wtg", "").strip()
    site_filter = request.GET.get("site", "").strip()
    provider_filter = request.GET.get("provider", "").strip()
    customer_filter = request.GET.get("customer", "").strip()
    state_filter = request.GET.get("state", "").strip()
    date_from = request.GET.get("date_from", "").strip()
    date_to = request.GET.get("date_to", "").strip()

    data = get_wind_trend_analysis_data(
        request.user,
        year_filter=year_filter or None,
        month_filter=month_filter or None,
        wtg_filter=wtg_filter or None,
        site_filter=site_filter or None,
        provider_filter=provider_filter or None,
        customer_filter=customer_filter or None,
        state_filter=state_filter or None,
        date_from=date_from or None,
        date_to=date_to or None,
    )
    return JsonResponse(data)
