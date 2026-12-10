"""Phase 5: unsupervised SCADA anomaly screening, NOT failure prediction.

Uses Isolation Forest when scikit-learn is available. Scores and priorities
are relative to the uploaded dataset; no OEM limits or failure labels exist.
"""
from pathlib import Path
import re
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

MAX_FEATURES = 12
MIN_TRAIN_ROWS = 100
MAX_EXCEL_ANOMALIES = 10000
RANDOM_STATE = 42


def _sensor_name(name):
    s = str(name).lower()
    if any(x in s for x in ('counter', 'energy', 'kwh', 'kvarh', 'timestamp', 'log time', 'date', 'status', 'state', 'alarm', 'fault', 'error code', 'systemid', 'system_name')):
        return False
    return any(x in s for x in ('temp', 'vib', 'acceler', 'wind speed', 'power', 'rotor speed', 'generator speed', 'pressure', 'current', 'voltage', 'frequency', 'torque', 'pitch', 'oil'))


def _empty():
    return {
        'Predictive_Summary': pd.DataFrame(columns=['Metric', 'Value', 'Explanation']),
        'Anomaly_Detections': pd.DataFrame(columns=['Timestamp', 'Anomaly_Score', 'Priority', 'Most_Unusual_Parameter', 'Second_Unusual_Parameter', 'Explanation']),
        'Maintenance_Indicators': pd.DataFrame(columns=['Source_Tag', 'Valid_Rows', 'Median', 'Robust_Scale', 'Flagged_Rows_With_Tag_As_Top_Deviation', 'Interpretation']),
        'Predictive_Notes': pd.DataFrame(columns=['Topic', 'Explanation']),
    }


def build_predictive(times, numeric, provider):
    """Return report frames and chart-ready data; source columns are retained."""
    sheets = _empty()
    t = pd.to_datetime(pd.Series(times).reset_index(drop=True), errors='coerce')
    x = numeric.reset_index(drop=True).copy()
    if len(t) != len(x):
        raise ValueError('SCADA timestamps and sensor readings have different lengths')
    notes = [
        ('Purpose', 'Exploratory multivariate anomaly detection; NOT a forecast of turbine failure or remaining useful life.'),
        ('Method', 'Isolation Forest, fitted and evaluated on the same uploaded historical data. Scores are in-sample.'),
        ('Priority', 'High/Medium are relative anomaly-score bands, NOT validated maintenance urgency or OEM alarms.'),
        ('Explanation', 'Top parameters are largest robust deviations from each parameter median; NOT model SHAP contributions or causal diagnoses.'),
        ('Missing data', 'Median imputation after filtering; missingness can influence reliability. Rows with too many missing readings are excluded.'),
        ('Units', 'Source units and tag meanings require provider confirmation.'),
        ('Scope', 'No supervised fault prediction, probability of failure, lead time, or contractual availability is computed.'),
        ('Data handling', 'Only eligible continuous sensor-like parameters are used; counters, states, timestamps and metadata are excluded.'),
    ]
    chosen = []
    for c in x.columns:
        if not _sensor_name(c):
            continue
        v = pd.to_numeric(x[c], errors='coerce').replace([np.inf, -np.inf], np.nan)
        if v.notna().sum() < MIN_TRAIN_ROWS or v.nunique(dropna=True) < 8:
            continue
        if v.notna().mean() < .7:
            continue
        chosen.append((str(c), v, float(v.notna().mean())))
    chosen.sort(key=lambda a: (-a[2], a[0]))
    chosen = chosen[:MAX_FEATURES]
    names = [a[0] for a in chosen]
    summary = [('Provider', provider, 'Source provider'), ('Total source rows', len(t), 'Input timestamps'),
               ('Eligible features', len(names), ', '.join(names) if names else 'None')]
    chart = None
    if len(chosen) < 2:
        summary.append(('Analysis status', 'Skipped', 'Need at least 2 eligible varying continuous sensor tags, each with >=100 valid readings and >=70% coverage.'))
    else:
        data = pd.DataFrame({name: values for name, values, _ in chosen})
        valid_rows = t.notna() & data.notna().sum(axis=1).ge(max(2, int(np.ceil(.7 * len(names)))))
        work = data.loc[valid_rows].copy()
        work_t = t.loc[valid_rows].reset_index(drop=True)
        if len(work) < MIN_TRAIN_ROWS:
            summary.append(('Analysis status', 'Skipped', 'Insufficient complete-enough rows (minimum 100).'))
        else:
            med = work.median()
            filled = work.fillna(med)
            q1, q3 = filled.quantile(.25), filled.quantile(.75)
            scale = (q3-q1).replace(0, np.nan)
            # Robust scaling avoids comparing raw degrees C to power in kW.
            scaled = ((filled-med)/scale).replace([np.inf, -np.inf], np.nan).fillna(0).clip(-20,20)
            if (scaled.std() > 1e-8).sum() < 2:
                summary.append(('Analysis status', 'Skipped', 'Fewer than two informative features after robust scaling.'))
            else:
                try:
                    from sklearn.ensemble import IsolationForest
                except ImportError:
                    summary.append(('Analysis status', 'Skipped', 'scikit-learn missing: install with pip install scikit-learn'))
                else:
                    model = IsolationForest(n_estimators=100, contamination=.02, random_state=RANDOM_STATE, n_jobs=1)
                    model.fit(scaled)
                    prediction = model.predict(scaled) == -1
                    anomaly_score = -model.score_samples(scaled)  # larger = more unusual
                    anomaly_idx = np.flatnonzero(prediction)
                    flagged_scores = anomaly_score[anomaly_idx]
                    high_cut = float(np.quantile(flagged_scores, .75)) if len(flagged_scores) else np.inf
                    deviation = scaled.abs().to_numpy()
                    order = np.argsort(-deviation, axis=1)
                    events = []
                    top_counts = {name: 0 for name in names}
                    for idx in anomaly_idx:
                        top = names[int(order[idx,0])]
                        second = names[int(order[idx,1])]
                        top_counts[top] += 1
                        events.append({'Timestamp': work_t.iloc[idx], 'Anomaly_Score': float(anomaly_score[idx]),
                                       'Priority': 'High (relative)' if anomaly_score[idx] >= high_cut else 'Medium (relative)',
                                       'Most_Unusual_Parameter': top, 'Second_Unusual_Parameter': second,
                                       'Explanation': 'Relative multivariate outlier; investigate source readings, operating state and sensor quality.'})
                    events.sort(key=lambda row: row['Anomaly_Score'], reverse=True)
                    sheets['Anomaly_Detections'] = pd.DataFrame(events, columns=sheets['Anomaly_Detections'].columns).head(MAX_EXCEL_ANOMALIES)
                    sheets['Maintenance_Indicators'] = pd.DataFrame([
                        {'Source_Tag':name, 'Valid_Rows':int(work[name].notna().sum()),
                         'Median':float(med[name]), 'Robust_Scale':float(scale[name]) if pd.notna(scale[name]) else np.nan,
                         'Flagged_Rows_With_Tag_As_Top_Deviation':top_counts[name],
                         'Interpretation':'Deviation count, not causal attribution or equipment diagnosis'} for name in names
                    ])
                    summary.extend([
                        ('Analysis status', 'Completed', 'In-sample unsupervised historical screening'),
                        ('Rows screened', len(work), 'Rows with sufficient observed values'),
                        ('Rows excluded', len(t)-len(work), 'Missing timestamp or insufficient feature coverage'),
                        ('Anomalous rows', len(anomaly_idx), 'Isolation Forest contamination set to 2%; this is an assumption'),
                        ('Anomaly fraction (%)', round(100*len(anomaly_idx)/len(work),2), 'Not a probability of failure'),
                        ('Excel anomaly row limit', MAX_EXCEL_ANOMALIES, 'Highest-scoring events retained first'),
                    ])
                    chart = (work_t, anomaly_score, anomaly_idx, top_counts)
    sheets['Predictive_Summary'] = pd.DataFrame(summary, columns=['Metric','Value','Explanation'])
    sheets['Predictive_Notes'] = pd.DataFrame(notes, columns=['Topic','Explanation'])
    return sheets, chart


