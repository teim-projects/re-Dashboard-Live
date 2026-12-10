"""
SCADA wind-turbine data processor
=================================
Implements everything described in "SCADA_Data_Explanation_SDLT05.docx":

  1. Reads the wide SCADA workbook (row = variable, column = 10-min interval)
  2. Verifies structure (rows, intervals, interval length, date, time zone,
     interval-label vs. log-time relationship)
  3. Summarises the key energy and wind readings (section 3 of the document)
  4. Groups parameters, splits suffix / unit / source tag (sections 4, 5)
  5. Lists notable observations as "prompts for validation", not faults (section 6)
  6. Reports the PLC / state-field limitation (section 7)
  7. Runs the data-quality checklist and flags values (section 8)
  8. Converts the wide table to the recommended long-format fact table (section 9)
  9. Produces the "after validation" analyses that are possible from one day of
     data: generation/wind trend, thermal & vibration trend, power-curve scatter,
     optional OEM power curve and OEM threshold comparison (section 10)

The raw data is NEVER modified: all cleaning/flagging happens in separate
tables, and every rule applied is written to a Rule_Log sheet.

Usage
-----
    python scada_analysis.py SDLT05.xlsx
    python scada_analysis.py SDLT05.xlsx --out results --turbine-id SDLT05
    python scada_analysis.py SDLT05.xlsx --oem-curve oem_curve.csv --thresholds limits.csv

Optional inputs
    --oem-curve   CSV with columns: wind_speed, power_kw   (OEM power curve)
    --thresholds  CSV with columns: pattern, warn, trip    (pattern = regex on the
                  parameter name, compared with the MAX series of that parameter)

Requires: pandas, numpy, openpyxl, matplotlib
"""
import argparse
import re
import sys
import warnings
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

import threading
_MPL_LOCK = threading.Lock()
warnings.filterwarnings("ignore")

# ----------------------------------------------------------------------------
# Configuration
# ----------------------------------------------------------------------------
INTERVAL_RE = re.compile(r"^\s*(\d{1,2}:\d{2}:\d{2})\s*-\s*(\d{1,2}:\d{2}:\d{2})\s*$")
SOURCE_COL_NAME = "source name"

# Key energy and wind tags (document section 3)
KEY_TAGS = [
    "@Cnt10mProPow - SUM [kWh]",
    "@Cnt10mConPow - SUM [kWh]",
    "@Cnt10mProPowRct - SUM [kVArh]",
    "Wind speed - AVE [m/s]",
    "Wind speed - MAX [m/s]",
]

# Watch-list from document section 6: (variable, 'min'|'max', why it is a validation prompt)
WATCH_LIST = [
    ("Generator choke temp. - MAX [C]", "max", "Peak temperature - compare with the component OEM limit."),
    ("Line choke temp. - MAX [C]", "max", "Peak temperature - compare with the component OEM limit."),
    ("Oil inlet pressure - MIN [bar]", "min", "Verify sensor reference and expected range (negative would be suspect)."),
    ("Generator speed - MIN [rpm]", "min", "Verify whether reverse/negative speed is meaningful for this controller."),
    ("Nacelle pos. deviation - MAX [°]", "max", "Confirm tag definition and angle-wrapping convention."),
]

# Units for which a negative value deserves review (not automatic removal)
NEGATIVE_REVIEW_UNITS = {"bar", "rpm", "kWh", "kVArh", "m/s"}
# Hard physical plausibility limits per unit (value outside -> 'Suspect')
PHYSICAL_LIMITS = {"°C": (-60, 200), "Hz": (40, 70), "m/s": (0, 80)}
# Optional OEM thresholds can be given with --thresholds; none are assumed here.

CATEGORY_RULES = [  # evaluated in order; first match wins
    ("Battery and auxiliary systems", r"battery|power auxiliary"),
    ("PLC and controller states", r"plc|converter state|yaw state|state blade|validity|stadet|stall"),
    ("Energy and grid output", r"@cnt|gri\.|line frequency|voltage phase"),
    ("Converter and electrical controls", r"\bcon\.|dc-bus|gsc|lsc|igbt|yaw converter"),
    ("Blade pitch and hub", r"blade|pitch|bla\[|diavolrat"),
    ("Yaw and nacelle orientation", r"yaw|nacelle orientation|nacelle pos"),
    ("Wind measurement", r"wind|winspe|windir"),
    ("Temperature and cooling", r"__TEMP__"),  # handled by unit below
    ("Rotor, generator and drivetrain", r"acc\.|swinging|generator speed|rotor speed|tordem|torque|oil inlet pressure"),
]


