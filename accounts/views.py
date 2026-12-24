from django.shortcuts import render , redirect, HttpResponse
from django.contrib.auth import authenticate, login as auth_login , logout 
from django.contrib import messages
from django.contrib.auth.models import User
from .models import UserProfile  ,EnergyType
from django.contrib.auth.decorators import login_required

from django.contrib import messages
from django.shortcuts import redirect

@login_required
def register_user(request):
    if request.method == 'POST':
        username = request.POST.get("username")
        email = request.POST.get("email")
        password = request.POST.get("password")
        is_superuser = request.POST.get("is_superuser", 'off') == 'on'
        is_staff = request.POST.get("is_staff", 'off') == 'on'
        is_active = request.POST.get("is_active", 'off') == 'on'
        selected_ids = request.POST.getlist("energy_types")

        user = User(
            username=username,
            email=email,
            is_superuser=is_superuser,
            is_staff=is_staff,
            is_active=is_active
        )
        user.set_password(password)
        user.save()

        profile = UserProfile.objects.create(user=user)
        profile.energy_types.set(selected_ids)

        return redirect('user_list')  # or wherever you want to show the modal

    else:
        energy_choices = EnergyType.objects.all()
    return render(request, 'signup.html', {
    "energy_choices": EnergyType.objects.all(),
    "user_registered": True
    })

def login_view(request):
    if request.method == 'POST':
        username = request.POST.get('username')
        password = request.POST.get('password')
        remember_me = request.POST.get('remember_me') == 'on'
        user = authenticate(request, username=username, password=password)
        if user is not None:
            auth_login(request, user)
            if not remember_me:
                request.session.set_expiry(0)
            return redirect('/dashboard') 
        else:
            messages.error(request, "Invalid username or password.")
    return render(request, "login.html")


def logout_view(request):
    logout(request)
    messages.success(request, "You have been logged out.")
    return redirect('login')

from django.core.paginator import Paginator
from django.contrib.auth.models import User
from accounts.models import UserProfile

from django.db.models import Q

@login_required
def user_list(request):
    username = request.GET.get('username', '')
    energy_type = request.GET.get('energy_type', '')
    status = request.GET.get('status', '')

    users = (
        User.objects.all()
        .select_related('userprofile')
        .prefetch_related('userprofile__energy_types')
        .distinct()
        .order_by('id')
    )

    if username:
        users = users.filter(Q(username__icontains=username) | Q(email__icontains=username))

    if energy_type:
        users = users.filter(userprofile__energy_types__name__iexact=energy_type)

    if status == 'active':
        users = users.filter(is_active=True)
    elif status == 'inactive':
        users = users.filter(is_active=False)

    paginator = Paginator(users, 10)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)

    return render(request, 'user_list.html', {
        'users': page_obj,
        'page_obj': page_obj,
        'username': username,
        'energy_type': energy_type,
        'status': status,
    })

from django.shortcuts import get_object_or_404, redirect
from django.contrib.auth.models import User
from accounts.models import UserProfile

@login_required
def delete_user(request, user_id):
    user = get_object_or_404(User, id=user_id)
    if request.method == 'POST':
        user.delete()
        return redirect('user_list')  # Assuming you named the URL
    return HttpResponse("Invalid request.")

from django.contrib.auth.models import update_last_login
from django.contrib.auth import get_user_model
from django.contrib.auth.signals import user_logged_in
from django.contrib.admin.models import LogEntry
from django.utils import timezone  # ✅ Use only this
 

@login_required
def edit_user(request, user_id):
    user = get_object_or_404(User, id=user_id)
    profile, _ = UserProfile.objects.get_or_create(user=user)

    if request.method == 'POST':
        user.username = request.POST.get("username")
        user.email = request.POST.get("email")
        user.is_active = 'is_active' in request.POST
        user.is_staff = 'is_staff' in request.POST
        user.is_superuser = 'is_superuser' in request.POST

        new_password = request.POST.get("password")
        if new_password:
            user.set_password(new_password)
            profile.password_updated_at = timezone.now()  # ✅ Update timestamp

        user.save()

        selected_energy_ids = request.POST.getlist("energy_types")
        profile.energy_types.set(selected_energy_ids)
        profile.save()

        messages.success(request, "User updated successfully.")
        return redirect('user_list')

    # GET
    energy_choices = EnergyType.objects.all()
    selected_energy_ids = profile.energy_types.values_list('id', flat=True)

    return render(request, 'edit_user.html', {
        'user_obj': user,
        'energy_choices': energy_choices,
        'selected_energy_ids': selected_energy_ids,
        'current_login': request.user.last_login,
        'last_login': user.last_login,
        'created_on': user.date_joined,
        'last_password_change': profile.password_updated_at  # ✅ Correct field name
    })


from django.shortcuts import render, redirect
from .models import EnergyType
from django.contrib import messages
from django.contrib.auth.decorators import login_required

from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.shortcuts import render, redirect
from .models import EnergyType

@login_required
def add_energy_type(request):
    if request.method == 'POST':
        if 'delete_id' in request.POST:
            # 🗑️ Handle energy type deletion
            delete_id = request.POST.get('delete_id')
            try:
                EnergyType.objects.get(id=delete_id).delete()
                messages.success(request, "Energy type deleted successfully!")
            except EnergyType.DoesNotExist:
                messages.error(request, "Energy type not found.")
            return redirect('add_energy_type')  # 👈 stay on same page

        # ➕ Handle energy type addition
        name = request.POST.get('name', '').strip()
        if name:
            obj, created = EnergyType.objects.get_or_create(name=name)
            if created:
                messages.success(request, "Energy type added successfully!")
            else:
                messages.warning(request, "Energy type already exists.")
        else:
            messages.error(request, "Please enter a valid energy type name.")
        return redirect('add_energy_type')  # 👈 stay on same page

    # 📋 Show existing energy types
    energy_types = EnergyType.objects.all().order_by('name')
    return render(request, 'add_energy_type.html', {'energy_types': energy_types})

import pandas as pd
from django.db import connection
from .models import Provider
from django.shortcuts import render, redirect
from django.contrib import messages
from django.contrib.auth.decorators import login_required

import os
import pandas as pd
from django.shortcuts import render, redirect
from django.contrib import messages
from django.db import connection, IntegrityError
from django.core.files.storage import FileSystemStorage
from django.contrib.auth.decorators import login_required
from .models import Provider

import os
import pandas as pd
from django.shortcuts import render, redirect
from django.contrib import messages
from django.db import connection, IntegrityError
from django.core.files.storage import FileSystemStorage
from django.contrib.auth.decorators import login_required
from .models import Provider

from accounts.models import EnergyType  # ✅ Import EnergyType


from django.contrib.auth.decorators import login_required
from django.shortcuts import render, redirect
from django.contrib import messages
from django.core.files.storage import FileSystemStorage
from django.db import connection
import pandas as pd

from .models import Provider
from accounts.models import EnergyType


from django.contrib.auth.decorators import login_required
from django.shortcuts import render, redirect
from django.contrib import messages
from django.core.files.storage import FileSystemStorage
from django.db import connection
from django.contrib.auth.models import User
import pandas as pd
from accounts.models import Provider
from accounts.models import EnergyType
from django.shortcuts import render, redirect
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.core.files.storage import FileSystemStorage
from django.db import connection
from django.contrib.auth.models import User
from accounts.models import Provider, EnergyType

