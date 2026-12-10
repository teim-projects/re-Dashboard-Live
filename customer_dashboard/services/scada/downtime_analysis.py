"""Phase 4: SCADA-only candidate non-generation events (NOT confirmed downtime).

No contractual availability, fault classification or MTTR is calculated.
Thresholds are screening heuristics, not OEM specifications.
"""
from pathlib import Path
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

WIND_SCREEN_MS = 4.0  # heuristic; NOT confirmed cut-in speed
POWER_SCREEN_KW = 5.0  # heuristic; NOT confirmed idle threshold
MIN_EVENT_SAMPLES = 2
MAX_GAP_MULTIPLIER = 1.5


def _col(tags, canonical):
    return next((c for c, info in tags.items() if info[0] == canonical), None)


def _empty_sheet(name):
    if name == 'Operational_Summary':
        return pd.DataFrame(columns=['Metric', 'Value', 'Interpretation'])
    if name == 'Potential_Stoppages':
        return pd.DataFrame(columns=['Event_ID', 'Start', 'Last_Observed', 'Estimated_End', 'Observed_Samples', 'Estimated_Hours', 'Mean_Wind', 'Mean_Power', 'Evidence'])
    if name == 'Repeated_Events':
        return pd.DataFrame(columns=['Event_Type', 'Count', 'Candidate_Hours', 'Longest_Hours', 'Interpretation'])
    return pd.DataFrame(columns=['Item', 'Finding'])


def _analyse(times, power, wind, provider):
    summary = _empty_sheet('Operational_Summary')
    events = _empty_sheet('Potential_Stoppages')
    repeated = _empty_sheet('Repeated_Events')
    notes = pd.DataFrame([
        ('Classification', 'Potential non-generation under sufficient measured wind; not a confirmed fault, downtime, or curtailment'),
        ('Wind screen', f'>= {WIND_SCREEN_MS} m/s (illustrative threshold; confirm turbine cut-in and cut-out)'),
        ('Power screen', f'<= {POWER_SCREEN_KW} kW and >= 0 kW (illustrative threshold; confirm sign conventions)'),
        ('Event rule', f'>= {MIN_EVENT_SAMPLES} consecutive eligible samples; gaps split events'),
        ('Duration', 'Estimated from regular sampling cadence, capped at a single typical interval per observation; not exact state-transition duration'),
        ('Availability', 'Not calculated. Generating-sample percentage is not contractual or technical availability.'),
        ('Breakdowns', 'Repeated candidate events do not prove recurring breakdowns; alarm and maintenance logs are needed'),
        ('Timestamp and units', 'Source timestamps, power units and wind units require OEM/provider confirmation'),
        ('Provider', provider),
    ], columns=['Item', 'Finding'])
    if power is None or wind is None:
        notes.loc[len(notes)] = ['Data limitation', 'Both average active power and average wind speed are required; no events inferred']
        return {'Operational_Summary': summary, 'Potential_Stoppages': events, 'Repeated_Events': repeated, 'Operational_Notes': notes}, None

    d = pd.DataFrame({'Timestamp': pd.to_datetime(times, errors='coerce'),
                      'Power': pd.to_numeric(power, errors='coerce'),
                      'Wind': pd.to_numeric(wind, errors='coerce')}).dropna(subset=['Timestamp'])
    d = d.sort_values('Timestamp', kind='stable').reset_index(drop=True)
    if len(d) < 2:
        notes.loc[len(notes)] = ['Data limitation', 'At least two timestamped observations required']
        return {'Operational_Summary': summary, 'Potential_Stoppages': events, 'Repeated_Events': repeated, 'Operational_Notes': notes}, None

    dt = d.Timestamp.diff().dt.total_seconds()
    positive = dt[(dt > 0) & np.isfinite(dt)]
    if positive.empty:
        notes.loc[len(notes)] = ['Data limitation', 'No positive time differences; duration cannot be estimated']
        return {'Operational_Summary': summary, 'Potential_Stoppages': events, 'Repeated_Events': repeated, 'Operational_Notes': notes}, None
    cadence = float(positive.median())
    # Avoid spanning missing periods and duplicate timestamps.
    gap = dt.isna() | (dt <= 0) | (dt > cadence * MAX_GAP_MULTIPLIER)
    valid = d.Power.notna() & d.Wind.notna() & (d.Wind >= 0) & (d.Power >= 0)
    candidate = valid & (d.Wind >= WIND_SCREEN_MS) & (d.Power <= POWER_SCREEN_KW)
    generating = valid & (d.Power > POWER_SCREEN_KW)
    groups = (candidate.ne(candidate.shift(fill_value=False)) | gap).cumsum()
    records = []
    for _, block in d.loc[candidate].groupby(groups[candidate], sort=False):
        if len(block) < MIN_EVENT_SAMPLES:
            continue
        start, last = block.Timestamp.iloc[0], block.Timestamp.iloc[-1]
        estimated_end = last + pd.Timedelta(seconds=cadence)
        hours = len(block) * cadence / 3600
        records.append({'Event_ID': len(records)+1, 'Start': start, 'Last_Observed': last,
                        'Estimated_End': estimated_end, 'Observed_Samples': len(block),
                        'Estimated_Hours': round(hours, 3), 'Mean_Wind': round(block.Wind.mean(), 3),
                        'Mean_Power': round(block.Power.mean(), 3),
                        'Evidence': 'Low measured power with wind above screening threshold'})
    events = pd.DataFrame(records, columns=events.columns)
    candidate_hours = float(events.Estimated_Hours.sum()) if not events.empty else 0.0
    summary = pd.DataFrame([
        ('Total timestamped samples', len(d), 'Count; includes invalid and duplicate timestamps'),
        ('Samples with valid wind and power', int(valid.sum()), 'Power/wind nonnegative and nonmissing'),
        ('Typical observed interval (minutes)', round(cadence/60, 3), 'Median positive timestamp difference'),
        ('Generating samples', int(generating.sum()), f'Power > {POWER_SCREEN_KW} kW, screening heuristic'),
        ('Generating share of valid samples (%)', round(100*generating.sum()/valid.sum(), 2) if valid.sum() else np.nan, 'Not availability'),
        ('Potential non-generation samples', int(candidate.sum()), 'Wind and power screening only'),
        ('Candidate events (>=2 samples)', len(events), 'Not confirmed stoppages'),
        ('Estimated candidate event hours', round(candidate_hours, 3), 'Approximate, sampled durations'),
        ('Longest candidate event hours', round(float(events.Estimated_Hours.max()), 3) if len(events) else 0, 'Approximate'),
        ('Gaps / duplicate boundaries', int(gap.sum()-1), 'Break event continuity'),
    ], columns=summary.columns)
    if not events.empty:
        repeated = pd.DataFrame([('Low-power/high-wind candidate', len(events), round(candidate_hours,3),
                                  round(float(events.Estimated_Hours.max()),3),
                                  'Recurring candidates, not confirmed repeated breakdowns')], columns=repeated.columns)
    return {'Operational_Summary': summary, 'Potential_Stoppages': events,
            'Repeated_Events': repeated, 'Operational_Notes': notes}, d