# ----------------------------------------------------------------------------
# 1. Load + structure
# ----------------------------------------------------------------------------
def load_wide(path: Path):
    raw = pd.read_excel(path, header=None, sheet_name=0)
    header = raw.iloc[0].astype(str).str.strip()
    var_col = 0
    src_col = next((i for i, h in enumerate(header) if h.lower() == SOURCE_COL_NAME), None)
    int_cols = [i for i, h in enumerate(header) if INTERVAL_RE.match(h)]
    if not int_cols:
        raise ValueError("No interval columns like '00:00:00-00:10:00' were found in row 1 of the sheet.")

    names = raw.iloc[1:, var_col].astype(str).str.strip().reset_index(drop=True)
    sources = (raw.iloc[1:, src_col].astype(str).str.strip().reset_index(drop=True)
               if src_col is not None else pd.Series([""] * len(names)))
    block = raw.iloc[1:, int_cols].reset_index(drop=True)
    block.columns = [header[i] for i in int_cols]
    return raw, names, sources, block, [header[i] for i in int_cols]


def parse_labels(labels):
    """'00:10:00-00:20:00' -> (timedelta start, timedelta end)."""
    out = []
    for lab in labels:
        a, b = INTERVAL_RE.match(lab).groups()
        out.append((pd.to_timedelta(a if len(a.split(':')[0]) == 2 else "0" + a),
                    pd.to_timedelta(b if len(b.split(':')[0]) == 2 else "0" + b)))
        # note: '24:00:00' parses to 1 day, which is what we want
    return out


def build_time_axis(names, block, labels):
    """Derive interval start/end timestamps from the labels + the Log-time rows."""
    idx = {n: i for i, n in enumerate(names)}
    first = block.columns[0]
    log_local = pd.to_datetime(block.loc[idx["Log time (Local)"], first]) if "Log time (Local)" in idx else pd.NaT
    log_utc = pd.to_datetime(block.loc[idx["Log time (UTC)"], first]) if "Log time (UTC)" in idx else pd.NaT

    spans = parse_labels(labels)
    base_date = log_local.normalize() if pd.notna(log_local) else pd.NaT
    # if the first label starts at 00:00 and local log time is 00:10 on that date -> same day
    start = pd.Series([base_date + s for s, _ in spans])
    end = pd.Series([base_date + e for _, e in spans])
    info = {
        "log_local_first": log_local, "log_utc_first": log_utc,
        "utc_offset": (log_local - log_utc) if pd.notna(log_local) and pd.notna(log_utc) else pd.NaT,
        "interval_minutes": sorted({int((e - s).total_seconds() / 60) for s, e in spans}),
        "first_label": labels[0], "last_label": labels[-1],
    }
    # Document section 2 / 8: relationship between label and Log-time stamp
    if pd.notna(log_local):
        if log_local == end.iloc[0]:
            info["timestamp_meaning"] = ("Log time (Local) equals the END of the first interval label -> "
                                         "log time looks like an interval-END timestamp. Confirm with OEM.")
        elif log_local == start.iloc[0]:
            info["timestamp_meaning"] = "Log time (Local) equals the START of the first interval label."
        else:
            info["timestamp_meaning"] = "Log time (Local) matches neither start nor end of first label - REVIEW."
    else:
        info["timestamp_meaning"] = "No Log time (Local) found."
    return start, end, info


# ----------------------------------------------------------------------------
# 2. Parameter metadata (suffix, unit, category, source tag)
# ----------------------------------------------------------------------------
def split_name(name):
    m = re.match(r"^(.*?)\s+-\s+(AVE|MAX|MIN|SUM)(?:\s*\[(.*?)\])?\s*$", name)
    if m:
        base, agg, unit = m.groups()
    else:
        base, agg, unit = name, "", None
    if unit is None:  # unit may also follow the name without suffix
        m2 = re.search(r"\[(.*?)\]\s*$", name)
        unit = m2.group(1) if m2 else ""
    unit = {"C": "°C", "m/s2": "m/s²"}.get(unit, unit)
    return base.strip(), agg, unit