import pandas as pd
import os
import re

try:
    import xlrd
except ImportError:
    xlrd = None
from openpyxl import Workbook

from django.contrib.auth.decorators import login_required
from django.shortcuts import render, redirect
from django.contrib import messages
from django.core.files.storage import FileSystemStorage
from django.db import connection
from django.contrib.auth.models import User
import pandas as pd
import os
import re
try:
    import xlrd
except ImportError:
    xlrd = None
from openpyxl import Workbook
from accounts.models import UserProvider 
from accounts.models import Provider, EnergyType


# --- helper: convert old .xls to .xlsx ---
def convert_xls_to_xlsx(xls_path, xlsx_path):
    """Convert old .xls file to .xlsx using xlrd + openpyxl"""
    book = xlrd.open_workbook(xls_path)
    sheet = book.sheet_by_index(0)
    wb = Workbook()
    ws = wb.active

    for row in range(sheet.nrows):
        ws.append(sheet.row_values(row))

    wb.save(xlsx_path)
    return xlsx_path

import os
import re
try:
    import xlrd
except ImportError:
    xlrd = None
import pandas as pd
from openpyxl import Workbook

from django.contrib.auth.decorators import login_required
from django.shortcuts import render, redirect
from django.contrib import messages
from django.core.files.storage import FileSystemStorage
from django.db import connection
from django.contrib.auth.models import User

from accounts.models import Provider, EnergyType, UserProvider, ProviderColumnMapping
from accounts.breakdown_mapping import (
    MULTI_SOURCE_BREAKDOWN_FIELDS,
    SOLAR_EVENT_CATEGORY_FIELDS,
    is_summary_sheet,
    required_breakdown_fields,
)


# --- helper: convert old .xls to .xlsx ---
def convert_xls_to_xlsx(xls_path, xlsx_path):
    book = xlrd.open_workbook(xls_path)
    sheet = book.sheet_by_index(0)
    wb = Workbook()
    ws = wb.active

    for row in range(sheet.nrows):
        ws.append(sheet.row_values(row))

    wb.save(xlsx_path)
    return xlsx_path


BREAKDOWN_CANONICAL_FIELDS = [
    {"name": "user_id", "label": "User", "sql": "BIGINT NULL", "system": True},
    {"name": "rds_code", "label": "RDS-PP code", "sql": "VARCHAR(50) DEFAULT 'UNCATEGORIZED'", "internal": True},
    {"name": "system_name", "label": "System name", "sql": "VARCHAR(150) DEFAULT 'General Maintenance'", "internal": True},
    {"name": "standard_component", "label": "Standard component", "sql": "VARCHAR(150) DEFAULT 'Unmapped Remark'", "internal": True},
    {"name": "provider_id", "label": "Provider", "sql": "BIGINT NULL", "system": True},
    {"name": "classification_status", "label": "Classification status", "sql": "VARCHAR(16) DEFAULT 'PENDING'", "system": True},
    {"name": "classification_confidence", "label": "Classification confidence", "sql": "FLOAT NULL", "system": True},
    {"name": "classification_processed_at", "label": "Classification processed at", "sql": "DATETIME NULL", "system": True},
    {"name": "record_fingerprint", "label": "Record fingerprint", "sql": "CHAR(64) NULL", "system": True},
    {"name": "site", "label": "Site", "sql": "VARCHAR(150) NULL"},
    {"name": "state", "label": "State", "sql": "VARCHAR(100) NULL"},
    {"name": "gen_date", "label": "Event date", "sql": "DATE NULL"},
    {"name": "loc_no", "label": "Machine / asset ID", "sql": "VARCHAR(100) NULL"},
    {"name": "breakdown_remarks", "label": "Breakdown remarks", "sql": "TEXT NULL"},
    {"name": "start_time", "label": "Start time", "sql": "DATETIME NULL"},
    {"name": "end_time", "label": "End time", "sql": "DATETIME NULL"},
    {"name": "duration_hrs", "label": "Duration (hours)", "sql": "FLOAT DEFAULT 0"},
    {"name": "event_category", "label": "Event category", "sql": "VARCHAR(32) NULL"},
    {"name": "event_category_source", "label": "Event category source", "sql": "VARCHAR(8) NULL", "internal": True},
]

SOLAR_WEATHER_FIELD = {
    "name": "weather",
    "label": "Weather",
    "sql": "VARCHAR(100) NULL",
}
SOLAR_BREAKDOWN_CATEGORY_FIELDS = [
    {"name": canonical, "label": f"{category} duration (hours)"}
    for canonical, category in SOLAR_EVENT_CATEGORY_FIELDS.items()
]
SOLAR_BREAKDOWN_MAPPING_FIELDS = [
    next(field for field in BREAKDOWN_CANONICAL_FIELDS if field["name"] == "gen_date"),
    SOLAR_WEATHER_FIELD,
    next(field for field in SOLAR_BREAKDOWN_CATEGORY_FIELDS if field["name"] == "event_category_gf"),
    next(field for field in SOLAR_BREAKDOWN_CATEGORY_FIELDS if field["name"] == "event_category_fm"),
    next(field for field in SOLAR_BREAKDOWN_CATEGORY_FIELDS if field["name"] == "event_category_u"),
    next(field for field in SOLAR_BREAKDOWN_CATEGORY_FIELDS if field["name"] == "event_category_s"),
    next(field for field in BREAKDOWN_CANONICAL_FIELDS if field["name"] == "breakdown_remarks"),
]
SOLAR_MAIN_STRUCTURE_COLUMNS = ("date", "site", "location", "weather")

BREAKDOWN_HEADER_ALIASES = {
    "rds_code": {"rds_code", "rds_pp_code", "equipment_code"},
    "system_name": {"system_name", "system", "subsystem"},
    "standard_component": {"standard_component", "component", "equipment_component"},
    "site": {"site", "site_name", "wind_farm", "wind_farm_name", "plant", "plant_name", "project", "project_name", "location"},
    "state": {"state", "state_name", "statename"},
    "gen_date": {"gen_date", "date", "breakdown_date", "event_date", "generation_date"},
    "loc_no": {"loc_no", "loc_no_", "location_no", "location_number", "wtg", "wtg_no", "wec", "machine_id", "asset_id"},
    "breakdown_remarks": {
        "breakdown_remarks",
        "remarks",
        "remark",
        "breakdown_details",
        "unnamed_19",
        "description",
        "event_description",
    },
    "start_time": {"start_time", "breakdown_start", "start_datetime"},
    "end_time": {"end_time", "breakdown_end", "end_datetime"},
    "duration_hrs": {"duration_hrs", "duration_hours", "duration", "hours", "breakdown_hours"},
    "event_category": {"event_category", "category", "breakdown_category", "event_type"},
}


def _clean_structure_header(value):
    return re.sub(r"\W+", "_", str(value).strip()).lower().strip("_")[:255]


BREAKDOWN_RELATED_TERMS = {
    "remark", "remarks", "error", "errors", "description", "descriptions",
    "breakdown", "fault", "faults", "failure", "failures", "incident",
    "incidents",
}


def _provider_structure_sheet_type(sheet_name):
    name_parts = re.findall(r"[a-z0-9]+", str(sheet_name).lower())
    if is_summary_sheet(sheet_name):
        return None
    if BREAKDOWN_RELATED_TERMS.intersection(name_parts):
        return "breakdown"
    return "main"


