"""Build compact dashboard data from the Stage 1 intelligence JSON."""
import argparse, json, re
from pathlib import Path
from collections import defaultdict
from datetime import datetime

def component(name):
    n=name.lower()
    rules=[('Pitch system',r'blade|pitch|axis box'),('Battery',r'battery'),('Hub',r'hub'),('Gearbox',r'gearbox|\bhss\b|\bims\b'),('Generator',r'generator|gen\.'),('Cooling system',r'cooling|water temperature|water inlet|water outlet'),('Converter',r'converter|igbt|dc.bus|gsc|lsc|rectifier|choke|heat sink'),('Nacelle and yaw',r'nacelle|yaw'),('Tower',r'tower'),('Rotor and drivetrain',r'rotor|acc\.|swinging|main bearing'),('Lubrication',r'oil')]
    for label,pattern in rules:
        if re.search(pattern,n): return label
    return 'Other / unconfirmed'

def build(data):
    forecasts=data['forecasts']; anomalies=data['anomalies']
    if len(anomalies)!=data['anomaly_count']:
        raise ValueError('Truncated anomaly list: rerun updated intelligence.py first')
    intervals={(f['turbine'],f['parameter']):f.get('interval_seconds') for f in forecasts}
    grouped=defaultdict(list)
    for a in anomalies: grouped[(a['turbine'],a['parameter'],a['category'])].append(a)
    events=[]
    for (tid,param,cat),rows in grouped.items():
        step=intervals.get((tid,param)); batches=[]
        for a in sorted(rows,key=lambda r:r['time']):
            if not batches or not step or (datetime.fromisoformat(a['time'])-datetime.fromisoformat(batches[-1][-1]['time'])).total_seconds()!=step: batches.append([])
            batches[-1].append(a)
        for b in batches:
            peak=max(b,key=lambda a:a['robust_z'])
            events.append(dict(turbine=tid,parameter=param,category=cat,component=component(param) if cat=='physical' else None,start=b[0]['time'],end=b[-1]['time'],readings=len(b),peak_value=peak['value'],peak_robust_z=peak['robust_z'],reason=peak['reason']))
    events.sort(key=lambda e:(e['readings'],e['peak_robust_z']),reverse=True)
    result={'provider':data['provider'],'mapping_profile':data.get('mapping_profile',data['provider']),'notes':data['notes'],'categories':{},'power_baselines':data['power_baselines'],'all_events':events}
    for cat in ('physical','non_physical'):
        fs=[f for f in forecasts if f['category']==cat]; es=[e for e in events if e['category']==cat]; valid=[]
        for f in fs:
            if f.get('status')!='preliminary': continue
            f=dict(f); better=f.get('horizon_validated',False) and f['test_mae'] is not None and f['persistence_test_mae'] is not None and f['test_mae']<f['persistence_test_mae']; f['beats_persistence']=better
            f['display_model']=f['model']
            f['display_prediction']=f['prediction']
            f['display_forecast_series']=f['forecast_series']
            f['display_mae']=f['test_mae']
            f['reliability_note']='Preliminary; held-out improvement observed' if better else 'Preliminary Ridge forecast; held-out improvement not established'
            if cat=='physical': f['component']=component(f['parameter'])
            valid.append(f)
        components=[]
        if cat=='physical':
            for c in sorted({component(f['parameter']) for f in fs}):
                ce=[e for e in es if e['component']==c]; components.append({'name':c,'events':len(ce),'status':'Review' if ce else 'No flagged events in screened series'})
        result['categories'][cat]={'kpis':{'forecast_candidates':len(fs),'successful_forecasts':len(valid),'unavailable_forecasts':len(fs)-len(valid),'models_beating_persistence':sum(f['beats_persistence'] for f in valid),'flagged_readings':sum(e['readings'] for e in es),'anomaly_events':len(es),'component_groups':len(components),'component_groups_for_review':sum(c['events']>0 for c in components)},'components':components,'forecasts':valid,'top_events':es[:10],'conclusion':f'{len(es)} unusual reading clusters identified; review operating context. {len(valid)} preliminary forecasts available.'}
    return result

if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('json'); p.add_argument('--out',default='dashboard.json'); a=p.parse_args(); result=build(json.loads(Path(a.json).read_text(encoding='utf-8'))); Path(a.out).write_text(json.dumps(result,indent=2,allow_nan=False),encoding='utf-8');
    for cat,v in result['categories'].items(): print(cat, json.dumps(v['kpis']))