def categorise(name, unit):
    low = name.lower()
    for cat, pat in CATEGORY_RULES:
        if pat == "__TEMP__":
            if unit == "°C" or re.search(r"\btemp", low):
                return cat
            continue
        if re.search(pat, low):
            return cat
    return "Other / unclassified"


def build_param_table(names, sources, numeric):
    rows = []
    for i, (n, s) in enumerate(zip(names, sources)):
        base, agg, unit = split_name(n)
        rows.append(dict(Row_No=i, Variable=n, Source_Tag=s if s != "nan" else "",
                         Parameter_Base=base, Aggregation_Type=agg, Unit=unit,
                         Parameter_Category=categorise(n, unit)))
    p = pd.DataFrame(rows)
    # Document section 8: duplicate visible names must not be merged -> unique key
    dup = p.duplicated("Variable", keep=False)
    p["Duplicate_Name"] = dup
    p["Parameter_Key"] = np.where(dup, p["Variable"] + " | " + p["Source_Tag"], p["Variable"])
    stats = numeric.agg(["count", "min", "max", "mean"]).T
    stats.columns = ["N_Valid", "Min", "Max", "Mean"]
    p = pd.concat([p, stats.reset_index(drop=True)], axis=1)
    p["N_Missing"] = numeric.shape[1] - p["N_Valid"]
    return p


# ----------------------------------------------------------------------------
# 3. Key readings / observations
# ----------------------------------------------------------------------------
def key_readings(num_by_name, interval_hours=1 / 6):
    rows = []
    for tag in KEY_TAGS:
        if tag not in num_by_name.index:
            rows.append(dict(Variable=tag, Note="NOT FOUND in file"))
            continue
        s = num_by_name.loc[tag].astype(float)
        row = dict(Variable=tag, N_Intervals=int(s.count()), Sum_of_values=s.sum(),
                   Mean_of_values=s.mean(), Minimum=s.min(), Maximum=s.max())
        if "kWh" in tag or "kVArh" in tag:
            row.update(N_Positive=int((s > 0).sum()), N_Zero=int((s == 0).sum()),
                       N_Negative=int((s < 0).sum()),
                       Note="Raw tag sum, NOT a validated generation KPI. Do not net against consumed energy; "
                            "do not read kWh as kW.")
        elif "AVE" in tag:
            row["Note"] = "Average of interval averages (not time-weighted if intervals are missing)."
        else:
            row["Note"] = "Highest/average of interval maxima."
        rows.append(row)
    return pd.DataFrame(rows)


def observations(num_by_name, params):
    rows = []
    for tag, kind, why in WATCH_LIST:
        if tag in num_by_name.index:
            s = num_by_name.loc[tag].astype(float)
            val = s.min() if kind == "min" else s.max()
            at = s.idxmin() if kind == "min" else s.idxmax()
            rows.append(dict(Variable=tag, Statistic=f"series {kind}", Value=val, Interval=at,
                             Type="Validation prompt (not a confirmed fault)", Comment=why))
    # automatic scans
    for _, r in params.iterrows():
        if r["N_Valid"] == 0:
            continue
        if r["Unit"] in NEGATIVE_REVIEW_UNITS and r["Min"] < 0:
            rows.append(dict(Variable=r["Parameter_Key"], Statistic="series min", Value=r["Min"],
                             Interval=num_by_name.iloc[int(r["Row_No"])].astype(float).idxmin(),
                             Type="Negative value - review",
                             Comment="May be valid (direction/sign convention) or a sensor issue; confirm tag definition."))
    temps = params[(params["Unit"] == "°C") & (params["Aggregation_Type"] == "MAX") & (params["N_Valid"] > 0)]
    for _, r in temps.sort_values("Max", ascending=False).head(10).iterrows():
        rows.append(dict(Variable=r["Parameter_Key"], Statistic="series max", Value=r["Max"],
                         Interval=num_by_name.iloc[int(r["Row_No"])].astype(float).idxmax(),
                         Type="Top-10 peak temperature",
                         Comment="Cannot be called unsafe without the component-specific OEM threshold."))
    return pd.DataFrame(rows).drop_duplicates(subset=["Variable", "Statistic", "Type"])