def _append(xlsx, sheets, outdir, timeline):
    # Existing report sheets are preserved; replace only Phase 4 sheets on re-run.
    with pd.ExcelWriter(xlsx, engine='openpyxl', mode='a', if_sheet_exists='replace') as writer:
        for name, frame in sheets.items():
            frame.to_excel(writer, sheet_name=name, index=False)
    charts = []
    if timeline is not None and not timeline.empty:
        outdir = Path(outdir)
        step = max(1, len(timeline)//2500)
        sample = timeline.iloc[::step]
        fig, ax = plt.subplots(figsize=(12, 4))
        ax.plot(sample.Timestamp, sample.Power, lw=.8, label='Active power (source)')
        ax.set_ylabel('Power (verify kW)')
        ax2 = ax.twinx()
        ax2.plot(sample.Timestamp, sample.Wind, lw=.6, color='tab:orange', alpha=.6, label='Wind (source)')
        ax2.set_ylabel('Wind (verify m/s)')
        ax.set_title('Potential non-generation screening: source power and wind')
        fig.autofmt_xdate(); fig.tight_layout()
        path = outdir / 'chart_operational_screening.png'
        fig.savefig(path, dpi=110); plt.close(fig); charts.append(path)
    events = sheets['Potential_Stoppages']
    if len(events):
        top = events.nlargest(20, 'Estimated_Hours').sort_values('Estimated_Hours')
        fig, ax = plt.subplots(figsize=(9, max(3, len(top)*.35)))
        ax.barh(top.Event_ID.astype(str), top.Estimated_Hours)
        ax.set(xlabel='Estimated hours (not confirmed downtime)', ylabel='Candidate event ID', title='Longest potential non-generation events')
        fig.tight_layout()
        path = Path(outdir) / 'chart_candidate_event_durations.png'
        fig.savefig(path, dpi=110); plt.close(fig); charts.append(path)
    return charts


def append_rows_downtime(xlsx, outdir, provider, times, numeric, tags):
    power_name = _col(tags, 'active_power_avg')
    wind_name = _col(tags, 'wind_speed_avg')
    sheets, timeline = _analyse(times, numeric[power_name] if power_name else None,
                                numeric[wind_name] if wind_name else None, provider)
    return _append(xlsx, sheets, outdir, timeline)


def append_inox_downtime(src, xlsx, outdir, provider):
    from scada_analysis import load_wide, build_time_axis
    raw, names, sources, block, labels = load_wide(Path(src))
    _, ends, _ = build_time_axis(names, block, labels)
    mapping = {str(name): i for i, name in enumerate(names)}
    p = 'C11/.Glo.Gri.PowAct - AVE [kW]'
    w = 'Wind speed - AVE [m/s]'
    power = pd.to_numeric(block.iloc[mapping[p]], errors='coerce').reset_index(drop=True) if p in mapping else None
    wind = pd.to_numeric(block.iloc[mapping[w]], errors='coerce').reset_index(drop=True) if w in mapping else None
    sheets, timeline = _analyse(ends.reset_index(drop=True), power, wind, provider)
    return _append(xlsx, sheets, outdir, timeline)