def _append(report_path, outdir, provider, times, numeric):
    sheets, chart = build_predictive(times, numeric, provider)
    with pd.ExcelWriter(report_path, engine='openpyxl', mode='a', if_sheet_exists='replace') as writer:
        for name, frame in sheets.items():
            frame.to_excel(writer, sheet_name=name, index=False)
    charts = []
    if chart is not None:
        t, scores, hits, counts = chart
        outdir = Path(outdir)
        step = max(1, len(t)//2500)
        fig, ax = plt.subplots(figsize=(11,4))
        ax.plot(t.iloc[::step], scores[::step], linewidth=.65, label='Relative anomaly score')
        if len(hits):
            show = hits[::max(1,len(hits)//500)]
            ax.scatter(t.iloc[show], scores[show], s=12, label='Flagged readings', zorder=3)
        ax.set(title='Exploratory SCADA anomaly timeline (not failure prediction)', xlabel='Source timestamp', ylabel='Relative anomaly score')
        ax.legend(); fig.autofmt_xdate(); fig.tight_layout()
        path=outdir/'chart_predictive_anomaly_timeline.png';fig.savefig(path,dpi=110);plt.close(fig);charts.append(path)
        ranked = sorted(counts.items(), key=lambda pair: pair[1], reverse=True)
        if ranked and sum(counts.values()):
            fig, ax=plt.subplots(figsize=(9,max(3,len(ranked)*.4)))
            ax.barh([x[0][:55] for x in ranked[::-1]], [x[1] for x in ranked[::-1]])
            ax.set(xlabel='Flagged rows where parameter has largest robust deviation', title='Unusual-parameter frequency (not model attribution)')
            fig.tight_layout();path=outdir/'chart_predictive_parameter_frequency.png';fig.savefig(path,dpi=110);plt.close(fig);charts.append(path)
    return charts


def append_rows_predictive(report_path, outdir, provider, times, numeric, tags):
    # Exclude cumulative counters and unverified production tags even if named as power.
    allowed = [c for c in numeric if tags.get(c, (None,''))[0] not in ('energy_counter','prod_unverified')]
    return _append(report_path, outdir, provider, times, numeric[allowed])


def append_inox_predictive(src, report_path, outdir, provider):
    from scada_analysis import load_wide, build_time_axis
    _, names, _, block, labels = load_wide(Path(src))
    _, ends, _ = build_time_axis(names, block, labels)
    # INOX stores parameters in rows and intervals in columns.
    selected = {}
    for i, name in enumerate(names):
        name = str(name)
        if _sensor_name(name) and name not in selected:
            selected[name] = pd.to_numeric(block.iloc[i], errors='coerce').reset_index(drop=True)
    numeric = pd.DataFrame(selected, index=range(len(ends)))
    return _append(report_path, outdir, provider, ends.reset_index(drop=True), numeric)
