import re


OEM_CATEGORY_SHORTHAND_MAP = {
    "S": "SCHEDULED",
    "SCH": "SCHEDULED",
    "PM": "SCHEDULED",
    "PREV": "SCHEDULED",
    "MAINT": "SCHEDULED",
    "ANNUAL": "SCHEDULED",
    "SER": "SCHEDULED",
    "GF": "EXTERNAL_FORCE_MAJEURE",
    "FM": "EXTERNAL_FORCE_MAJEURE",
    "GRID": "EXTERNAL_FORCE_MAJEURE",
    "EXT": "EXTERNAL_FORCE_MAJEURE",
    "E": "EXTERNAL_FORCE_MAJEURE",
    "EB": "EXTERNAL_FORCE_MAJEURE",
    "LS": "EXTERNAL_FORCE_MAJEURE",
    "BM": "FORCED_MAJOR",
    "F": "FORCED_MAJOR",
    "MAJ": "FORCED_MAJOR",
    "MAJOR": "FORCED_MAJOR",
    "BRK": "FORCED_MAJOR",
    "U": "UNSCHEDULED",
    "UNSCH": "UNSCHEDULED",
    "MIN": "UNSCHEDULED",
    "TRIP": "UNSCHEDULED",
    "GEN": "UNSCHEDULED",
}

CANONICAL_EVENT_CATEGORIES = {
    "SCHEDULED",
    "EXTERNAL_FORCE_MAJEURE",
    "FORCED_MAJOR",
    "UNSCHEDULED",
}

SCHEDULED_REMARK_PATTERN = re.compile(
    r"\b(preventive|pm|annual|routine|inspection|greasing|oil\s+sample|"
    r"overhaul|checkup|calibration|servicing|scheduled\s+shutdown|"
    r"grid\s+shutdown)\b",
    re.IGNORECASE,
)
EXTERNAL_REMARK_PATTERN = re.compile(
    r"\b(grid|feeder|eb\s+line|line\s+outage|load\s+shedding|substation|"
    r"tripped\s+e/f|tripped\s+o/c|lightning|curtailment|grid\s+frequency)\b",
    re.IGNORECASE,
)
FORCED_MAJOR_RDS_CODES = {"MDK20", "MDE10", "MDA10"}
GRID_FAILURE_RDS_CODES = {"MXA10"}

GRID_FAILURE_REMARK_PATTERN = re.compile(
    r"\b(grid|feeder|eb\s+line|line\s+outage|load\s+shedding|substation|"
    r"external\s+power|grid\s+failure|grid\s+fault|grid\s+outage)\b",
    re.IGNORECASE,
)
FORCED_MAJOR_REMARK_PATTERN = re.compile(
    r"\b(fm|force\s+majeure|forced\s+major|major\s+failure|"
    r"major\s+breakdown|major\s+outage|"
    r"major\s+fault)\b",
    re.IGNORECASE,
)

BREAKDOWN_DISPLAY_CATEGORIES = {
    "FM": "Forced major",
    "GF": "Grid failure",
    "S": "Scheduled maintenance",
    "U": "Unscheduled maintenance",
}


def event_category_source_code(category):
    value = str(category or "").strip().upper()
    return value if value in BREAKDOWN_DISPLAY_CATEGORIES else None


def normalize_event_category(category):
    if category is None:
        return None
    value = str(category).strip().upper()
    if not value:
        return None
    if value in CANONICAL_EVENT_CATEGORIES:
        return value
    return OEM_CATEGORY_SHORTHAND_MAP.get(value)


def resolve_event_category(category, rds_code, raw_remark, duration_hrs):
    normalized_category = normalize_event_category(category)
    if normalized_category:
        return normalized_category

    rds_code = str(rds_code or "").strip().upper()
    remark = str(raw_remark or "")
    if rds_code == "MXA10":
        return "EXTERNAL_FORCE_MAJEURE"
    if SCHEDULED_REMARK_PATTERN.search(remark):
        return "SCHEDULED"
    if EXTERNAL_REMARK_PATTERN.search(remark):
        return "EXTERNAL_FORCE_MAJEURE"

    try:
        duration = float(duration_hrs)
    except (TypeError, ValueError):
        duration = 0.0
    if duration >= 12.0 or rds_code in FORCED_MAJOR_RDS_CODES:
        return "FORCED_MAJOR"
    return "UNSCHEDULED"


def classify_breakdown_display_category(
    category=None,
    category_source=None,
    raw_remark=None,
    rds_code=None,
    duration_hrs=None,
):
    normalized_category = normalize_event_category(category)
    if normalized_category == "FORCED_MAJOR":
        return "FM"

    source_code = event_category_source_code(category_source)
    if source_code:
        return source_code

    category_code = event_category_source_code(category)
    if category_code:
        return category_code

    category_text = re.sub(r"[^A-Z0-9]+", "", str(category or "").upper())
    explicit_categories = {
        "FORCEDMAJOR": "FM",
        "FORCEMAJEURE": "FM",
        "GRIDFAILURE": "GF",
        "GRIDFAULT": "GF",
        "SCHEDULED": "S",
        "SCHEDULEDMAINTENANCE": "S",
        "UNSCHEDULED": "U",
        "UNSCHEDULEDMAINTENANCE": "U",
    }
    if category_text in explicit_categories:
        return explicit_categories[category_text]

    remark = str(raw_remark or "")
    rds_code = str(rds_code or "").strip().upper()

    if normalized_category == "SCHEDULED":
        return "S"
    if normalized_category == "UNSCHEDULED":
        return "U"
    if normalized_category == "FORCED_MAJOR":
        return "FM"
    if normalized_category == "EXTERNAL_FORCE_MAJEURE":
        if rds_code in GRID_FAILURE_RDS_CODES or GRID_FAILURE_REMARK_PATTERN.search(remark):
            return "GF"
        return "FM"

    if SCHEDULED_REMARK_PATTERN.search(remark):
        return "S"
    if rds_code in GRID_FAILURE_RDS_CODES or GRID_FAILURE_REMARK_PATTERN.search(remark):
        return "GF"
    if FORCED_MAJOR_REMARK_PATTERN.search(remark):
        return "FM"

    resolved_category = resolve_event_category(
        None,
        rds_code,
        remark,
        duration_hrs,
    )
    if resolved_category == "SCHEDULED":
        return "S"
    if resolved_category == "EXTERNAL_FORCE_MAJEURE":
        return "GF" if rds_code in GRID_FAILURE_RDS_CODES else "FM"
    if resolved_category == "FORCED_MAJOR":
        return "FM"
    return "U"