# ----------------------------------------------------------------------------
# 4. Data-quality flags (separate table, raw data untouched)
# ----------------------------------------------------------------------------
def quality_flags(numeric, params, raw_block):
    """Return DataFrame of flags (same shape as numeric) + rule log."""
    flags = pd.DataFrame("Valid", index=numeric.index, columns=numeric.columns, dtype=object)
    reasons = {}
    log = []

    def apply(mask, flag, rule):
        rank = {"Valid": 0, "Requires review": 1, "Suspect": 2, "Missing": 3}
        cur = flags.map(rank.get)
        upd = mask & (cur < rank[flag])
        flags[upd] = flag
        log.append(dict(Rule=rule, Flag=flag, Values_Flagged=int(mask.values.sum()),
                        Parameters_Affected=int(mask.any(axis=1).sum())))

    # R1 missing values / non-numeric text
    nonnum = raw_block.notna() & numeric.isna()
    apply(numeric.isna(), "Missing", "R1 value is empty / non-numeric")
    log[-1]["Detail"] = f"{int(nonnum.sum().sum())} cells contained non-numeric text"

    # R2 physical limits
    for unit, (lo, hi) in PHYSICAL_LIMITS.items():
        m = pd.DataFrame(False, index=numeric.index, columns=numeric.columns)
        rows = params["Unit"] == unit
        m.loc[rows.values] = ((numeric.loc[rows.values] < lo) | (numeric.loc[rows.values] > hi)).values
        apply(m, "Suspect", f"R2 {unit} outside physical limits [{lo}, {hi}]")

    # R3 negative values where unusual (review, never deleted)
    m = pd.DataFrame(False, index=numeric.index, columns=numeric.columns)
    rows = params["Unit"].isin(NEGATIVE_REVIEW_UNITS)
    m.loc[rows.values] = (numeric.loc[rows.values] < 0).values
    apply(m, "Requires review", f"R3 negative value for unit in {sorted(NEGATIVE_REVIEW_UNITS)}")

    # R4 angle-wrap candidates (deviation near +-180)
    m = pd.DataFrame(False, index=numeric.index, columns=numeric.columns)
    rows = (params["Unit"] == "°") & params["Variable"].str.contains("deviation", case=False)
    m.loc[rows.values] = (numeric.loc[rows.values].abs() >= 170).values
    apply(m, "Requires review", "R4 angle deviation |value| >= 170 deg (wrap-around?)")

    # R5 constant / all-zero parameters = inactive, unconfigured or placeholder tag?
    nunique = numeric.nunique(axis=1)
    const = (nunique == 1) & numeric.notna().any(axis=1)
    m = pd.DataFrame(False, index=numeric.index, columns=numeric.columns)
    m.loc[const.values] = numeric.loc[const.values].notna().values
    apply(m, "Requires review", "R5 parameter is constant over the whole file (all-zero / inactive / placeholder?)")

    # R6 whole parameter empty
    empty = numeric.isna().all(axis=1)
    log.append(dict(Rule="R6 parameter completely empty", Flag="Missing",
                    Values_Flagged=int(numeric.loc[empty].size), Parameters_Affected=int(empty.sum()),
                    Detail=", ".join(params.loc[empty.values, "Parameter_Key"])))
    return flags, pd.DataFrame(log)


# ----------------------------------------------------------------------------
# 5. Long-format fact table (document section 9)
# ----------------------------------------------------------------------------
def to_long(numeric, flags, params, start, end, turbine_id):
    n_int = numeric.shape[1]
    long = pd.DataFrame({
        "Turbine_ID": turbine_id,
        "Interval_Start": np.tile(start.values, len(params)),
        "Interval_End": np.tile(end.values, len(params)),
        "Parameter_Name": np.repeat(params["Parameter_Key"].values, n_int),
        "Parameter_Value": numeric.values.ravel(),
        "Unit": np.repeat(params["Unit"].values, n_int),
        "Aggregation_Type": np.repeat(params["Aggregation_Type"].values, n_int),
        "Parameter_Category": np.repeat(params["Parameter_Category"].values, n_int),
        "Data_Quality_Flag": flags.values.ravel(),
        "Source_Tag": np.repeat(params["Source_Tag"].values, n_int),
    })
    return long


