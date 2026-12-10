"""Phase 1 SCADA capability inventory based on the processor's generated workbook.

Does not infer OEM limits, fault codes, or certified availability from tag names.
"""
from pathlib import Path
import re
import pandas as pd

ANALYSES = [
    ('Generation and wind trend', ('wind', 'power_or_energy')),
    ('OEM power curve', ('wind', 'power', 'oem_curve')),
    ('Thermal monitoring', ('temperature', 'oem_limits')),
    ('Vibration monitoring', ('vibration', 'oem_limits')),
    ('Downtime and availability', ('state_transitions', 'state_dictionary')),
    ('Repetitive/extended breakdowns', ('fault_events', 'fault_dictionary')),
    ('Predictive maintenance', ('history', 'failure_labels')),
]

def _classify(name):
    s = str(name).lower().replace('\n', ' ')
    if re.search(r'vibrat|accel|swinging|\bacc\.', s): return 'vibration'
    if re.search(r'temp|thermal|bearing.*(?:°c|\[c\])', s): return 'temperature'
    if re.search(r'wind.*speed|windspeed|winspe', s): return 'wind'
    if re.search(r'energy|\bkwh\b|cnt10mpropow|power out absolute', s): return 'energy'
    if re.search(r'active.power|powact|power average|power output|\bkw\b', s): return 'power'
    if re.search(r'alarm|fault|error.code|trip.code', s): return 'fault_candidate'
    if re.search(r'plc|state|status|operating.mode', s): return 'state_candidate'
    if re.search(r'rotor.*speed|generator.*speed|\brpm\b', s): return 'rotational_speed'
    return 'other'