def _is_generation_structure_sheet(sheet_name):
    name_parts = set(re.findall(r"[a-z0-9]+", str(sheet_name).lower()))
    return bool(
        name_parts
        & {"generation", "gen", "wtg", "dgr", "turbine", "wind", "daily"}
    )


def _has_breakdown_related_headers(headers):
    return any(
        BREAKDOWN_RELATED_TERMS.intersection(
            re.findall(r"[a-z0-9]+", str(header).lower())
        )
        for header in headers
    )


def _breakdown_header_score(headers):
    header_aliases = {
        "date": {
            "date",
            "gen_date",
            "generation_date",
            "event_date",
            "breakdown_date",
            "failure_date",
            "fault_date",
        },
        "asset": {
            "loc_no",
            "location_no",
            "location_number",
            "wtg",
            "wtg_no",
            "wec",
            "machine",
            "machine_id",
            "asset_id",
            "turbine",
            "turbine_id",
        },
        "remarks": {
            "breakdown_remarks",
            "remarks",
            "remark",
            "breakdown_details",
            "description",
            "event_description",
            "failure_description",
            "fault_description",
            "alarm_description",
            "trip_reason",
            "fault",
            "failure",
        },
    }
    normalized_headers = {_clean_structure_header(header) for header in headers}
    return sum(
        bool(normalized_headers & aliases)
        for aliases in header_aliases.values()
    )


def _has_breakdown_related_content(dataframe):
    for row_index, row in enumerate(_iter_provider_structure_rows(dataframe)):
        if row_index >= 15:
            break
        for value in row:
            if pd.isna(value):
                continue
            if BREAKDOWN_RELATED_TERMS.intersection(
                re.findall(r"[a-z0-9]+", str(value).lower())
            ):
                return True
    return False


def _iter_provider_structure_rows(dataframe):
    yield from dataframe.attrs.get("structure_prefix_rows", [])
    header_row = dataframe.attrs.get("structure_header_row")
    if header_row is not None:
        yield header_row
    yield from dataframe.itertuples(index=False, name=None)


def _is_pure_numeric_value(value):
    if pd.isna(value):
        return False
    text = str(value).strip()
    return bool(re.fullmatch(
        r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?",
        text,
    ))


def _build_breakdown_mapping_options(
    headers,
    dataframe,
    include_cell_values,
    energy_type_name="",
):
    suggestions = _suggest_breakdown_mapping(
        headers,
        energy_type_name=energy_type_name,
    )
    header_options = [
        {
            "name": header,
            "source_header": header,
            "index": option_index,
            "mapped_to": suggestions.get(header, ""),
        }
        for option_index, header in enumerate(headers)
    ]
    if not include_cell_values:
        return header_options

    cell_options = []
    for row in _iter_provider_structure_rows(dataframe):
        if any(_is_pure_numeric_value(value) for value in row):
            break
        for value in row:
            if not pd.isna(value):
                name = str(value).strip()
                if name:
                    cell_options.append({
                        "name": name,
                        "source_header": _clean_structure_header(name),
                        "index": len(cell_options),
                        "mapped_to": "",
                        "cell_text_option": True,
                    })
    return cell_options or header_options


def _find_breakdown_source_indexes(sheets):
    explicit_indexes = [
        index
        for index, sheet in enumerate(sheets)
        if _provider_structure_sheet_type(sheet["name"]) == "breakdown"
    ]
    if explicit_indexes:
        return explicit_indexes

    header_candidates = [
        (index, _breakdown_header_score(sheet["headers"]))
        for index, sheet in enumerate(sheets)
    ]
    header_candidates = [
        candidate for candidate in header_candidates if candidate[1] >= 2
    ]
    if header_candidates:
        highest_score = max(score for _, score in header_candidates)
        strongest_candidates = [
            index
            for index, score in header_candidates
            if score == highest_score
        ]
        generation_candidates = [
            index
            for index in strongest_candidates
            if _is_generation_structure_sheet(sheets[index]["name"])
        ]
        if generation_candidates:
            return [generation_candidates[0]]
        return strongest_candidates

    eligible_indexes = [
        index
        for index, sheet in enumerate(sheets)
        if _provider_structure_sheet_type(sheet["name"]) == "main"
    ]
    if not eligible_indexes:
        return []

    named_indexes = [
        index
        for index in eligible_indexes
        if _is_generation_structure_sheet(sheets[index]["name"])
    ]
    source_index = named_indexes[0] if named_indexes else eligible_indexes[0]
    source_sheet = sheets[source_index]
    if (
        _has_breakdown_related_headers(source_sheet["headers"])
        or source_sheet.get("has_breakdown_related_content", False)
    ):
        return [source_index]
    return []


def _read_provider_structure_sheet(dataframe):
    first_nonempty_row = None
    header_row = None
    for row_index, row in enumerate(dataframe.itertuples(index=False, name=None)):
        values = [
            value for value in row
            if not pd.isna(value) and (not isinstance(value, str) or value.strip())
        ]
        if values and first_nonempty_row is None:
            first_nonempty_row = row_index
        if len(values) > 1:
            header_row = row_index
            break

    if header_row is None:
        header_row = first_nonempty_row
    if header_row is None:
        return pd.DataFrame()

    headers = [
        "" if pd.isna(value) else str(value).strip()
        for value in dataframe.iloc[header_row].tolist()
    ]
    result = dataframe.iloc[header_row + 1:].copy()
    result.columns = headers
    result.attrs["structure_prefix_rows"] = [
        tuple(row)
        for row in dataframe.iloc[:header_row].itertuples(index=False, name=None)
    ]
    result.attrs["structure_header_row"] = tuple(headers)
    return result


def _read_provider_structure(file_path, file_ext, is_solar=False):
    if is_solar:
        from core.solar_excel import read_excel_sheets
        return read_excel_sheets(file_path, file_ext, is_solar=True)
    if file_ext == ".csv":
        sheets = {"main": pd.read_csv(file_path, header=None)}
    elif file_ext in {".xlsx", ".xlsm"}:
        sheets = pd.read_excel(file_path, sheet_name=None, header=None, engine="openpyxl")
    elif file_ext == ".xlsb":
        sheets = pd.read_excel(file_path, sheet_name=None, header=None, engine="pyxlsb")
    elif file_ext == ".ods":
        sheets = pd.read_excel(file_path, sheet_name=None, header=None, engine="odf")
    elif file_ext == ".xls":
        sheets = pd.read_excel(file_path, sheet_name=None, header=None, engine="xlrd")
    else:
        raise ValueError(f"Unsupported file type: {file_ext}")
    return {
        sheet_name: _read_provider_structure_sheet(dataframe)
        for sheet_name, dataframe in sheets.items()
    }


