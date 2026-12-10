import argparse,json,re
from pathlib import Path
import numpy as np
import pandas as pd
from intelligence import registry,classify,norm

def enrich(csv,data):
    profile=data.get('mapping_profile') or data['provider']
    reg=registry(Path(__file__).with_name('parameter_mapping.xlsx'),profile); d=pd.read_csv(csv,low_memory=False)
    t='Timestamp' if 'Timestamp' in d else 'Interval_End'; tag='Parameter_Name' if 'Parameter_Name' in d else 'Source_Tag'
    d[t]=pd.to_datetime(d[t],errors='coerce');d['Parameter_Value']=pd.to_numeric(d.Parameter_Value,errors='coerce').replace([np.inf,-np.inf],np.nan)
    d=d[d.Data_Quality_Flag.astype(str).str.lower().isin(['valid','unvalidated'])].dropna(subset=[t,'Parameter_Value'])
    if d.Turbine_ID.nunique()>1: raise ValueError('One turbine per workbook required')
    rows=[]
    for name,g in d.groupby(tag):
        cat,base,_,agg=classify(name,profile,reg)
        if cat=='unmapped' or g[t].duplicated().any():continue
        u=str(g.Unit.iloc[0]) if pd.notna(g.Unit.iloc[0]) else ''
        rows.append((str(name),cat,norm(base),agg,u,g.set_index(t).Parameter_Value.sort_index()))
    for section in data['categories'].values():section['engineering_kpis']=[];section['trends']={}
    def add(cat,label,v,u,note):
        if np.isfinite(v):data['categories'][cat]['engineering_kpis'].append(dict(label=label,value=f'{v:,.3f}',unit=u,note=note))
    def pick(pattern,agg,units):return [r for r in rows if re.search(pattern,r[2]) and r[3]==agg and r[4] in units]
    def extreme(label,rs,low=False):
        if not rs:return
        r=(min if low else max)(rs,key=lambda r:r[5].min() if low else r[5].max());s=r[5];ts=s.idxmin() if low else s.idxmax();add('physical',label,s.loc[ts],r[4],f'{r[0]} · {ts}')
    extreme('Peak component temperature',[r for r in rows if r[1]=='physical' and r[3]=='max' and r[4] in ('°C','C')])
    extreme('Peak vibration',pick(r'acc\.|vibration','max',('m/s²','m/s2')))
    extreme('Minimum oil inlet pressure',pick('oil inlet pressure','min',('bar',)),True)
    rises=[]
    for r in pick('bearing.*temp','avg',('°C','C')):
        s=r[5];v=(s-s.reindex(s.index-pd.Timedelta(hours=1)).set_axis(s.index)).dropna()
        if len(v):rises.append((*r[:5],v))
    extreme('Largest bearing temperature change over 60 min',rises)
    for label,pattern,agg,unit in [('Maximum blade angle spread','^angle blade [123]$','avg','°'),('Battery interval maximum voltage spread','^voltage battery [123]$','max','V')]:
        rs=pick(pattern,agg,(unit,))
        if len(rs)==3:
            a=pd.concat([r[5] for r in rs],axis=1).dropna();s=a.max(axis=1)-a.min(axis=1)
            if len(s):add('physical',label,s.max(),unit,f'Matched intervals · {s.idxmax()}')
    power=pick(r'^(active power|active power average|c11/\.glo\.gri\.powact|34d1-active power actual)$','avg',('kW',));wind=pick(r'^(wind speed|wind speed average|21d1-load corrected wind speed)$','avg',('m/s',))
    energy=pick(r'^(@cnt10mpropow|energy production 10min)$','sum',('kWh',))
    if len(energy)==1 and (energy[0][5]>=0).all():add('non_physical','Recorded production energy',energy[0][5].sum()/1000,'MWh',f'{len(energy[0][5])} valid intervals; source sign convention provisional')
    for label,rs in [('Active power',power),('Wind speed',wind)]:
        if len(rs)!=1:continue
        r=rs[0];add('non_physical','Average '+label.lower(),r[5].mean(),r[4],'Mean of valid recorded intervals');add('non_physical','Peak interval-average '+label.lower(),r[5].max(),r[4],str(r[5].idxmax()))
        f=next((f for f in data['categories']['non_physical']['forecasts'] if f['parameter']==r[0]),None)
        if f:add('non_physical','Next-interval '+label.lower(),f['display_prediction'],r[4],f"{f['display_model']} · {f['forecast_time']}")
    for name,cat,base,agg,u,s in rows:
        if agg!='avg':continue
        sample=s.iloc[::max(1,int(np.ceil(len(s)/600)))];sample=pd.concat([sample,s.iloc[-1:]]);sample=sample[~sample.index.duplicated()];data['categories'][cat]['trends'][name]=[[str(ts),float(v)] for ts,v in sample.items()]
    return data
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('csv');p.add_argument('dashboard');a=p.parse_args();path=Path(a.dashboard);data=enrich(a.csv,json.loads(path.read_text(encoding='utf-8')));path.write_text(json.dumps(data,allow_nan=False),encoding='utf-8');print({c:len(v['engineering_kpis']) for c,v in data['categories'].items()})
