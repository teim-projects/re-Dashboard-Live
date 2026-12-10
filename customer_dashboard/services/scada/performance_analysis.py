"""Phase 2: exploratory SCADA-only performance analytics.

No OEM curve, confirmed rated power, operating-state classification, or verified
energy-counter semantics are assumed. Reported comparisons are exploratory.
"""
from pathlib import Path
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt


def _series(x, length):
    if x is None:
        return pd.Series(np.nan, index=range(length), dtype=float)
    return pd.to_numeric(pd.Series(x).reset_index(drop=True), errors='coerce')


def build_performance(times, wind=None, power=None, energy=None, energy_note='', provider=''):
    t = pd.to_datetime(pd.Series(times).reset_index(drop=True), errors='coerce')
    n = len(t)
    w, p, e = (_series(v, n) for v in (wind, power, energy))
    data = pd.DataFrame({'Timestamp': t, 'Wind_m_s': w, 'Power_kW': p,
                         'Candidate_Interval_Energy_kWh': e})
    data = data.loc[data.Timestamp.notna()].sort_values('Timestamp').reset_index(drop=True)
    data['Date'] = data.Timestamp.dt.date.astype(str)
    data['Reference_Power_kW'] = np.nan
    data['Reference_Gap_kW'] = np.nan
    data['Below_Reference_20pct'] = False
    notes = [
        ('Power curve type', 'SCADA-derived empirical reference, NOT OEM-certified'),
        ('Operating-state filtering', 'Unavailable; only basic numeric filters applied'),
        ('Energy interpretation', energy_note or 'No validated interval energy available'),
        ('Underperformance', 'Exploratory deviation; NOT confirmed loss or fault'),
        ('Reference construction', '80th percentile positive power within 0.5 m/s wind bins; minimum 12 readings/bin'),
    ]
    curve = pd.DataFrame(columns=['Wind_Bin_m_s', 'Reference_Power_kW', 'N_Reference_Points'])
    valid = data.Wind_m_s.between(3, 30) & data.Power_kW.gt(0) & np.isfinite(data.Power_kW)
    if valid.sum() >= 100:
        subset = data.loc[valid, ['Wind_m_s', 'Power_kW']].copy()
        subset['Wind_Bin_m_s'] = (subset.Wind_m_s / 0.5).round() * 0.5
        grp = subset.groupby('Wind_Bin_m_s').Power_kW
        curve = pd.DataFrame({'Reference_Power_kW': grp.quantile(.8),
                              'N_Reference_Points': grp.count()}).reset_index()
        curve = curve.loc[curve.N_Reference_Points >= 12].sort_values('Wind_Bin_m_s').reset_index(drop=True)
        if len(curve) >= 4:
            bins = (data.Wind_m_s / .5).round() * .5
            lookup = curve.set_index('Wind_Bin_m_s').Reference_Power_kW
            data['Reference_Power_kW'] = bins.map(lookup)
            data['Reference_Gap_kW'] = data.Power_kW - data.Reference_Power_kW
            high = curve.Reference_Power_kW.max() * .2
            data['Below_Reference_20pct'] = (data.Power_kW.ge(0) &
                data.Reference_Power_kW.gt(high) &
                data.Power_kW.lt(data.Reference_Power_kW * .8)).fillna(False)
        else:
            notes.append(('Reference status', 'Insufficient populated wind bins for comparison'))
    else:
        notes.append(('Reference status', 'Fewer than 100 usable wind/power readings'))
    daily = data.groupby('Date', as_index=False).agg(
        N_Records=('Timestamp', 'size'),
        Mean_Wind_m_s=('Wind_m_s', 'mean'),
        Max_Wind_m_s=('Wind_m_s', 'max'),
        Mean_Power_kW=('Power_kW', 'mean'),
        Candidate_Energy_kWh=('Candidate_Interval_Energy_kWh', lambda s: s.sum(min_count=1)),
        Below_Reference_Intervals=('Below_Reference_20pct', 'sum'))
    metrics = pd.DataFrame([
        ('Provider', provider), ('Records', len(data)),
        ('Records with wind and power', int(data[['Wind_m_s', 'Power_kW']].notna().all(axis=1).sum())),
        ('Mean wind speed (m/s)', data.Wind_m_s.mean()),
        ('Max wind speed (m/s)', data.Wind_m_s.max()),
        ('Mean active power (kW)', data.Power_kW.mean()),
        ('Candidate energy sum (kWh)', data.Candidate_Interval_Energy_kWh.sum(min_count=1)),
        ('Reference wind bins', len(curve)),
        ('Intervals below empirical reference by >20%', int(data.Below_Reference_20pct.sum())),
        ('Intervals with reference available', int(data.Reference_Power_kW.notna().sum())),
    ], columns=['Metric', 'Value'])
    return metrics, daily, curve, data, pd.DataFrame(notes, columns=['Check', 'Interpretation'])