def _suggest_breakdown_mapping(headers, energy_type_name=""):
    suggestions = {}
    used_canonical = set()
    solar_category_aliases = {
        "fm": {"fm", "fm_hrs", "fm_hours", "force_majeure"},
        "gf": {"gf", "gf_hrs", "gf_hours", "grid_failure"},
        "u": {"u", "u_hrs", "u_hours", "unscheduled"},
        "s": {"s", "s_hrs", "s_hours", "scheduled"},
    }
    for header in headers:
        if "solar" in energy_type_name.lower():
            if header in {"weather", "weather_condition", "weather_type", "condition"}:
                suggestions[header] = "weather"
                used_canonical.add("weather")
                continue
            for canonical, category in SOLAR_EVENT_CATEGORY_FIELDS.items():
                if (
                    header in solar_category_aliases[category.lower()]
                    and canonical not in used_canonical
                ):
                    suggestions[header] = canonical
                    used_canonical.add(canonical)
                    break
            if header in suggestions:
                continue
        for field in BREAKDOWN_CANONICAL_FIELDS:
            canonical = field["name"]
            if field.get("system") or field.get("internal") or canonical in used_canonical:
                continue
            if header in BREAKDOWN_HEADER_ALIASES[canonical] or header == canonical:
                suggestions[header] = canonical
                used_canonical.add(canonical)
                break
    return suggestions


def _ensure_solar_weather_column(cursor, table_name):
    cursor.execute(f"SHOW COLUMNS FROM `{table_name}`")
    existing_columns = {row[0].lower() for row in cursor.fetchall()}
    if "weather" not in existing_columns:
        cursor.execute(
            f"ALTER TABLE `{table_name}` ADD COLUMN `weather` TEXT NULL"
        )


def _create_provider_structure_tables(pending):
    provider_name = pending["provider_name"]
    energy_type_name = pending["energy_type_name"]
    selected_username = pending["selected_username"]
    provider_obj, _ = Provider.objects.get_or_create(name=provider_name)
    UserProvider.objects.get_or_create(user_id=pending["user_id"], provider=provider_obj)
    created_tables = []
    mappings_by_sheet = pending.get("mappings", {})

    for sheet_index, sheet in enumerate(pending["sheets"]):
        sheet_type = _provider_structure_sheet_type(sheet["name"])
        if not sheet["headers"] or sheet_type is None:
            continue
        base_name = f"{selected_username}_{provider_name}_{energy_type_name}"
        is_fallback_source = pending.get("breakdown_source_sheet_index") == sheet_index
        table_types = []
        if sheet_type == "main":
            table_types.append(False)
        if sheet_type == "breakdown" or is_fallback_source:
            table_types.append(True)

        for is_breakdown in table_types:
            table_name = f"{base_name}_breakdowndata" if is_breakdown else base_name
            if is_breakdown:
                mapping = mappings_by_sheet.get(str(sheet_index), {})
                selected = list(mapping.items())
                selected_fields = {canonical for _, canonical in selected}
                if (
                    "solar" in energy_type_name
                    and not selected_fields & set(SOLAR_EVENT_CATEGORY_FIELDS)
                ):
                    raise ValueError("Map at least one solar FM/GF/U/S duration column.")
                missing = required_breakdown_fields(selected_fields) - selected_fields
                if missing:
                    raise ValueError(
                        "Map a source column to each required field before continuing: "
                        + ", ".join(sorted(missing))
                    )
                breakdown_fields = list(BREAKDOWN_CANONICAL_FIELDS)
                if "solar" in energy_type_name:
                    breakdown_fields.append(SOLAR_WEATHER_FIELD)
                column_defs = [
                    f"`{field['name']}` {field['sql']}"
                    for field in breakdown_fields
                ]
            else:
                headers = list(dict.fromkeys(sheet["headers"]))
                if "solar" in energy_type_name:
                    for required_header in SOLAR_MAIN_STRUCTURE_COLUMNS:
                        if required_header not in headers:
                            headers.append(required_header)
                column_defs = []
                for header in headers:
                    if "solar" in energy_type_name and header == "date":
                        column_defs.append("`date` DATE NULL")
                    elif "solar" in energy_type_name and header in {"site", "location"}:
                        column_defs.append(f"`{header}` VARCHAR(255) NULL")
                    else:
                        column_defs.append(f"`{header}` TEXT NULL")

            column_names = {definition.split("`", 2)[1] for definition in column_defs}
            for metadata_column in ("provider", "energy_type", "uploaded_by"):
                if is_breakdown and metadata_column == "energy_type":
                    continue
                if metadata_column not in column_names:
                    column_defs.append(f"`{metadata_column}` TEXT NULL")

            table_charset = (
                " DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
                if is_breakdown
                else ""
            )
            if "solar" in energy_type_name and not is_breakdown:
                create_sql = f"""
                    CREATE TABLE IF NOT EXISTS `{table_name}` (
                        `id` INT AUTO_INCREMENT PRIMARY KEY,
                        {", ".join(column_defs)},
                        UNIQUE KEY uniq_record (`date`, `site`, `location`)
                    ){table_charset}
                """
            else:
                create_sql = f"""
                    CREATE TABLE IF NOT EXISTS `{table_name}` (
                        `id` INT AUTO_INCREMENT PRIMARY KEY,
                        {", ".join(column_defs)}
                    ){table_charset}
                """
            with connection.cursor() as cursor:
                cursor.execute(create_sql)
                if is_breakdown:
                    cursor.execute(f"SHOW COLUMNS FROM `{table_name}`")
                    existing_columns = {row[0].lower() for row in cursor.fetchall()}
                    for field in breakdown_fields:
                        if field["name"] not in existing_columns:
                            cursor.execute(
                                f"ALTER TABLE `{table_name}` ADD COLUMN "
                                f"`{field['name']}` {field['sql']}"
                            )
                    ProviderColumnMapping.objects.filter(table_name=table_name).delete()
                    ProviderColumnMapping.objects.bulk_create([
                        ProviderColumnMapping(
                            table_name=table_name,
                            source_header=source,
                            canonical_header=canonical,
                            user_id=pending["user_id"],
                            provider=provider_obj,
                        )
                        for source, canonical in selected
                    ])
                elif "solar" in energy_type_name:
                    _ensure_solar_weather_column(cursor, table_name)
            created_tables.append(table_name)
    return list(dict.fromkeys(created_tables))


