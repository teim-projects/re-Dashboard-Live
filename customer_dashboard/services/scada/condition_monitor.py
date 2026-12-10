"""Phase 3: exploratory thermal/vibration condition monitoring from SCADA alone.

Statistical outliers are inspection prompts, NOT OEM warnings, trips, or fault diagnoses.
"""
from pathlib import Path
import re
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt


def _classify(name, unit=''):
    s = str(name).lower()
    u = str(unit).lower()
    if 'temp' in s or 'temperature' in s or u in ('°c', 'c', 'degc'):
        return 'Thermal'
    if any(x in s for x in ('vibration', 'acceleration', 'accelerometer')) or re.search(r'(^|[. /_-])acc[. /_-]', s) or u in ('m/s²', 'm/s2', 'mm/s'):
        return 'Vibration'
    return None


def build_condition(times, measurements, min_baseline=30):
    """measurements: list of (source tag, kind, unit, numeric series).

    Compare each sensor to its own distribution; no cross-sensor thresholds.
    """
    t = pd.to_datetime(pd.Series(times).reset_index(drop=True), errors='coerce')
    n = len(t)
    overview=[]; flagged=[]; plots=[]
    for tag, kind, unit, values in measurements:
        x = pd.to_numeric(pd.Series(values).reset_index(drop=True), errors='coerce')
        if len(x) != n:
            continue
        good = x.replace([np.inf,-np.inf],np.nan).dropna()
        status = 'Insufficient data'
        count=0; persistent=0; median=np.nan; threshold=np.nan
        if len(good) >= min_baseline and good.nunique() >= 5:
            median = float(good.median())
            mad = float((good-median).abs().median())
            # Robust high-tail outlier rule. If MAD is zero, fall back to IQR.
            if mad > 0:
                threshold = median + 4 * 1.4826 * mad
            else:
                q1,q3=good.quantile([.25,.75]); iqr=float(q3-q1)
                if iqr > 0: threshold=float(q3+3*iqr)
            if np.isfinite(threshold):
                # Conservative high-tail-only; negative values are not discarded.
                is_high = x.gt(threshold) & x.notna()
                count=int(is_high.sum())
                run=(is_high != is_high.shift(fill_value=False)).cumsum()
                sizes=is_high.groupby(run).transform('sum')
                persistent=int((is_high & sizes.ge(3)).sum())
                status='Statistical outliers detected' if count else 'No high-tail outliers detected'
                hits=np.flatnonzero(is_high.to_numpy())
                for i in hits[:300]:
                    flagged.append({'Timestamp':t.iloc[i], 'Source_Tag':tag,'Category':kind,
                                    'Value':float(x.iloc[i]),'Statistical_Threshold':threshold,
                                    'Persistent_3_Consecutive_Samples':bool(sizes.iloc[i]>=3),
                                    'Interpretation':'Review only; NOT an OEM fault or safety threshold'})
            else: status='No robust baseline (low variability)'
        overview.append({'Source_Tag':tag,'Category':kind,'Unit':unit,'N_Valid':len(good),
                         'N_Missing':int(x.isna().sum()),'Median':median,
                         'Minimum':good.min() if len(good) else np.nan,
                         'Maximum':good.max() if len(good) else np.nan,
                         'Statistical_High_Threshold':threshold,'Outlier_Samples':count,
                         'Samples_in_Runs_of_3_or_More':persistent,'Status':status})
        if len(good): plots.append((tag,kind,x))
    summary=pd.DataFrame(overview,columns=['Source_Tag','Category','Unit','N_Valid','N_Missing','Median','Minimum','Maximum','Statistical_High_Threshold','Outlier_Samples','Samples_in_Runs_of_3_or_More','Status'])
    events=pd.DataFrame(flagged,columns=['Timestamp','Source_Tag','Category','Value','Statistical_Threshold','Persistent_3_Consecutive_Samples','Interpretation'])
    notes=pd.DataFrame([
        ('Meaning','Statistical high-tail anomalies are inspection prompts, not confirmed faults'),
        ('Threshold method','Median + 4 * 1.4826 * MAD; fallback Q3 + 3*IQR'),
        ('Baseline','Within-file distribution; at least 30 numeric readings and 5 unique values'),
        ('Persistence','3 consecutive sampled readings, NOT verified continuous time duration'),
        ('Operating conditions','Not matched by load/wind/ambient temperature; interpret cautiously'),
        ('Units','Source units unconfirmed unless explicitly supplied in tag'),
        ('OEM warning/trip limits','Not supplied; no OEM safety alarms assigned'),
        ('Data scope','A short or atypical file may produce misleading baselines'),
        ('Vibration availability','No vibration analysis when no vibration tags are present'),
    ],columns=['Check','Interpretation'])
    return summary,events,notes,plots,t


def append_condition_report(report_path,outdir,provider,times,measurements):
    summary,events,notes,plots,t=build_condition(times,measurements)
    with pd.ExcelWriter(report_path,engine='openpyxl',mode='a',if_sheet_exists='replace') as writer:
        summary.to_excel(writer,sheet_name='Condition_Summary',index=False)
        events.to_excel(writer,sheet_name='Condition_Anomalies',index=False)
        notes.to_excel(writer,sheet_name='Condition_Notes',index=False)
    paths=[]
    for kind in ('Thermal','Vibration'):
        candidates=[(tag,x) for tag,k,x in plots if k==kind][:6]
        if not candidates: continue
        fig,ax=plt.subplots(figsize=(11,4))
        step=max(1,len(t)//2500)
        for tag,x in candidates:
            ax.plot(t.iloc[::step],x.iloc[::step],lw=.8,label=str(tag)[:55])
        ax.set_title(f'{provider}: {kind.lower()} readings (exploratory)')
        ax.set_xlabel('Source timestamp');ax.set_ylabel('Source units (verify)')
        ax.legend(fontsize=7);fig.autofmt_xdate();fig.tight_layout()
        p=Path(outdir)/('chart_condition_thermal.png' if kind=='Thermal' else 'chart_condition_vibration.png')
        fig.savefig(p,dpi=110);plt.close(fig);paths.append(p)
    return paths


def append_inox_condition(src,report_path,outdir,provider):
    from scada_analysis import load_wide,build_time_axis,split_name
    _,names,_,block,labels=load_wide(Path(src))
    _,ends,_=build_time_axis(names,block,labels)
    measurements=[]
    for i,name in enumerate(names):
        _,_,unit=split_name(name)
        kind=_classify(name,unit)
        if kind: measurements.append((name,kind,unit,pd.to_numeric(block.iloc[i],errors='coerce')))
    return append_condition_report(report_path,outdir,provider,ends,measurements)


def append_rows_condition(report_path,outdir,provider,times,numeric,tags):
    measurements=[]
    for col in numeric:
        unit=tags[col][1] if col in tags else ''
        kind=_classify(col,unit)
        if kind: measurements.append((col,kind,unit,numeric[col]))
    return append_condition_report(report_path,outdir,provider,times,measurements)