def _write_charts(outdir, data, curve):
    outdir = Path(outdir)
    paths = []
    if data.Wind_m_s.notna().any() or data.Power_kW.notna().any():
        step = max(1, len(data) // 3000)
        sample = data.iloc[::step]
        fig, ax = plt.subplots(figsize=(11, 4))
        if sample.Power_kW.notna().any():
            ax.plot(sample.Timestamp, sample.Power_kW, lw=.8, label='Power (kW)')
        if sample.Wind_m_s.notna().any():
            ax2 = ax.twinx()
            ax2.plot(sample.Timestamp, sample.Wind_m_s, lw=.8, color='tab:orange', label='Wind (m/s)')
            ax2.set_ylabel('Wind speed (m/s)')
        ax.set_title('Phase 2: wind and power trend (units require confirmation)')
        ax.set_ylabel('Active power (kW)')
        fig.autofmt_xdate(); fig.tight_layout()
        path = outdir / 'chart_performance_trend.png'
        fig.savefig(path, dpi=110); plt.close(fig); paths.append(path)
    if not curve.empty and data.Wind_m_s.notna().any() and data.Power_kW.notna().any():
        step = max(1, len(data) // 4000)
        sample = data.iloc[::step]
        fig, ax = plt.subplots(figsize=(7, 5))
        ax.scatter(sample.Wind_m_s, sample.Power_kW, s=3, alpha=.25, label='SCADA readings')
        ax.plot(curve.Wind_Bin_m_s, curve.Reference_Power_kW, color='tab:red', lw=2,
                label='Empirical 80th-percentile reference')
        ax.set(xlabel='Wind speed (m/s)', ylabel='Power (kW)',
               title='Historical reference (NOT an OEM power curve)')
        ax.legend(); fig.tight_layout()
        path = outdir / 'chart_empirical_power_curve.png'
        fig.savefig(path, dpi=110); plt.close(fig); paths.append(path)
    return paths


def append_performance_report(report_path, outdir, provider, times, wind=None, power=None,
                              energy=None, energy_note=''):
    """Append sheets to existing Phase 1 workbook; returns newly created chart paths."""
    metrics, daily, curve, intervals, notes = build_performance(
        times, wind, power, energy, energy_note, provider)
    with pd.ExcelWriter(report_path, engine='openpyxl', mode='a', if_sheet_exists='replace') as writer:
        for name, frame in [
            ('Performance_Summary', metrics), ('Daily_Performance', daily),
            ('Empirical_Power_Curve', curve), ('Performance_Notes', notes),
            ('Performance_Intervals', intervals.head(10000)),
        ]:
            frame.to_excel(writer, sheet_name=name, index=False)
    return _write_charts(outdir, intervals, curve)


def append_inox_performance(src, report_path, outdir, provider):
    """Read INOX wide file using the original validated structural parser."""
    from scada_analysis import load_wide, build_time_axis
    _, names, _, block, labels = load_wide(Path(src))
    _, ends, _ = build_time_axis(names, block, labels)
    def get(tag):
        matches = names.index[names == tag]
        if len(matches) == 0:
            return None
        return pd.to_numeric(block.iloc[int(matches[0])], errors='coerce').reset_index(drop=True)
    return append_performance_report(
        report_path, outdir, provider, ends,
        wind=get('Wind speed - AVE [m/s]'),
        power=get('C11/.Glo.Gri.PowAct - AVE [kW]'),
        energy=get('@Cnt10mProPow - SUM [kWh]'),
        energy_note='Sum of INOX interval produced-energy tag; provisional until tag semantics validated')


def append_rows_performance(report_path, outdir, provider, times, numeric, tags):
    def get(tag):
        col = next((c for c in numeric if tags[c][0] == tag), None)
        return numeric[col] if col is not None else None
    energy = None
    note = 'No confirmed interval energy tag'
    if provider == 'suzlon' or any(v[0] == 'energy_counter' for v in tags.values()):
        counter = get('energy_counter')
        if counter is not None:
            t = pd.to_datetime(pd.Series(times).reset_index(drop=True), errors='coerce')
            delta = pd.to_numeric(counter, errors='coerce').reset_index(drop=True).diff()
            dt = t.diff().dt.total_seconds().div(60)
            energy = delta.where((delta >= 0) & dt.gt(0))
            note = 'Candidate cumulative-counter deltas; meter resets and units require confirmation'
    return append_performance_report(report_path, outdir, provider, times,
        wind=get('wind_speed_avg'), power=get('active_power_avg'), energy=energy,
        energy_note=note)
