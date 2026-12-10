"""Provider-aware SCADA runner. Preserves the original INOX analysis unchanged.

Usage: python multi_provider_scada.py input.xlsx --provider suzlon --out results --turbine-id C15
       python multi_provider_scada.py input.xlsx --provider senvion --out results --turbine-id AM-02
       python multi_provider_scada.py input.xlsx --provider inox_sadla --out results
"""
import argparse
import json
import re
from pathlib import Path
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from scada_analysis import run_analysis as run_legacy_inox
from scada_validator import create_validation_report
from performance_analysis import append_inox_performance, append_rows_performance
from condition_monitor import append_inox_condition, append_rows_condition
from downtime_analysis import append_inox_downtime, append_rows_downtime
from predictive_monitor import append_inox_predictive, append_rows_predictive

PROVIDERS = {
    'inox_sadla': 'inox_wide', 'inox_savarkundla': 'inox_wide',
    'inox_bhendewadi': 'inox_pending', 'inox_vaspeth': 'inox_pending',
    'suzlon': 'suzlon_rows', 'senvion': 'senvion_rows',
}


GENERIC_TIME_COLS = {
    'timestamp', 'timestampvalue', 'local time', 'datetime', 'date time',
    'date_time', 'date', 'time', 'log time', 'interval_start', 'interval_end',
}
METADATA_COLS = {
    'systemid', 'system_name', 'turbine', 'turbine_id', 'wtg', 'wtg_id', 'site', 'site_name',
}


def _find_time_column(columns):
    normalized = {c: str(c).strip().lower().replace('\n', ' ') for c in columns}
    for col, low in normalized.items():
        if low in GENERIC_TIME_COLS:
            return col
    for col, low in normalized.items():
        if any(tok in low for tok in ('timestamp', 'date_time', 'datetime', 'local time')):
            return col
    return None


def inspect_format(path):
    """Inspect a small sample without loading large files into memory."""
    sample = pd.read_excel(path, sheet_name=0, nrows=5, header=None)
    first = [str(x).strip().lower().replace('\n', ' ') for x in sample.iloc[0]]
    if len(first) == 1 and first[0] == 'variable':
        return 'empty_variable_only'
    if any('timestampvalue' == x for x in first):
        return 'senvion_rows'
    if any('local time' == x for x in first):
        return 'suzlon_rows'
    if any(re.fullmatch(r'\d{1,2}:\d{2}:\d{2}\s*-\s*\d{1,2}:\d{2}:\d{2}', x) for x in first):
        return 'inox_wide'
    if _find_time_column(first) is not None:
        return 'generic_rows'
    if len(sample) > 1:
        col0 = pd.to_datetime(sample.iloc[1:, 0], errors='coerce')
        if col0.notna().mean() >= 0.7:
            return 'generic_rows'
    return 'unknown'


def field_map(provider, columns, fmt=None):
    """Canonical parameters; retain every other original tag in the long CSV."""
    result = {}
    for c in columns:
        s = str(c).lower().replace('\n', ' ').strip()
        canonical = None
        unit = ''
        if provider == 'suzlon' or fmt == 'suzlon_rows':
            if 'wind speed average' in s: canonical, unit = 'wind_speed_avg', 'm/s'
            elif 'wind speed maximum' in s: canonical, unit = 'wind_speed_max', 'm/s'
            elif 'active power average' in s: canonical, unit = 'active_power_avg', 'kW'
            elif 'active power maximum' in s: canonical, unit = 'active_power_max', 'kW'
            elif 'active power out absolute' in s: canonical, unit = 'energy_counter', 'kWh'
            elif s == 'prod': canonical = 'prod_unverified'
        elif provider == 'senvion' or fmt == 'senvion_rows':
            # Only map unambiguous fields; OEM-specific units must be confirmed.
            if 'wind speed' in s and s.endswith('_avg'): canonical = 'wind_speed_avg'
            elif 'wind speed' in s and s.endswith('_max'): canonical = 'wind_speed_max'
            elif ('active power' in s or 'power output' in s) and s.endswith('_avg'): canonical = 'active_power_avg'
            elif 'rotor speed' in s and s.endswith('_avg'): canonical = 'rotor_speed_avg'
            elif 'generator speed' in s and s.endswith('_avg'): canonical = 'generator_speed_avg'

        if canonical is None:
            if 'wind' in s and 'speed' in s:
                canonical, unit = ('wind_speed_max', 'm/s') if 'max' in s else ('wind_speed_avg', 'm/s')
            elif ('active power' in s or 'power output' in s or 'powact' in s) and 'reactive' not in s:
                if 'absolute' in s or 'energy' in s or 'kwh' in s:
                    canonical, unit = 'energy_counter', 'kWh'
                else:
                    canonical, unit = ('active_power_max', 'kW') if 'max' in s else ('active_power_avg', 'kW')
            elif 'energy' in s or 'kwh' in s:
                canonical, unit = 'energy_counter', 'kWh'
            elif 'rotor' in s and 'speed' in s:
                canonical, unit = 'rotor_speed_avg', 'rpm'
            elif 'generator' in s and 'speed' in s:
                canonical, unit = 'generator_speed_avg', 'rpm'
        result[c] = (canonical, unit)
    return result