@login_required
def add_provider_with_structure(request):
    if not request.user.is_superuser:
        messages.error(request, "Access restricted: Only administrators can configure providers and tables.")
        return redirect("dashboard")

    energy_types = EnergyType.objects.all()
    staff_users = User.objects.filter(is_superuser=False)

    # ------------------ POST logic ------------------
    if request.method == 'POST':

        # DELETE specific table
        if 'delete_table_name' in request.POST:
            table_to_delete = request.POST.get('delete_table_name')
            try:
                with connection.cursor() as cursor:
                    cursor.execute(f"DROP TABLE IF EXISTS `{table_to_delete}`")
                messages.success(request, f"Table '{table_to_delete}' deleted successfully.")
            except Exception as e:
                messages.error(request, f"Error deleting table: {str(e)}")
            return redirect("add_provider")

        # DELETE provider and related tables
        elif 'delete_id' in request.POST:
            delete_id = request.POST.get('delete_id')
            try:
                provider = Provider.objects.get(id=delete_id)
                provider_clean = provider.name.lower().replace(' ', '_')

                with connection.cursor() as cursor:
                    for energy in EnergyType.objects.all():
                        for user in staff_users:
                            base = f"{user.username.lower()}_{provider_clean}_{energy.name.lower().replace(' ', '_')}"
                            cursor.execute(f"DROP TABLE IF EXISTS `{base}`")
                            cursor.execute(f"DROP TABLE IF EXISTS `{base}_breakdowndata`")

                provider.delete()
                messages.success(request, "Provider and all related tables deleted successfully.")
            except Exception as e:
                messages.error(request, f"Error deleting provider: {str(e)}")
            return redirect("add_provider")

        if request.POST.get("action") == "preview_structure":
            provider_name = re.sub(
                r"[^a-z0-9_]+",
                "_",
                request.POST.get("provider_name", "").strip().lower().replace(" ", "_"),
            ).strip("_")
            selected_username = request.POST.get("selected_user", "").strip().lower()
            energy_type_id = request.POST.get("energy_type")
            structure_file = request.FILES.get("structure_file")

            if not all([provider_name, selected_username, energy_type_id, structure_file]):
                messages.error(request, "User, provider, energy type, and structure file are required.")
                return redirect("add_provider")

            try:
                user_obj = User.objects.get(username=selected_username, is_superuser=False)
                energy_type = EnergyType.objects.get(id=energy_type_id)
            except (User.DoesNotExist, EnergyType.DoesNotExist):
                messages.error(request, "Select a valid user and energy type.")
                return redirect("add_provider")

            energy_type_name = re.sub(
                r"[^a-z0-9_]+",
                "_",
                energy_type.name.strip().lower().replace(" ", "_"),
            ).strip("_")
            fs = FileSystemStorage()
            filename = fs.save(structure_file.name, structure_file)
            try:
                sheets = _read_provider_structure(
                    fs.path(filename),
                    os.path.splitext(filename)[1].lower(),
                    is_solar="solar" in energy_type_name,
                )
                pending_sheets = []
                for sheet_name, dataframe in sheets.items():
                    if _provider_structure_sheet_type(sheet_name) is None:
                        continue
                    header_entries = [
                        (column_index, _clean_structure_header(header))
                        for column_index, header in enumerate(dataframe.columns)
                    ]
                    header_entries = [
                        (column_index, header)
                        for column_index, header in header_entries
                        if header
                    ]
                    headers = [header for _, header in header_entries]
                    if headers:
                        has_related_content = _has_breakdown_related_content(dataframe)
                        pending_sheets.append({
                            "name": str(sheet_name),
                            "headers": headers,
                            "has_breakdown_related_content": has_related_content,
                            "mapping_options": _build_breakdown_mapping_options(
                                headers,
                                dataframe,
                                include_cell_values=False,
                                energy_type_name=energy_type_name,
                            ),
                            "cell_mapping_options": _build_breakdown_mapping_options(
                                headers,
                                dataframe,
                                include_cell_values=has_related_content,
                                energy_type_name=energy_type_name,
                            ),
                        })
                if not pending_sheets:
                    raise ValueError("The uploaded file does not contain any column headers.")
            except Exception as error:
                messages.error(request, f"Could not read the structure file: {error}")
                return redirect("add_provider")
            finally:
                fs.delete(filename)

            pending = {
                "provider_name": provider_name,
                "selected_username": user_obj.username.lower(),
                "user_id": user_obj.id,
                "energy_type_name": energy_type_name,
                "sheets": pending_sheets,
            }
            breakdown_sheet_indexes = _find_breakdown_source_indexes(pending_sheets)
            fallback_breakdown_index = next(
                (
                    index for index in breakdown_sheet_indexes
                    if _provider_structure_sheet_type(pending_sheets[index]["name"]) == "main"
                ),
                None,
            )
            if fallback_breakdown_index is not None:
                pending["breakdown_source_sheet_index"] = fallback_breakdown_index
                fallback_sheet = pending_sheets[fallback_breakdown_index]
                fallback_options = fallback_sheet["cell_mapping_options"]
                fallback_sheet["mapping_options"] = fallback_options
                cell_text_headers = [
                    option["source_header"]
                    for option in fallback_options
                    if option.get("cell_text_option")
                ]
                if cell_text_headers:
                    fallback_sheet["headers"] = cell_text_headers
            for sheet in pending_sheets:
                sheet.pop("cell_mapping_options", None)

            breakdown_sheets = []
            for sheet_index, sheet in enumerate(pending_sheets):
                if sheet_index not in breakdown_sheet_indexes:
                    continue
                breakdown_sheets.append({
                    "index": sheet_index,
                    "name": sheet["name"],
                    "headers": sheet["mapping_options"],
                })

            if not breakdown_sheets:
                try:
                    created_tables = _create_provider_structure_tables(pending)
                    messages.success(request, f"Created tables: {', '.join(created_tables)}")
                except Exception as error:
                    messages.error(request, f"Could not create provider tables: {error}")
                return redirect("add_provider")
            if len(breakdown_sheets) > 1:
                messages.error(
                    request,
                    "Only one breakdown sheet can be configured per provider table. "
                    "Please upload a structure file with a single breakdown sheet.",
                )
                return redirect("add_provider")

            request.session["pending_provider_structure"] = pending
            return render(request, "add_provider.html", {
                "providers": Provider.objects.all(),
                "energy_types": energy_types,
                "users": staff_users,
                "breakdown_wizard": True,
                "breakdown_sheets": breakdown_sheets,
                "solar_category_mapping": "solar" in energy_type_name,
                "canonical_fields": (
                    SOLAR_BREAKDOWN_MAPPING_FIELDS
                    if "solar" in energy_type_name
                    else [
                        field for field in BREAKDOWN_CANONICAL_FIELDS
                        if not field.get("system") and not field.get("internal")
                    ]
                ),
                "multi_source_fields": sorted(MULTI_SOURCE_BREAKDOWN_FIELDS),
                "provider_name": provider_name.replace("_", " ").title(),
                "energy_type_name": energy_type.name,
                "selected_username": user_obj.username,
            })

        if request.POST.get("action") == "confirm_structure":
            pending = request.session.get("pending_provider_structure")
            if not pending:
                messages.error(request, "The structure preview expired. Please upload the structure file again.")
                return redirect("add_provider")

            mappings = {}
            try:
                for sheet_index, sheet in enumerate(pending["sheets"]):
                    if (
                        _provider_structure_sheet_type(sheet["name"]) != "breakdown"
                        and pending.get("breakdown_source_sheet_index") != sheet_index
                    ):
                        continue
                    mapping = {}
                    used_canonical = set()
                    solar_energy = "solar" in pending["energy_type_name"]
                    if solar_energy:
                        allowed_mapping_fields = {
                            field["name"] for field in SOLAR_BREAKDOWN_MAPPING_FIELDS
                        }
                    else:
                        allowed_mapping_fields = {
                            field["name"]
                            for field in BREAKDOWN_CANONICAL_FIELDS
                            if not field.get("system") and not field.get("internal")
                        }
                    mapping_options = sheet.get("mapping_options") or [
                        {
                            "index": index,
                            "source_header": source_header,
                        }
                        for index, source_header in enumerate(sheet["headers"])
                    ]
                    for option in mapping_options:
                        source_header = option["source_header"]
                        canonical = request.POST.get(
                            f"map_{sheet_index}_{option['index']}", ""
                        ).strip()
                        if not canonical:
                            continue
                        canonical_field = next(
                            (
                                field for field in BREAKDOWN_CANONICAL_FIELDS
                                if field["name"] == canonical
                                and not field.get("system")
                                and not field.get("internal")
                            ),
                            None,
                        )
                        if canonical in allowed_mapping_fields:
                            canonical_field = canonical_field or {"name": canonical}
                        if not canonical_field:
                            raise ValueError(f"Invalid canonical field selected for '{source_header}'.")
                        if source_header in mapping:
                            if mapping[source_header] != canonical:
                                raise ValueError(
                                    f"Multiple options refer to source column '{source_header}' "
                                    "but are mapped to different fields."
                                )
                            continue
                        if (
                            canonical in used_canonical
                            and canonical not in MULTI_SOURCE_BREAKDOWN_FIELDS
                        ):
                            raise ValueError(
                                f"More than one source column is mapped to '{canonical}'. "
                                "Only asset ID and remarks support combining source columns."
                            )
                        mapping[source_header] = canonical
                        used_canonical.add(canonical)
                    if (
                        solar_energy
                        and not used_canonical & set(SOLAR_EVENT_CATEGORY_FIELDS)
                    ):
                        raise ValueError("Map at least one solar FM/GF/U/S duration column.")
                    required_fields = required_breakdown_fields(mapping.values())
                    missing_fields = required_fields - used_canonical
                    if missing_fields:
                        raise ValueError(
                            "Every breakdown sheet must map Event date, Machine / asset ID, "
                            "and Breakdown remarks. Missing: "
                            + ", ".join(sorted(missing_fields))
                        )
                    mappings[str(sheet_index)] = mapping

                pending["mappings"] = mappings
                created_tables = _create_provider_structure_tables(pending)
            except Exception as error:
                messages.error(request, f"Could not create provider tables: {error}")
                return redirect("add_provider")

            request.session.pop("pending_provider_structure", None)
            messages.success(request, f"Created tables: {', '.join(created_tables)}")
            return redirect("add_provider")

        if request.POST.get("action") == "cancel_structure":
            request.session.pop("pending_provider_structure", None)
            return redirect("add_provider")

        # ------------------ ADD provider & create tables ------------------
        provider_name = request.POST.get("provider_name", "").strip().lower().replace(' ', '_')
        energy_type_id = request.POST.get("energy_type")
        structure_file = request.FILES.get("structure_file")
        selected_username = request.POST.get("selected_user")

        if not provider_name or not energy_type_id or not structure_file or not selected_username:
            messages.error(request, "All fields are required.")
            return redirect("add_provider")

        try:
            user_obj = User.objects.get(username=selected_username)
        except:
            messages.error(request, "Invalid user selected.")
            return redirect("add_provider")

        try:
            energy_type = EnergyType.objects.get(id=energy_type_id)
            energy_type_name = energy_type.name.strip().lower().replace(" ", "_")
        except:
            messages.error(request, "Invalid energy type selected.")
            return redirect("add_provider")

        provider_obj, _ = Provider.objects.get_or_create(name=provider_name)
        UserProvider.objects.get_or_create(user=user_obj, provider=provider_obj)

        fs = FileSystemStorage()
        filename = fs.save(structure_file.name, structure_file)
        file_path = fs.path(filename)

        try:
            file_ext = os.path.splitext(filename)[1].lower()

            if file_ext == ".csv":
                sheets = {"main": pd.read_csv(file_path)}
            elif file_ext == ".xls":
                try:
                    xlsx_path = file_path + "x"
                    convert_xls_to_xlsx(file_path, xlsx_path)
                    sheets = pd.read_excel(xlsx_path, engine="openpyxl", sheet_name=None)
                    os.remove(xlsx_path)
                except:
                    sheets = {"main": pd.read_html(file_path)[0]}
            elif file_ext in [".xlsx", ".xlsm", ".xlsb"]:
                sheets = pd.read_excel(file_path, engine="openpyxl", sheet_name=None)
            elif file_ext == ".ods":
                sheets = pd.read_excel(file_path, engine="odf", sheet_name=None)
            else:
                messages.error(request, f"Unsupported file type: {file_ext}")
                return redirect("add_provider")

            created_tables = []

            # ------------------ CREATE TABLES ------------------
            for sheet_name, df in sheets.items():

                if df.empty:
                    continue

                sheet_type = _provider_structure_sheet_type(sheet_name)
                if sheet_type is None:
                    continue
                if sheet_type == "breakdown":
                    table_name = f"{selected_username.lower()}_{provider_name}_{energy_type_name}_breakdowndata"
                else:
                    table_name = f"{selected_username.lower()}_{provider_name}_{energy_type_name}"

                df.columns = [
                    re.sub(r'\W+', '_', str(col).strip()).lower().strip('_')
                    for col in df.columns
                ]

                is_solar = "solar" in energy_type_name.lower()

                # Ensure required cols for solar
                if is_solar:
                    for rc in SOLAR_MAIN_STRUCTURE_COLUMNS:
                        if rc not in df.columns:
                            df[rc] = ""

                # Build column defs
                column_defs = []
                for col in df.columns:
                    if sheet_type == "breakdown" and col == "energy_type":
                        continue
                    if is_solar and col == "date":
                        column_defs.append("`date` DATE NOT NULL")
                    elif is_solar and col in ["site", "location"]:
                        column_defs.append(f"`{col}` VARCHAR(255) NOT NULL")
                    else:
                        column_defs.append(f"`{col}` TEXT")

                column_defs.append("`provider` TEXT")
                if sheet_type != "breakdown":
                    column_defs.append("`energy_type` TEXT")
                column_defs.append("`uploaded_by` TEXT")

                if is_solar:
                    create_sql = f"""
                        CREATE TABLE IF NOT EXISTS `{table_name}` (
                            `id` INT AUTO_INCREMENT PRIMARY KEY,
                            {", ".join(column_defs)},
                            UNIQUE KEY uniq_record (`date`, `site`, `location`)
                        );
                    """
                else:
                    create_sql = f"""
                        CREATE TABLE IF NOT EXISTS `{table_name}` (
                            `id` INT AUTO_INCREMENT PRIMARY KEY,
                            {", ".join(column_defs)}
                        );
                    """

                with connection.cursor() as cursor:
                    cursor.execute(create_sql)
                    if is_solar and sheet_type != "breakdown":
                        _ensure_solar_weather_column(cursor, table_name)
                    if is_solar:
                        try:
                            cursor.execute(
                                f"ALTER TABLE `{table_name}` "
                                "ADD UNIQUE KEY uniq_record (`date`, `site`, `location`);"
                            )
                        except:
                            pass

                created_tables.append(table_name)

            if created_tables:
                messages.success(request, f"✅ Created tables: {', '.join(created_tables)}")
            else:
                messages.warning(request, "No valid sheets found to create tables.")

        except Exception as e:
            messages.error(request, f"❌ Error creating table: {str(e)}")

        finally:
            fs.delete(filename)

        return redirect("add_provider")

    # ------------------ GET logic ------------------
    providers = Provider.objects.all()
    with connection.cursor() as cursor:
        cursor.execute("SHOW TABLES;")
        all_tables = [row[0] for row in cursor.fetchall()]

    provider_table_map = {}
    for provider in providers:
        key = provider.name.strip().lower().replace(' ', '_')
        related_tables = [t for t in all_tables if f"_{key}_" in t]
        provider_table_map[provider.name] = related_tables

    return render(request, 'add_provider.html', {
        'providers': providers,
        'energy_types': energy_types,
        'provider_table_map': provider_table_map,
        'users': staff_users,
    })