# ----------------------------------------------------------------------------
# 6. Analyses + charts (document section 10)
# ----------------------------------------------------------------------------
def energy_power_check(num_by_name, interval_minutes):
    """kWh per interval -> average kW (=kWh * 60/interval_min) vs. reported active power."""
    f = 60.0 / interval_minutes
    pw = "C11/.Glo.Gri.PowAct - AVE [kW]"
    if "@Cnt10mProPow - SUM [kWh]" not in num_by_name.index or pw not in num_by_name.index:
        return None
    e = num_by_name.loc["@Cnt10mProPow - SUM [kWh]"].astype(float) * f
    p = num_by_name.loc[pw].astype(float)
    df = pd.DataFrame({"Energy_kWh_converted_to_avg_kW": e, "Reported_Active_Power_AVE_kW": p})
    df["Difference_kW"] = df.iloc[:, 0] - df.iloc[:, 1]
    df["Ratio"] = df.iloc[:, 0] / df.iloc[:, 1].replace(0, np.nan)
    return df


def make_charts(outdir, num_by_name, end, params, oem_curve=None, turbine="Turbine"):
    _MPL_LOCK.acquire()
    try:
        return _make_charts(outdir, num_by_name, end, params, oem_curve, turbine)
    finally:
        _MPL_LOCK.release()


def _make_charts(outdir, num_by_name, end, params, oem_curve=None, turbine="Turbine"):
    t = pd.Series(end.values, index=num_by_name.columns)
    files = []

    def get(tag):
        return num_by_name.loc[tag].astype(float) if tag in num_by_name.index else None

    # (a) generation & wind trend
    e, w = get("@Cnt10mProPow - SUM [kWh]"), get("Wind speed - AVE [m/s]")
    if e is not None and w is not None:
        fig, ax = plt.subplots(figsize=(12, 4.5))
        ax.bar(t.values, e.values, width=0.006, color="#1f77b4", label="Produced energy per interval [kWh]")
        ax.set_ylabel("kWh / 10 min"); ax.set_xlabel("Interval end (local)")
        ax2 = ax.twinx(); ax2.plot(t.values, w.values, color="#d62728", lw=1.5, label="Wind speed AVE [m/s]")
        ax2.set_ylabel("m/s")
        h1, l1 = ax.get_legend_handles_labels(); h2, l2 = ax2.get_legend_handles_labels()
        ax.legend(h1 + h2, l1 + l2, loc="upper left"); ax.set_title(f"{turbine}: generation and wind trend")
        fig.autofmt_xdate(); fig.tight_layout()
        f = outdir / "chart_generation_wind_trend.png"; fig.savefig(f, dpi=130); plt.close(fig); files.append(f)

    # (b) wind vs power (exploratory power curve)
    p = get("C11/.Glo.Gri.PowAct - AVE [kW]")
    if p is not None and w is not None:
        fig, ax = plt.subplots(figsize=(7, 5))
        ax.scatter(w, p, s=14, alpha=.6, label="10-min points")
        valid = pd.DataFrame({"w": w, "p": p}).dropna()
        bins = np.arange(np.floor(valid.w.min()), valid.w.max() + 0.5, 0.5)
        valid["bin"] = pd.cut(valid.w, bins)
        b = valid.groupby("bin", observed=True).agg(w=("w", "mean"), p=("p", "mean"))
        ax.plot(b.w, b.p, "k-o", ms=4, label="0.5 m/s bin average")
        if oem_curve is not None:
            ax.plot(oem_curve["wind_speed"], oem_curve["power_kw"], "r--", label="OEM curve")
        ax.set_xlabel("Wind speed AVE [m/s]"); ax.set_ylabel("Active power AVE [kW]")
        ax.set_title("Wind speed vs active power (exploratory - needs OEM curve & state filter)")
        ax.legend(); fig.tight_layout()
        f = outdir / "chart_power_curve.png"; fig.savefig(f, dpi=130); plt.close(fig); files.append(f)

    # (c) thermal trend: top-6 hottest AVE temperature series
    temps = params[(params["Unit"] == "°C") & (params["Aggregation_Type"] == "AVE") & (params["N_Valid"] > 0)]
    top = temps.sort_values("Max", ascending=False).head(6)
    if len(top):
        fig, ax = plt.subplots(figsize=(12, 4.5))
        for _, r in top.iterrows():
            ax.plot(t.values, num_by_name.iloc[int(r["Row_No"])].astype(float).values, label=r["Variable"][:42])
        ax.set_ylabel("°C"); ax.set_title("Thermal monitoring - six hottest temperature (AVE) series")
        ax.legend(fontsize=7, ncol=2); fig.autofmt_xdate(); fig.tight_layout()
        f = outdir / "chart_thermal_trend.png"; fig.savefig(f, dpi=130); plt.close(fig); files.append(f)

    # (d) vibration trend
    vib = [n for n in num_by_name.index if n.startswith("Acc.") and "MAX" in n]
    if vib:
        fig, ax = plt.subplots(figsize=(12, 4))
        for n in vib:
            ax.plot(t.values, num_by_name.loc[n].astype(float).values, label=n)
        ax.set_ylabel("m/s²"); ax.set_title("Vibration monitoring - peak acceleration (MAX)")
        ax.legend(fontsize=8); fig.autofmt_xdate(); fig.tight_layout()
        f = outdir / "chart_vibration_trend.png"; fig.savefig(f, dpi=130); plt.close(fig); files.append(f)
    return files