def load_rows(path, provider, fmt=None):
    df = pd.read_excel(path, sheet_name=0)
    df.columns = [str(c).strip() for c in df.columns]
    if fmt == 'senvion_rows' or (fmt is None and provider == 'senvion'):
        timecol = next((c for c in df if c.lower().replace('\n', ' ').strip() == 'timestampvalue'), None)
    elif fmt == 'suzlon_rows' or (fmt is None and provider == 'suzlon'):
        timecol = next((c for c in df if c.lower().replace('\n', ' ').strip() == 'local time'), None)
    else:
        timecol = _find_time_column(df.columns)
        if timecol is None and len(df.columns) > 1:
            parsed = pd.to_datetime(df.iloc[:, 0], errors='coerce')
            if parsed.notna().mean() >= 0.7:
                timecol = df.columns[0]
    if timecol is None or timecol not in df:
        raise ValueError('Timestamp column not found for selected provider.')
    df[timecol] = pd.to_datetime(df[timecol], errors='coerce')
    if df[timecol].notna().sum() == 0:
        raise ValueError('No valid timestamps were found.')
    df = df.loc[df[timecol].notna()].copy().sort_values(timecol, kind='stable').reset_index(drop=True)
    metadata = {c for c in df.columns if c == timecol or c.lower() in METADATA_COLS}
    cols = [c for c in df if c not in metadata]
    if not cols: raise ValueError('No SCADA parameter columns found.')
    numeric = df[cols].apply(pd.to_numeric, errors='coerce')
    return df, timecol, numeric


