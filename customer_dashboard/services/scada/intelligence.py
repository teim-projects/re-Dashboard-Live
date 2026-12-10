"""Standalone intelligence layer for existing SCADA long-format CSV exports."""
import argparse, json, re
from pathlib import Path
import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import make_pipeline
from sklearn.ensemble import RandomForestRegressor, IsolationForest

SHEETS = {
    'inox_sadla': 'inox sadla',
    'inox_savarkundla': 'inox bhendewadi and savarkundla',
    'inox_bhendewadi': 'inox bhendewadi and savarkundla',
    'inox_vaspeth': 'inox vaspeth',
    'senvion': 'senvion',
    'suzlon': 'suzlon',
}
def norm(s): return ' '.join(str(s).replace('\\','').lower().split())
def registry(path, provider):
    if provider not in SHEETS:
        return {}
    d=pd.read_excel(path,sheet_name=SHEETS[provider],header=None)
    out={}
    if provider=='suzlon':
        for x in d.iloc[2:,0].dropna(): out[norm(x)]=('non_physical',str(x),'')
    else:
        for i,cat in [(0,'physical'),(5,'non_physical')]:
            for _,r in d.iloc[3:].iterrows():
                if pd.isna(r.iloc[i]): continue
                for a in str(r.iloc[i+1]).split(','):
                    a=a.strip().lower(); a='avg' if a=='ave' else a
                    out[(norm(r.iloc[i]),a)]=(cat,str(r.iloc[i]),str(r.iloc[i+2]))
    return out

def _classify_generic(tag):
    s = norm(str(tag).split(' | ')[0])
    m = re.search(r'(?:\s*-\s*|_)(ave|avg|max|min|sum)(?:\s*\[.*\])?$', s)
    if m:
        agg = 'avg' if m[1] == 'ave' else m[1]
        base = s[:m.start()].strip()
    elif 'maximum' in s or 'max' in s.split():
        agg = 'max'
        base = re.sub(r'\s*\[.*\]$', '', s).strip()
    elif 'minimum' in s or 'min' in s.split():
        agg = 'min'
        base = re.sub(r'\s*\[.*\]$', '', s).strip()
    elif 'absolute' in s or 'energy' in s or 'kwh' in s:
        agg = 'counter'
        base = re.sub(r'\s*\[.*\]$', '', s).strip()
    else:
        agg = 'avg'
        base = re.sub(r'\s*\[.*\]$', '', s).strip()

    if 'wind' in base and 'speed' in base:
        return ('non_physical', 'wind speed', 'Wind speed measurement', agg)
    if ('active power' in base or 'power output' in base or 'powact' in base) and 'reactive' not in base:
        return ('non_physical', 'active power', 'Active electrical power output', agg)
    if re.search(r'energy|kwh|kvarh|reactive|power factor|frequency|grid|voltage|current|prod', base):
        return ('non_physical', base, str(tag), agg)
    if re.search(r'temp|thermal|vibrat|accel|bearing|gearbox|generator|rotor|blade|pitch|yaw|nacelle|oil|hydraulic|converter|igbt|cooling|choke|brake|hub|shaft|tower', base):
        return ('physical', base, str(tag), agg)
    return ('non_physical', base, str(tag), agg)

def classify(tag,provider,reg):
    if provider=='suzlon':
        for k,v in reg.items():
            if k in norm(tag): return (*v,'avg' if 'average' in k else 'max' if 'maximum' in k else 'counter')
    elif provider in SHEETS:
        s=norm(str(tag).split(' | ')[0]); m=re.search(r'(?:\s*-\s*|_)(ave|avg|max|min|sum)(?:\s*\[.*\])?$',s)
        if m:
            a='avg' if m[1]=='ave' else m[1]; v=reg.get((s[:m.start()].strip(),a))
            if v: return (*v,a)
    else:
        return _classify_generic(tag)
    return ('unmapped',str(tag),'','')