def oem_comparison(num_by_name, oem_curve):
    w = num_by_name.loc["Wind speed - AVE [m/s]"].astype(float)
    p = num_by_name.loc["C11/.Glo.Gri.PowAct - AVE [kW]"].astype(float)
    exp = np.interp(w, oem_curve["wind_speed"], oem_curve["power_kw"])
    df = pd.DataFrame({"Wind_AVE_m/s": w, "Actual_kW": p, "OEM_Expected_kW": exp})
    df["Difference_kW"] = df["Actual_kW"] - df["OEM_Expected_kW"]
    df["Actual_vs_Expected_%"] = 100 * df["Actual_kW"] / df["OEM_Expected_kW"].replace(0, np.nan)
    return df


def threshold_alerts(num_by_name, thr):
    rows = []
    for _, t in thr.iterrows():
        for name in num_by_name.index:
            if re.search(str(t["pattern"]), name) and "MAX" in name:
                s = num_by_name.loc[name].astype(float)
                rows.append(dict(Variable=name, Warn=t["warn"], Trip=t["trip"], Series_Max=s.max(),
                                 Intervals_Over_Warn=int((s >= t["warn"]).sum()),
                                 Intervals_Over_Trip=int((s >= t["trip"]).sum()),
                                 Status=("RED" if s.max() >= t["trip"] else "AMBER" if s.max() >= t["warn"] else "GREEN")))
    return pd.DataFrame(rows)


# ----------------------------------------------------------------------------
# 7. Excel writer
# ----------------------------------------------------------------------------
def write_excel(path, sheets):
    with pd.ExcelWriter(path, engine="openpyxl") as xw:
        for name, df in sheets.items():
            df.to_excel(xw, sheet_name=name[:31], index=False)
            ws = xw.sheets[name[:31]]
            ws.freeze_panes = "A2"
            for i, col in enumerate(df.columns, 1):
                sample = df[col].astype(str).head(200)
                width = min(max(len(str(col)), sample.str.len().max() if len(sample) else 0) + 2, 60)
                ws.column_dimensions[ws.cell(1, i).column_letter].width = width
            for c in ws[1]:
                c.font = c.font.copy(bold=True)