from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.db import connection
from accounts.models import Provider

from django.contrib.auth.decorators import login_required
from django.shortcuts import render, redirect
from django.db import connection
from accounts.models import Provider
from django.contrib import messages

from django.contrib import messages
from django.shortcuts import redirect
from django.db import connection
from accounts.models import Provider

from django.shortcuts import render, redirect
from django.contrib import messages
from django.db import connection
from .models import Provider  # or your actual Provider model

from django.shortcuts import render, redirect
from django.contrib import messages
from django.db import connection
from .models import Provider  # ✅ Moved this to the top — keep it here

@login_required
def view_existing_providers(request):
    if not request.user.is_superuser:
        messages.error(request, "Access restricted: Only administrators can manage providers and tables.")
        return redirect("dashboard")

    if request.method == "POST":
        table_to_delete = request.POST.get("delete_table_name")
        if table_to_delete:
            try:
                with connection.cursor() as cursor:
                    cursor.execute(f"DROP TABLE IF EXISTS `{table_to_delete}`")
                from core.cache_utils import invalidate_solar_metadata_cache
                invalidate_solar_metadata_cache()
                messages.success(request, f"Table {table_to_delete} deleted successfully.")
            except Exception as e:
                messages.error(request, f"❌ Error deleting table: {str(e)}")
            return redirect("existing_providers")

        provider_id = request.POST.get("delete_provider_id")
        if provider_id:
            try:
                provider = Provider.objects.get(id=provider_id)
                with connection.cursor() as cursor:
                    cursor.execute("SHOW TABLES;")
                    all_tables = [row[0] for row in cursor.fetchall()]
                    provider_tables = [t for t in all_tables if provider.name.lower() in t.lower()]
                    for table in provider_tables:
                        cursor.execute(f"DROP TABLE IF EXISTS `{table}`")
                provider.delete()
                from core.cache_utils import invalidate_solar_metadata_cache
                invalidate_solar_metadata_cache()
                messages.success(request, f"✅ Provider '{provider.name}' and all related tables deleted.")
            except Provider.DoesNotExist:
                messages.error(request, "❌ Provider not found.")
            except Exception as e:
                messages.error(request, f"❌ Error deleting provider: {str(e)}")
            return redirect("existing_providers")

    # ✅ GET request — display providers and their tables
    providers = Provider.objects.all()

    with connection.cursor() as cursor:
        cursor.execute("SHOW TABLES;")
        all_tables = [row[0] for row in cursor.fetchall()]

    provider_table_map = {}
    for provider in providers:
        matching_tables = [t for t in all_tables if provider.name.lower() in t.lower()]
        provider_table_map[provider.name] = matching_tables

    return render(request, "view_existing_providers.html", {
        "providers": providers,
        "provider_table_map": provider_table_map
    })