def run_rows(src, outdir, provider, turbine_id, fmt='generic_rows'):
    df, timecol, numeric = load_rows(src, provider, fmt=fmt)
    times = df[timecol]
    tags = field_map(provider, numeric.columns, fmt=fmt)
    if not turbine_id:
        for tcol in ('system_name', 'turbine_id', 'turbine', 'wtg'):
            match = next((c for c in df.columns if c.lower() == tcol), None)
            if match and df[match].notna().any():
                turbine_id = str(df[match].dropna().iloc[0])
                break
    turbine_id = turbine_id or src.stem
    # Original columns remain available, including unmapped tags.
    stats = pd.DataFrame({
        'Source_Tag': numeric.columns,
        'Canonical_Tag': [tags[c][0] or '' for c in numeric.columns],
        'Unit': [tags[c][1] for c in numeric.columns],
        'N_Valid': numeric.count().values,
        'N_Missing': numeric.isna().sum().values,
        'Minimum': numeric.min().values,
        'Maximum': numeric.max().values,
        'Mean': numeric.mean().values,
    })
    duplicate_timestamps = int(times.duplicated().sum())
    deltas = times.diff().dt.total_seconds().div(60)
    positive_deltas = deltas[deltas > 0]
    interval = float(positive_deltas.mode().iloc[0]) if not positive_deltas.empty else np.nan
    summary_rows = [
        ('Provider', provider), ('Turbine ID', turbine_id), ('Input format', fmt),
        ('Rows', len(df)), ('Parameter columns', len(numeric.columns)),
        ('First timestamp', str(times.min())), ('Last timestamp', str(times.max())),
        ('Typical interval minutes (observed)', interval), ('Duplicate timestamps', duplicate_timestamps),
        ('Non-positive time gaps', int((deltas <= 0).sum())),
        ('Missing numeric cells', int(numeric.isna().sum().sum())),
        ('Unmapped parameter columns', int((stats['Canonical_Tag'] == '').sum())),
        ('Timestamp convention', 'Not confirmed; source timestamp preserved'),
    ]
    summary = pd.DataFrame(summary_rows, columns=['Item','Value'])
    checks = [
        ('Timestamp convention / timezone', 'Not verified', 'Confirm with provider'),
        ('OEM units for unlabelled parameters', 'Not verified', 'Obtain OEM tag dictionary'),
        ('Power and energy sign conventions', 'Not verified', 'Confirm with provider'),
        ('OEM fault thresholds', 'Not supplied', 'No confirmed faults or trip status assigned'),
        ('Missing numeric readings', str(int(numeric.isna().sum().sum())), 'Review source'),
        ('Duplicate timestamps', str(duplicate_timestamps), 'Review source'),
    ]
    energy_check = None
    if provider == 'suzlon' or any(v[0] == 'energy_counter' for v in tags.values()):
        counter_cols = [c for c in numeric if tags[c][0] == 'energy_counter']
        if counter_cols:
            counter = numeric[counter_cols[0]]
            diff = counter.diff()
            # Negative jumps may be meter resets; not valid production.
            valid = diff.where((diff >= 0) & (deltas > 0))
            energy_check = pd.DataFrame({'Timestamp': times, 'Counter_kWh': counter,
                                         'Counter_Delta_kWh': diff,
                                         'Candidate_Interval_Energy_kWh': valid,
                                         'Needs_Review': diff.lt(0) | deltas.le(0)})
            checks.append(('Energy counter', 'Cumulative; never sum raw counter', 'Delta is provisional; confirm counter semantics and resets'))
    # Write full long-format CSV in manageable chunks, avoiding huge in-memory melt.
    longpath = outdir / f'{turbine_id}_long_format.csv'
    first_write = True
    chunk_size = 1000
    for lo in range(0, len(df), chunk_size):
        hi = min(lo + chunk_size, len(df))
        part = numeric.iloc[lo:hi].copy()
        part.insert(0, 'Timestamp', times.iloc[lo:hi].to_numpy())
        long = part.melt(id_vars='Timestamp', var_name='Source_Tag', value_name='Parameter_Value')
        long.insert(0, 'Turbine_ID', turbine_id)
        long.insert(1, 'Provider', provider)
        long['Canonical_Tag'] = long['Source_Tag'].map(lambda x: tags[x][0] or '')
        long['Unit'] = long['Source_Tag'].map(lambda x: tags[x][1])
        long['Data_Quality_Flag'] = np.where(long['Parameter_Value'].isna(), 'Missing', 'Unvalidated')
        long.to_csv(longpath, index=False, mode='w' if first_write else 'a', header=first_write)
        first_write = False
    key_rows = []
    for col in numeric:
        canonical, unit = tags[col]
        if canonical:
            key_rows.append({'Parameter': canonical, 'Source_Tag': col, 'Unit': unit,
                             'Count': int(numeric[col].count()), 'Mean': numeric[col].mean(),
                             'Minimum': numeric[col].min(), 'Maximum': numeric[col].max()})
    key = pd.DataFrame(key_rows, columns=['Parameter','Source_Tag','Unit','Count','Mean','Minimum','Maximum'])
    chart_paths = []
    def first_col(tag):
        return next((c for c in numeric if tags[c][0] == tag), None)
    wind, power = first_col('wind_speed_avg'), first_col('active_power_avg')
    # Downsample time series for chart rendering, never the raw CSV.
    step = max(1, len(df)//2500)
    if wind or power:
        fig, ax = plt.subplots(figsize=(12, 4))
        if power: ax.plot(times.iloc[::step], numeric[power].iloc[::step], label='Active power (source)', linewidth=0.8)
        if wind:
            ax2 = ax.twinx() if power else ax
            ax2.plot(times.iloc[::step], numeric[wind].iloc[::step], label='Wind speed (source)', color='tab:orange', linewidth=0.8)
            if power: ax2.set_ylabel('Wind speed (m/s if confirmed)')
        ax.set_title(f'{turbine_id}: SCADA time trend'); ax.set_xlabel('Source timestamp')
        ax.legend(loc='upper left') if power else None
        fig.autofmt_xdate(); fig.tight_layout()
        chart = outdir / 'chart_scada_trend.png'; fig.savefig(chart, dpi=110); plt.close(fig); chart_paths.append(chart)
    if wind and power:
        fig, ax = plt.subplots(figsize=(6,5))
        ax.scatter(numeric[wind].iloc[::step], numeric[power].iloc[::step], s=3, alpha=0.3)
        ax.set(xlabel='Wind speed (verify units)', ylabel='Active power (verify units)', title='Exploratory power curve (unfiltered)')
        fig.tight_layout(); chart = outdir / 'chart_power_curve.png'; fig.savefig(chart, dpi=110); plt.close(fig); chart_paths.append(chart)
    checks = pd.DataFrame(checks, columns=['Check','Finding','Action'])
    report = outdir / f'{turbine_id}_analysis.xlsx'
    with pd.ExcelWriter(report, engine='openpyxl') as writer:
        for name, frame in [('Summary',summary),('Key_Readings',key),('Parameter_Mapping',stats),('Data_Quality_Checklist',checks)]:
            frame.to_excel(writer, sheet_name=name, index=False)
        if energy_check is not None:
            # 175k rows fits a worksheet; retain the full candidate delta series.
            energy_check.to_excel(writer, sheet_name='Energy_Counter_Check', index=False)
    return {'xlsx': report, 'csv': longpath, 'charts': chart_paths, 'summary': summary, 'key': key}



def run_provider_analysis(src, outdir, provider, turbine_id=None, workbook_format='auto'):
    src, outdir = Path(src), Path(outdir)
    provider = provider.strip().lower()
    if not re.fullmatch(r'[a-z0-9_-]+', provider):
        raise ValueError(f"Invalid provider identifier {provider!r}.")

    if not src.is_file():
        raise FileNotFoundError(src)

    actual = inspect_format(src)
    if actual == "empty_variable_only":
        raise ValueError(
            "The workbook contains only a Variable header "
            "and no usable SCADA data."
        )

    fmt = (workbook_format or 'auto').strip().lower()
    if fmt == 'auto':
        expected = PROVIDERS.get(provider, actual)
    else:
        expected = fmt

    # INOX Bhendewadi and Vaspeth require populated samples unless overridden.
    if expected == "inox_pending":
        raise ValueError(
            "This INOX site format is not configured yet. "
            "A populated sample workbook is required."
        )

    if expected == "unknown":
        raise ValueError(
            f"Could not detect a supported SCADA workbook format for {provider}."
        )

    outdir.mkdir(parents=True, exist_ok=True)

    # Existing INOX Sadla / Savarkundla processor.
    # Let the original reader validate the workbook.
    if expected == "inox_wide":
        result = run_legacy_inox(src, outdir, turbine_id=turbine_id)
        result['validation'] = create_validation_report(result['xlsx'], provider, outdir)
        result['charts'].extend(append_inox_performance(src, result['xlsx'], outdir, provider))
        result['charts'].extend(append_inox_condition(src, result['xlsx'], outdir, provider))
        result['charts'].extend(append_inox_downtime(src, result['xlsx'], outdir, provider))
        result['charts'].extend(append_inox_predictive(src, result['xlsx'], outdir, provider))
        return result

    if expected in ("suzlon_rows", "senvion_rows") and actual != expected:
        raise ValueError(
            f"Wrong workbook structure for {provider}: "
            f"expected {expected}, detected {actual}."
        )

    if expected == "generic_rows" and actual not in ("generic_rows", "suzlon_rows", "senvion_rows"):
        raise ValueError(
            f"Wrong workbook structure for {provider}: "
            f"expected row-wise timestamped SCADA sheet, detected {actual}."
        )

    result = run_rows(src, outdir, provider, turbine_id, fmt=expected)
    result['validation'] = create_validation_report(result['xlsx'], provider, outdir)
    # Reuse the row loader for Phase 2; original processing remains unchanged.
    df, timecol, numeric = load_rows(src, provider, fmt=expected)
    tags = field_map(provider, numeric.columns, fmt=expected)
    result['charts'].extend(append_rows_performance(
        result['xlsx'], outdir, provider, df[timecol], numeric, tags))
    result['charts'].extend(append_rows_condition(
        result['xlsx'], outdir, provider, df[timecol], numeric, tags))
    result['charts'].extend(append_rows_downtime(
        result['xlsx'], outdir, provider, df[timecol], numeric, tags))
    result['charts'].extend(append_rows_predictive(
        result['xlsx'], outdir, provider, df[timecol], numeric, tags))
    return result



def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('excel')
    p.add_argument('--provider', required=True)
    p.add_argument('--format', default='auto', choices=['auto', 'inox_wide', 'suzlon_rows', 'senvion_rows', 'generic_rows'])
    p.add_argument('--out')
    p.add_argument('--turbine-id')
    a = p.parse_args()
    out = Path(a.out) if a.out else Path(a.excel).with_name(Path(a.excel).stem+'_output')
    r = run_provider_analysis(a.excel, out, a.provider, a.turbine_id, workbook_format=a.format)
    # Read only recorded timestamps, not forecast timestamps.
    header = pd.read_csv(r['csv'], nrows=0).columns
    column = 'Interval_Start' if 'Interval_Start' in header else 'Timestamp'
    lo = hi = None
    for chunk in pd.read_csv(r['csv'], usecols=[column], chunksize=100000):
        dates = pd.to_datetime(chunk[column], errors='coerce', format='mixed').dropna()
        if not dates.empty:
            a_date, b_date = dates.min().date(), dates.max().date()
            lo = a_date if lo is None else min(lo, a_date)
            hi = b_date if hi is None else max(hi, b_date)
    (out/'history_metadata.json').write_text(json.dumps({'data_start':lo.isoformat() if lo else None,'data_end':hi.isoformat() if hi else None}), encoding='utf-8')
    print('Excel:',r['xlsx']); print('CSV:',r['csv'])
    for chart in r['charts']: print('Chart:',chart)

if __name__ == '__main__': main()