def create_validation_report(report_path, provider, outdir):
    """Append Phase 1 sheets to an existing analysis XLSX; return summary data."""
    report_path, outdir = Path(report_path), Path(outdir)
    with pd.ExcelFile(report_path) as xls:
        mapping_sheet = 'Tag_Mapping' if 'Tag_Mapping' in xls.sheet_names else 'Parameter_Mapping'
        if mapping_sheet not in xls.sheet_names:
            raise ValueError('Existing analysis report has no tag-mapping sheet.')
        mapping = pd.read_excel(xls, sheet_name=mapping_sheet)
        summary = pd.read_excel(xls, sheet_name='Summary') if 'Summary' in xls.sheet_names else pd.DataFrame()

    is_inox = mapping_sheet == 'Tag_Mapping'
    name_col = 'Variable' if is_inox else 'Source_Tag'
    if name_col not in mapping.columns:
        raise ValueError(f'Missing expected mapping column: {name_col}')
    inventory = mapping.copy()
    inventory.insert(0, 'Provider', provider)
    inventory.insert(1, 'Detected_Category', inventory[name_col].map(_classify))
    if is_inox:
        inventory['Valid_Readings'] = pd.to_numeric(inventory.get('N_Valid'), errors='coerce').fillna(0).astype(int)
        inventory['Missing_Readings'] = pd.to_numeric(inventory.get('N_Missing'), errors='coerce').fillna(0).astype(int)
    else:
        inventory['Valid_Readings'] = pd.to_numeric(inventory.get('N_Valid'), errors='coerce').fillna(0).astype(int)
        inventory['Missing_Readings'] = pd.to_numeric(inventory.get('N_Missing'), errors='coerce').fillna(0).astype(int)
    inventory['Usable_Numeric_Data'] = inventory['Valid_Readings'] > 0
    inventory['Interpretation'] = 'Tag category inferred from name; units and OEM meaning may need confirmation'
    usable = set(inventory.loc[inventory['Usable_Numeric_Data'], 'Detected_Category'])
    has = lambda category: category in usable
    evidence = {
        'wind': has('wind'), 'power': has('power'), 'energy': has('energy'),
        'temperature': has('temperature'), 'vibration': has('vibration'),
        'state_candidate': has('state_candidate'), 'fault_candidate': has('fault_candidate'),
    }
    rows = []
    def add(name, status, basis, next_step):
        rows.append({'Analysis': name, 'Readiness': status, 'Evidence_From_Workbook': basis, 'Remaining_Requirement': next_step})
    if evidence['wind'] and (evidence['power'] or evidence['energy']):
        add('Generation and wind trend', 'Candidate - validate units', 'Wind and power/energy tags with numeric readings', 'Verify timestamps, energy semantics and units')
    else:
        add('Generation and wind trend', 'Insufficient data', 'Required wind and power/energy pair not identified', 'Locate missing tags or confirm alternate names')
    if evidence['wind'] and evidence['power']:
        add('OEM power curve', 'Empirical curve possible; OEM comparison unavailable', 'Wind and power tags with numeric readings', 'OEM reference curve, rated power, operating-state filtering and unit confirmation')
    else:
        add('OEM power curve', 'Insufficient data', 'Wind/power pair not identified', 'Locate wind and active power tags')
    for label, tag in [('Thermal monitoring','temperature'), ('Vibration monitoring','vibration')]:
        add(label, 'Statistical monitoring possible' if evidence[tag] else 'Insufficient data',
            f'{tag} tag candidates found' if evidence[tag] else f'No numeric {tag} tags identified',
            'Verify tag semantics, units, comparable operating states; OEM limits unavailable' if evidence[tag] else 'Provide corresponding sensor tags')
    add('Downtime and availability', 'State interpretation pending' if evidence['state_candidate'] else 'Estimated non-generation only if wind/power available' if evidence['wind'] and evidence['power'] else 'Insufficient data',
        'State-like tags found' if evidence['state_candidate'] else 'No confirmed timestamped state transitions',
        'Timestamped transitions, OEM state-code dictionary and downtime definitions; cannot certify availability')
    add('Repetitive/extended breakdowns', 'Fault-code interpretation pending' if evidence['fault_candidate'] else 'Potential abnormal events only' if evidence['wind'] and evidence['power'] else 'Insufficient data',
        'Fault-like tags found' if evidence['fault_candidate'] else 'No confirmed fault event log',
        'Alarm/fault event times, code dictionary and confirmed breakdown definitions')
    add('Predictive maintenance', 'Anomaly monitoring candidate' if len(usable - {'other'}) >= 2 else 'Insufficient data',
        f'{len(usable - {"other"})} recognized numeric signal categories',
        'Longitudinal history and verified failures needed for validated failure prediction')
    readiness = pd.DataFrame(rows)
    quality = []
    if not summary.empty and {'Item','Value'}.issubset(summary.columns):
        for _, r in summary.iterrows():
            item = str(r['Item'])
            if any(k in item.lower() for k in ('timestamp','interval','missing','duplicate','timezone','utc offset','log time')):
                quality.append({'Check': item, 'Reported_Value': str(r['Value']), 'Validation_Status': 'Review source semantics'})
    quality.append({'Check':'OEM threshold and fault-code definitions', 'Reported_Value':'Not supplied', 'Validation_Status':'Not validated'})
    quality.append({'Check':'SCADA parameter classification', 'Reported_Value':'Heuristic name matching', 'Validation_Status':'Review OEM tag meanings'})
    quality_df = pd.DataFrame(quality)
    outdir.mkdir(parents=True, exist_ok=True)
    inventory.to_csv(outdir / 'scada_parameter_inventory.csv', index=False)
    readiness.to_csv(outdir / 'scada_analysis_readiness.csv', index=False)
    with pd.ExcelWriter(report_path, engine='openpyxl', mode='a', if_sheet_exists='replace') as writer:
        inventory.to_excel(writer, sheet_name='SCADA_Parameter_Inventory', index=False)
        readiness.to_excel(writer, sheet_name='Analysis_Readiness', index=False)
        quality_df.to_excel(writer, sheet_name='Validation_Summary', index=False)
    return {'inventory': inventory, 'readiness': readiness, 'validation': quality_df}