# ----------------------------------------------------------------------------
# main
# ----------------------------------------------------------------------------
def run_analysis(src, outdir, turbine_id=None, oem_curve_path=None, thresholds_path=None):
    """Run the whole SCADA analysis. Returns a dict with DataFrames, file paths and chart paths."""
    src, outdir = Path(src), Path(outdir)
    turbine = turbine_id or src.stem
    outdir.mkdir(parents=True, exist_ok=True)

    raw, names, sources, block, labels = load_wide(src)
    start, end, tinfo = build_time_axis(names, block, labels)

    # split timestamp rows from measured rows (document: 2 timestamp rows + N tags)
    is_ts = names.str.startswith("Log time")
    meas_idx = names.index[~is_ts]
    names_m, src_m = names[meas_idx].reset_index(drop=True), sources[meas_idx].reset_index(drop=True)
    raw_block = block.loc[meas_idx].reset_index(drop=True)
    numeric = raw_block.apply(pd.to_numeric, errors="coerce")

    params = build_param_table(names_m, src_m, numeric)
    # number-by-name lookup (first occurrence wins for duplicates; use Parameter_Key for those)
    num_by_name = numeric.copy()
    num_by_name.index = params["Parameter_Key"].values
    num_by_name = num_by_name[~num_by_name.index.duplicated()]
    num_by_name_end = num_by_name.copy()
    num_by_name_end.columns = pd.Index(end.dt.strftime("%Y-%m-%d %H:%M"))  # label by interval end for observations
    # keep original column labels for observation text
    num_for_obs = num_by_name.copy()
    num_for_obs.columns = labels

    flags, qlog = quality_flags(numeric, params, raw_block)
    params["Flag_Valid"] = (flags == "Valid").sum(axis=1).values
    params["Flag_Requires_review"] = (flags == "Requires review").sum(axis=1).values
    params["Flag_Suspect"] = (flags == "Suspect").sum(axis=1).values
    params["Flag_Missing"] = (flags == "Missing").sum(axis=1).values

    # ---------- summary of file structure ----------
    n_state_rows = int(params["Parameter_Category"].eq("PLC and controller states").sum())
    summary = pd.DataFrame([
        ("Turbine ID (from file name - confirm)", turbine),
        ("Worksheet", "Sheet1 (first sheet)"),
        ("Parameter rows (incl. timestamp rows)", len(names)),
        ("  timestamp rows", int(is_ts.sum())),
        ("  measured / status variables", len(params)),
        ("Interval columns", len(labels)),
        ("Interval length (minutes)", ", ".join(map(str, tinfo["interval_minutes"]))),
        ("First / last interval label", f'{tinfo["first_label"]}  /  {tinfo["last_label"]}'),
        ("First Log time (Local)", tinfo["log_local_first"]),
        ("First Log time (UTC)", tinfo["log_utc_first"]),
        ("UTC offset implied", tinfo["utc_offset"]),
        ("Recorded date (local)", start.iloc[0].date()),
        ("Label vs log-time relationship", tinfo["timestamp_meaning"]),
        ("Source-tag column present", "Yes" if (sources != "nan").any() else "No"),
        ("Variables with duplicated visible name", int(params["Duplicate_Name"].sum())),
        ("Variables completely empty", int(numeric.isna().all(axis=1).sum())),
        ("State/validity variables", n_state_rows),
        ("Intervals per day expected (144)", "OK" if len(labels) == 144 else f"CHECK: {len(labels)}"),
    ], columns=["Item", "Value"]).astype(str)

    key = key_readings(num_for_obs, tinfo["interval_minutes"][0] / 60)
    obs = observations(num_for_obs, params)
    groups = (params.groupby("Parameter_Category")
              .agg(N_Parameters=("Variable", "count"),
                   Example_Parameters=("Variable", lambda s: "; ".join(s.head(4))))
              .reset_index().sort_values("N_Parameters", ascending=False))

    # ---------- PLC / state limitation (section 7) ----------
    state_rows = params[params["Parameter_Category"] == "PLC and controller states"]
    plc = state_rows[["Variable", "Source_Tag", "N_Valid", "N_Missing", "Min", "Max"]].copy()
    plc["Note"] = ("MIN/MAX state codes per interval only - no sequence/duration. Downtime, availability, MTTR "
                   "need timestamped state transitions, alarm logs and the OEM state-code dictionary.")
    plc.loc[plc["N_Valid"] == 0, "Note"] = "EMPTY in this file. " + plc["Note"]

    ep = energy_power_check(num_for_obs, tinfo["interval_minutes"][0])

    # ---------- checklist (section 8) ----------
    checklist = pd.DataFrame([
        ("Turbine identity / OEM / model / rated power / date / time zone",
         f"Turbine ID taken from file name = '{turbine}'. Date {start.iloc[0].date()}, UTC offset {tinfo['utc_offset']}.",
         "MANUAL - confirm OEM, model and rated power"),
        ("Interval labels vs Log time (Local)/(UTC)", tinfo["timestamp_meaning"], "CHECK - confirm with OEM"),
        ("Definition / sign convention of produced, consumed, reactive energy",
         "Negative produced-energy intervals: %d, consumed: %d" % (
             int((num_for_obs.loc["@Cnt10mProPow - SUM [kWh]"] < 0).sum()) if "@Cnt10mProPow - SUM [kWh]" in num_for_obs.index else -1,
             int((num_for_obs.loc["@Cnt10mConPow - SUM [kWh]"] < 0).sum()) if "@Cnt10mConPow - SUM [kWh]" in num_for_obs.index else -1),
         "MANUAL - confirm tag definition; do not net produced - consumed"),
        ("Duplicate variable names (e.g. Pitch torque RMS blade 1/2/3)",
         "; ".join(params.loc[params["Duplicate_Name"], "Parameter_Key"]) or "none",
         "AUTO - kept separate via Source_Tag in Parameter_Key"),
        ("PLC / sub-state / converter / yaw / blade state & validity definitions",
         f"{n_state_rows} state/validity rows; {int((state_rows['N_Valid']==0).sum())} are completely empty",
         "MANUAL - need OEM dictionary"),
        ("Zero / constant / empty parameters",
         f"{int(((numeric.nunique(axis=1)==1)).sum())} constant, {int(numeric.isna().all(axis=1).sum())} empty",
         "AUTO flagged (rule R5/R6) - confirm if inactive sensors"),
        ("Physical range: negative pressure, negative speed, very high temp, large energy",
         f"Rules R2/R3 flagged {int(qlog.loc[qlog.Rule.str.startswith(('R2','R3')),'Values_Flagged'].sum())} values",
         "AUTO flagged - validate vs sensor spec"),
        ("OEM alarm / trip thresholds documented",
         "provided via --thresholds" if thresholds_path else "not provided",
         "MANUAL - no RAG status assigned without them"),
        ("Raw data kept unchanged", "Raw workbook is read-only in this script; flags live in a separate table",
         "AUTO - see Rule_Log"),
    ], columns=["Checklist item (document section 8)", "Finding", "Status / action"])

    # ---------- long fact table ----------
    long = to_long(numeric, flags, params, start, end, turbine)
    long.to_csv(outdir / f"{turbine}_long_format.csv", index=False)

    tag_map = params[["Parameter_Key", "Variable", "Source_Tag", "Parameter_Base", "Unit", "Aggregation_Type",
                      "Parameter_Category", "Duplicate_Name", "N_Valid", "N_Missing", "Min", "Max", "Mean",
                      "Flag_Valid", "Flag_Requires_review", "Flag_Suspect", "Flag_Missing"]]

    # ---------- optional inputs ----------
    sheets = {
        "Summary": summary, "Key_Readings": key, "Observations": obs, "Parameter_Groups": groups,
        "PLC_State_Fields": plc, "Data_Quality_Checklist": checklist, "Rule_Log": qlog,
        "Tag_Mapping": tag_map,
    }
    if ep is not None:
        ep2 = ep.copy(); ep2.insert(0, "Interval", ep2.index)
        sheets["Energy_vs_Power_Check"] = ep2
    oem = None
    if oem_curve_path:
        oem = pd.read_csv(oem_curve_path).sort_values("wind_speed")
        sheets["OEM_Power_Curve_Check"] = oem_comparison(num_for_obs, oem).reset_index().rename(columns={"index": "Interval"})
    if thresholds_path:
        sheets["Threshold_Alerts"] = threshold_alerts(num_for_obs, pd.read_csv(thresholds_path))
    sheets["Long_Data"] = long

    xlsx = outdir / f"{turbine}_analysis.xlsx"
    write_excel(xlsx, sheets)
    charts = make_charts(outdir, num_for_obs, end, params, oem, turbine)


    return dict(turbine=turbine, summary=summary, key=key, obs=obs, groups=groups, plc=plc,
                checklist=checklist, qlog=qlog, tag_map=tag_map, energy_power=ep, long=long,
                xlsx=xlsx, csv=outdir / f"{turbine}_long_format.csv", charts=charts,
                oem_check=sheets.get("OEM_Power_Curve_Check"), thr=sheets.get("Threshold_Alerts"))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("excel", help="SCADA workbook (.xlsx), e.g. SDLT05.xlsx")
    ap.add_argument("--out", default=None, help="output folder (default: <file>_output)")
    ap.add_argument("--turbine-id", default=None, help="Turbine ID (default: file name)")
    ap.add_argument("--oem-curve", default=None, help="CSV: wind_speed,power_kw")
    ap.add_argument("--thresholds", default=None, help="CSV: pattern,warn,trip")
    a = ap.parse_args()
    src = Path(a.excel)
    outdir = Path(a.out) if a.out else src.with_name(src.stem + "_output")
    r = run_analysis(src, outdir, a.turbine_id, a.oem_curve, a.thresholds)
    pd.set_option("display.width", 200, "display.max_columns", 30, "display.max_colwidth", 60)
    print(r["summary"].to_string(index=False)); print(r["key"].round(3).to_string(index=False))
    print(r["qlog"][["Rule", "Flag", "Values_Flagged", "Parameters_Affected"]].to_string(index=False))
    print("Excel:", r["xlsx"]); print("CSV  :", r["csv"])
    for c in r["charts"]:
        print("Chart:", c)


if __name__ == "__main__":
    main()