from django.contrib.auth.decorators import login_required
from django.shortcuts import render, redirect
from django.contrib import messages
from django.core.files.storage import FileSystemStorage
from django.db import connection
from django.contrib.auth.models import User
import pandas as pd
import os
import re
try:
    import xlrd
except ImportError:
    xlrd = None
from openpyxl import Workbook
from accounts.models import EnergyType


from django.contrib.auth.decorators import login_required
from django.shortcuts import render, redirect
from django.contrib import messages
from django.core.files.storage import FileSystemStorage
from django.db import connection
import pandas as pd
import os, re
try:
    import xlrd
except ImportError:
    xlrd = None
from openpyxl import Workbook


# One common DSM table
DSM_TABLE_NAME = "dsm_data"


# --- helper: convert .xls to .xlsx ---
def convert_xls_to_xlsx(xls_path, xlsx_path):
    book = xlrd.open_workbook(xls_path)
    sheet = book.sheet_by_index(0)
    wb = Workbook()
    ws = wb.active
    for row in range(sheet.nrows):
        ws.append(sheet.row_values(row))
    wb.save(xlsx_path)
    return xlsx_path


@login_required
def add_dsm_structure(request):

    # ----------- DELETE DSM TABLE -----------
    if request.method == "POST" and "delete_dsm_table" in request.POST:
        try:
            with connection.cursor() as cursor:
                cursor.execute(f"DROP TABLE IF EXISTS `{DSM_TABLE_NAME}`")
            messages.success(request, f"🗑️ Deleted table '{DSM_TABLE_NAME}' successfully.")
        except Exception as e:
            messages.error(request, f"❌ Error deleting table: {e}")
        return redirect("add_dsm_structure")

    # ----------- ADD SINGLE COLUMN -----------
    if request.method == "POST" and "add_column" in request.POST:

        col_name = request.POST.get("column_name", "").strip()
        col_type = request.POST.get("column_type", "TEXT").strip().upper()

        if not col_name:
            messages.error(request, "Please enter a column name.")
            return redirect("add_dsm_structure")

        col_name = re.sub(r"\W+", "_", col_name.lower()).strip("_")
        if not col_name:
            messages.error(request, "Invalid column name.")
            return redirect("add_dsm_structure")

        valid_types = ["TEXT", "INT", "FLOAT", "DATE"]
        if col_type not in valid_types:
            col_type = "TEXT"

        try:
            with connection.cursor() as cursor:
                cursor.execute("SHOW TABLES;")
                tables = [r[0] for r in cursor.fetchall()]
                if DSM_TABLE_NAME not in tables:
                    messages.error(request, "⚠️ DSM table does not exist. Upload structure file first.")
                    return redirect("add_dsm_structure")

                cursor.execute(f"SHOW COLUMNS FROM `{DSM_TABLE_NAME}`;")
                existing = [r[0].lower() for r in cursor.fetchall()]
                if col_name in existing:
                    messages.warning(request, f"Column '{col_name}' already exists.")
                    return redirect("add_dsm_structure")

                cursor.execute(f"ALTER TABLE `{DSM_TABLE_NAME}` ADD COLUMN `{col_name}` {col_type};")

            messages.success(request, f"✅ Column '{col_name}' ({col_type}) added successfully!")
        except Exception as e:
            messages.error(request, f"❌ Failed to add column: {e}")

        return redirect("add_dsm_structure")

    # ----------- UPLOAD STRUCTURE FILE (DROP + RECREATE) -----------
    if request.method == "POST" and "structure_file" in request.FILES:

        structure_file = request.FILES["structure_file"]
        fs = FileSystemStorage()
        filename = fs.save(structure_file.name, structure_file)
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
                messages.error(request, f"Unsupported file type: {ext}")
                return redirect("add_dsm_structure")

            if df.empty:
                messages.warning(request, "Uploaded file is empty.")
                return redirect("add_dsm_structure")

            # Clean column names
            cleaned = []
            seen = {}

            for col in df.columns:
                c = re.sub(r"\W+", "_", str(col).strip()).lower().strip("_") or "col"
                if c not in seen:
                    seen[c] = 0
                    cleaned.append(c)
                else:
                    seen[c] += 1
                    cleaned.append(f"{c}_{seen[c]}")

            # Extra internal columns
            extra_cols = [
                "`username` TEXT",
                "`energy_type` TEXT",
                "`provider` TEXT",
                
            ]

            dynamic = [f"`{c}` TEXT" for c in cleaned]

            create_sql = f"""
                CREATE TABLE IF NOT EXISTS `{DSM_TABLE_NAME}` (
                    `id` INT AUTO_INCREMENT PRIMARY KEY,
                    {', '.join(dynamic + extra_cols)}
                );
            """

            with connection.cursor() as cursor:
                cursor.execute(f"DROP TABLE IF EXISTS `{DSM_TABLE_NAME}`")
                cursor.execute(create_sql)

            messages.success(request, f"🚀 DSM Table '{DSM_TABLE_NAME}' created with {len(cleaned)} columns!")

        except Exception as e:
            messages.error(request, f"❌ Failed to create table: {e}")
        finally:
            fs.delete(filename)

        return redirect("add_dsm_structure")

    # ----------- CHECK TABLE -----------
    with connection.cursor() as cursor:
        cursor.execute("SHOW TABLES;")
        tables = [row[0] for row in cursor.fetchall()]
    table_exists = DSM_TABLE_NAME in tables

    return render(request, "add_dsm_structure.html", {
        "dsm_table_name": DSM_TABLE_NAME,
        "table_exists": table_exists,
    })