def forecast(s):
    # Preserve the existing eligibility rules and lag features.
    x=pd.DataFrame({'y':s})
    for i in range(1,4): x[f'lag{i}']=s.shift(i)
    x['mean6']=s.shift(1).rolling(6).mean()
    x=x.dropna(); n=len(x)
    if n<30 or s.iloc[-6:].isna().any():
        return {'status':'insufficient contiguous data','examples':n}
    step=s.index[1]-s.index[0]
    horizon=int(pd.Timedelta(hours=24)//step)
    if horizon<1:
        return {'status':'interval exceeds forecast horizon','examples':n}
    features=['lag1','lag2','lag3','mean6']
    split=int(n*.6); end=int(n*.8)
    def fit(frame):
        return make_pipeline(StandardScaler(),Ridge(alpha=1)).fit(frame[features],frame.y)
    def paths(history, model):
        last=float(history.iloc[-1])
        smooth=float(history.ewm(alpha=.4,adjust=False).mean().iloc[-1])
        lag=list(history.iloc[-6:].astype(float))
        ridge=[]
        # Convert the fitted standardized linear model to raw coefficients.
        scaler, estimator=model.steps[0][1],model.steps[1][1]
        weights=estimator.coef_/scaler.scale_
        intercept=float(estimator.intercept_-np.dot(weights,scaler.mean_))
        for _ in range(horizon):
            v=float(intercept+np.dot(weights,[lag[-1],lag[-2],lag[-3],np.mean(lag)]))
            if not np.isfinite(v):
                ridge=None; break
            ridge.append(v); lag=lag[1:]+[v]
        return {'Persistence':[last]*horizon,'Exponential smoothing':[smooth]*horizon,'Ridge regression':ridge}
    def evaluate(start, stop, model):
        # Non-overlapping full-horizon windows; no future observations in inputs.
        errors={k:[] for k in ('Persistence','Exponential smoothing','Ridge regression')}
        for pos in range(start,stop-horizon+1,horizon):
            if pos<6: continue
            history=s.iloc[:pos]; actual=s.iloc[pos:pos+horizon]
            if history.iloc[-6:].isna().any() or actual.isna().any(): continue
            for k,v in paths(history,model).items():
                errors[k].append(float(np.mean(np.abs(actual.to_numpy()-v))) if v is not None else float('inf'))
        return {k:float(np.mean(v)) for k,v in errors.items() if v},len(errors['Persistence'])
    val_start=s.index.get_loc(x.index[split])
    test_start=s.index.get_loc(x.index[end])
    val,vc=evaluate(val_start,test_start,fit(x.iloc[:split]))
    test,tc=evaluate(test_start,len(s),fit(x.iloc[:end]))
    # Ridge is the requested forecast; persistence is evaluation only.
    best='Ridge regression'
    baseline=test.get('Persistence')
    mae=test.get(best)
    if mae is not None and not np.isfinite(mae): mae=None
    if baseline is not None and not np.isfinite(baseline): baseline=None
    final=paths(s,fit(x))
    values=final[best]
    if values is None:
        return {'status':'nonfinite recursive forecast','examples':n}
    times=pd.date_range(s.index[-1]+step,periods=horizon,freq=step)
    return {'status':'preliminary','model':best,'prediction':values[0],
            'latest':float(s.iloc[-1]),'test_mae':mae,'persistence_test_mae':baseline,
            'test_count':tc,'examples':n,'forecast_time':str(times[0]),
            'forecast_origin':str(s.index[-1]),'forecast_hours':24,
            'forecast_series':[[str(t),v] for t,v in zip(times,values)],
            'validation_windows':vc,'horizon_validated':bool(vc and tc)}

def analyze(csv, provider, mapping, output, mapping_profile='auto'):
    profile = mapping_profile if mapping_profile and mapping_profile != 'auto' else (provider if provider in SHEETS else 'generic')
    reg=registry(mapping,profile); d=pd.read_csv(csv,low_memory=False)
    t='Timestamp' if 'Timestamp' in d else 'Interval_End'; tag='Parameter_Name' if 'Parameter_Name' in d else 'Source_Tag'
    d[t]=pd.to_datetime(d[t],errors='coerce'); d['Parameter_Value']=pd.to_numeric(d.Parameter_Value,errors='coerce').replace([np.inf,-np.inf],np.nan)
    if 'Data_Quality_Flag' in d: d.loc[~d.Data_Quality_Flag.astype(str).str.lower().isin(['valid','unvalidated']),'Parameter_Value']=np.nan
    results=[]; events=[]; pairs={}; unmapped=[]
    for (tid,name),g in d.groupby(['Turbine_ID',tag],sort=False):
        cat,base,meaning,agg=classify(name,profile,reg)
        if cat=='unmapped': unmapped.append(str(name)); continue
        if agg!='avg' or re.search(r'\b(state|status|validity|stall|error signal)\b',base+' '+meaning,re.I): continue
        g=g.dropna(subset=[t]).sort_values(t)
        if g[t].duplicated().any(): continue
        s=g.set_index(t).Parameter_Value; delta=s.index.to_series().diff().dropna()
        if delta.empty: continue
        step=delta.mode().iloc[0]
        if step<=pd.Timedelta(0) or not ((delta % step)==pd.Timedelta(0)).all(): continue
        if (s.index[-1]-s.index[0])/step>200000: continue
        s=s.asfreq(step); f=forecast(s); f.update(turbine=str(tid),parameter=str(name),category=cat,meaning=meaning,unit=str(g.Unit.iloc[0]) if 'Unit' in g and pd.notna(g.Unit.iloc[0]) else 'unverified',valid_count=int(s.count()),interval_seconds=step.total_seconds()); results.append(f)
        b=norm(base)
        if b in ['wind speed','wind speed average','21d1-load corrected wind speed']: pairs.setdefault(str(tid),{})['wind']=s
        if b in ['active power','active power average','c11/.glo.gri.powact','34d1-active power actual']: pairs.setdefault(str(tid),{})['power']=s
        v=s.dropna(); med=v.median(); mad=(v-med).abs().median()
        if len(v)>=36 and mad>0:
            z=.67449*(v-med).abs()/mad; flags=z>3.5
            iso=IsolationForest(n_estimators=50,contamination='auto',random_state=42,n_jobs=1).fit_predict(v.to_numpy().reshape(-1,1))
            for ts in v.index[flags & (iso==-1)]: events.append({'turbine':str(tid),'parameter':str(name),'category':cat,'time':str(ts),'value':float(v.loc[ts]),'robust_z':float(z.loc[ts]),'reason':'MAD and Isolation Forest agree; review operating context'})
    power=[]
    for tid,p in pairs.items():
        if set(p)!={'wind','power'}: continue
        a=pd.DataFrame(p)[['wind','power']].dropna().sort_index(); a=a[a.wind.between(0,80)]; n=len(a)
        if n<60 or a.wind.nunique()<10: continue
        k=int(n*.8); tr=a.iloc[:k]; te=a.iloc[k:]; model=RandomForestRegressor(n_estimators=60,min_samples_leaf=5,random_state=42,n_jobs=1).fit(tr[['wind']],tr.power)
        test=te[te.wind.between(tr.wind.min(),tr.wind.max())]
        if len(test)<10: continue
        pred=model.predict(test[['wind']]); mae=float(np.mean(abs(test.power-pred)))
        power.append({'turbine':tid,'status':'uploaded-day empirical baseline, not OEM expected power','test_mae':mae,'test_count':len(test),'points':[{'time':str(ts),'wind':float(w),'actual':float(y),'expected':float(e)} for (ts,w,y),e in zip(test[['wind','power']].itertuples(name=None),pred)]})
    payload={'provider':provider,'mapping_profile':profile,'forecasts':results,'power_baselines':power,'anomalies':sorted(events,key=lambda x:x['robust_z'],reverse=True),'anomaly_count':len(events),'unmapped':sorted(set(unmapped)),'notes':['Units and sensor mappings require OEM confirmation.','Forecasts refer to the end of the uploaded recording, not current time.','Anomalies are screening candidates, not faults.']}
    Path(output).write_text(json.dumps(payload,indent=2,allow_nan=False),encoding='utf-8'); return payload

if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('csv'); p.add_argument('--provider',required=True); p.add_argument('--mapping-profile',default='auto'); p.add_argument('--mapping',default=str(Path(__file__).with_name('parameter_mapping.xlsx'))); p.add_argument('--out',default='intelligence.json'); a=p.parse_args(); r=analyze(a.csv,a.provider,a.mapping,a.out,mapping_profile=a.mapping_profile); print('Forecast candidates:',len(r['forecasts']),'Power baselines:',len(r['power_baselines']),'Anomaly readings:',r['anomaly_count'])