from django.contrib.auth.decorators import login_required
from django.shortcuts import render, redirect
from django.contrib import messages
from django.core.files.storage import FileSystemStorage
from django.db import connection
import pandas as pd
import os
import re
try:
    import xlrd
except ImportError:
    xlrd = None
from openpyxl import Workbook

# ---------- constants ----------
PM_TABLE_NAME = "preventive_maintenance_data"

from django.contrib.auth.decorators import login_required
from django.shortcuts import render, redirect
from django.contrib import messages
from django.core.files.storage import FileSystemStorage
from django.db import connection
import pandas as pd
import os, re
try:
    import xlrd
except ImportError:
    xlrd = None
from openpyxl import Workbook

PM_TABLE_NAME = "preventive_maintenance_data"

# --- helper: convert old .xls to .xlsx ---
def convert_xls_to_xlsx(xls_path, xlsx_path):
    book = xlrd.open_workbook(xls_path)
    sheet = book.sheet_by_index(0)
    wb = Workbook()
    ws = wb.active
    for row in range(sheet.nrows):
        ws.append(sheet.row_values(row))
    wb.save(xlsx_path)
    return xlsx_path


@login_required
def add_pm_structure(request):
    """
    Upload or modify preventive maintenance table structure.
    - Upload file → drop & recreate structure.
    - Manual form → add a new column without replacing table.
    """

    # --- Delete Table ---
    if request.method == "POST" and "delete_pm_table" in request.POST:
        try:
            with connection.cursor() as cursor:
                cursor.execute(f"DROP TABLE IF EXISTS `{PM_TABLE_NAME}`")
            messages.success(request, f"✅ Table '{PM_TABLE_NAME}' deleted successfully.")
        except Exception as e:
            messages.error(request, f"❌ Error deleting table: {str(e)}")
        return redirect("add_pm_structure")

    # --- Add Single Column Manually ---
    if request.method == "POST" and "add_column" in request.POST:
        col_name = request.POST.get("column_name", "").strip()
        col_type = request.POST.get("column_type", "TEXT").strip().upper()

        if not col_name:
            messages.error(request, "Please provide a column name.")
            return redirect("add_pm_structure")

        # clean column name
        col_name = re.sub(r"\W+", "_", col_name.lower()).strip("_")
        if not col_name:
            messages.error(request, "Invalid column name.")
            return redirect("add_pm_structure")

        # validate type
        valid_types = ["TEXT", "INT", "FLOAT", "DATE"]
        if col_type not in valid_types:
            col_type = "TEXT"

        try:
            with connection.cursor() as cursor:
                cursor.execute(f"SHOW TABLES;")
                tables = [r[0] for r in cursor.fetchall()]
                if PM_TABLE_NAME not in tables:
                    messages.error(request, "⚠️ Table does not exist yet. Create structure first.")
                    return redirect("add_pm_structure")

                # check if already exists
                cursor.execute(f"SHOW COLUMNS FROM `{PM_TABLE_NAME}`;")
                existing = [r[0].lower() for r in cursor.fetchall()]
                if col_name.lower() in existing:
                    messages.warning(request, f"Column '{col_name}' already exists.")
                    return redirect("add_pm_structure")

                cursor.execute(f"ALTER TABLE `{PM_TABLE_NAME}` ADD COLUMN `{col_name}` {col_type};")
            messages.success(request, f"✅ Column '{col_name}' ({col_type}) added successfully!")
        except Exception as e:
            messages.error(request, f"❌ Failed to add column: {e}")
        return redirect("add_pm_structure")

    # --- Upload structure file (replace table) ---
    if request.method == "POST" and "structure_file" in request.FILES:
        structure_file = request.FILES.get("structure_file")
        if not structure_file:
            messages.error(request, "Please choose a structure file.")
            return redirect("add_pm_structure")

        fs = FileSystemStorage()
        filename = fs.save(structure_file.name, structure_file)
        file_path = fs.path(filename)

        try:
            ext = os.path.splitext(filename)[1].lower()
            if ext == ".csv":
                df = pd.read_csv(file_path)
            elif ext == ".xls":
                xlsx_path = file_path + "x"
                convert_xls_to_xlsx(file_path, xlsx_path)
                df = pd.read_excel(xlsx_path, engine="openpyxl", sheet_name=0)
                os.remove(xlsx_path)
            elif ext in [".xlsx", ".xlsm", ".xlsb"]:
                df = pd.read_excel(file_path, engine="openpyxl", sheet_name=0)
            elif ext == ".ods":
                df = pd.read_excel(file_path, engine="odf", sheet_name=0)
            else:
                messages.error(request, f"Unsupported file type: {ext}")
                return redirect("add_pm_structure")

            if df.empty:
                messages.warning(request, "Uploaded file has no data.")
                return redirect("add_pm_structure")

            # clean column names
            cleaned = []
            seen = {}
            for col in df.columns:
                c = re.sub(r"\W+", "_", str(col).strip()).lower().strip("_") or "col"
                if c not in seen:
                    seen[c] = 0
                    cleaned.append(c)
                else:
                    seen[c] += 1
                    cleaned.append(f"{c}_{seen[c]}")

            # build SQL
            extra_cols = [
                "`username` TEXT",
                "`energy_type` TEXT",
                "`checkpoints_period` TEXT",
                "`mw` TEXT",
                "`description` TEXT",
            ]
            dynamic = [f"`{c}` TEXT" for c in cleaned]
            create_sql = f"""
                CREATE TABLE IF NOT EXISTS `{PM_TABLE_NAME}` (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    {', '.join(dynamic + extra_cols)}
                );
            """

            with connection.cursor() as cursor:
                cursor.execute(f"DROP TABLE IF EXISTS `{PM_TABLE_NAME}`")
                cursor.execute(create_sql)

            messages.success(request, f"✅ Created '{PM_TABLE_NAME}' with {len(cleaned)} columns.")
        except Exception as e:
            messages.error(request, f"❌ Error creating table: {e}")
        finally:
            fs.delete(filename)
        return redirect("add_pm_structure")

    # --- Check table existence ---
    with connection.cursor() as cursor:
        cursor.execute("SHOW TABLES;")
        tables = [r[0] for r in cursor.fetchall()]
    table_exists = PM_TABLE_NAME in tables

    return render(request, "add_pm_structure.html", {
        "pm_table_name": PM_TABLE_NAME,
        "table_exists": table_exists,
    })

