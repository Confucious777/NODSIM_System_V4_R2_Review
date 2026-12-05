"""Reconstruct and run the complete Yingmai engineering well schedule."""

import argparse
from collections import Counter, defaultdict
from configparser import ConfigParser
import csv
from datetime import date, datetime
import json
from pathlib import Path
import struct
import time

import numpy as np
import psutil

from core.io import read_json, sha256
from nodsim_core.network import load
from nodsim_solver import simulate
from scripts.run_tnav_engineering_forward import MONTHS, SECTION

ROOT = Path(__file__).resolve().parents[1]
START = date(2011, 4, 1)


def records(lines, wells):
    controls, report_days = defaultdict(lambda: defaultdict(list)), []
    section, current = None, START
    for number, line in enumerate(lines, 1):
        value = line.split('--', 1)[0].strip()
        if not value:
            continue
        if SECTION.fullmatch(value):
            section = value
            if section.startswith('WCON') and section not in {'WCONHIST','WCONINJH'} or section in {'TSTEP','WELOPEN','WELTARG'}:
                raise ValueError(f'Unsupported schedule operation {section} on line {number}')
            continue
        if value == '/':
            section = None
            continue
        if section not in {'DATES','WCONHIST','WCONINJH'}:
            continue
        fields = value.rstrip('/').split()
        if section == 'DATES':
            day, month, year = fields
            current = date(int(year), MONTHS.index(month.upper()) + 1, int(day))
            if report_days and current <= report_days[-1]:
                raise ValueError(f'Nonmonotonic report date on line {number}')
            report_days.append(current)
            continue
        well = fields[0].strip("'\"")
        if well not in wells:
            raise ValueError(f'Well {well} does not belong to this model')
        if section == 'WCONHIST':
            if len(fields) != 8 or fields[2] != 'LRAT' or fields[6] != '3*':
                raise ValueError(f'Unsupported producer record on line {number}')
            oil, water, gas, historical_bhp = map(float, [*fields[3:6], fields[7]])
            role, mode, state, target = 'production', 'produce_liquid_rate', fields[1], oil + water
        else:
            if fields[1] not in {'WATER','GAS'} or not (fields[2] == 'SHUT' and len(fields) == 3
                                                       or len(fields) == 6 and fields[-2:] == ['7*','RATE']):
                raise ValueError(f'Unsupported injector record on line {number}')
            role, mode, state = 'injection', f'inject_{fields[1].lower()}_rate', fields[2]
            target = 0. if state == 'SHUT' else float(fields[3])
            oil, water, gas, historical_bhp = None, None, None, None
        if state not in {'OPEN','SHUT'} or not np.isfinite(target) or target < 0:
            raise ValueError(f'Invalid historical record on line {number}')
        controls[current][well].append(dict(line=number,date=current.isoformat(),well=well,role=role,mode=mode,
                                            state=state,target=target,oil=oil,water=water,gas=gas,
                                            history_bhp_bar=historical_bhp))
    if not report_days or report_days[0] <= START or report_days[-1] in controls:
        raise ValueError('Missing terminal report date')
    return report_days, controls


def reference_results(folder, report_days, wells):
    metadata = ConfigParser(delimiters=('=',), strict=False, interpolation=None)
    metadata.optionxform = str
    with (folder/'well.meta').open(encoding='utf-8-sig') as file:
        metadata.read_file(file)
    index = {datetime.strptime(k,'%d.%m.%Y').date(): int(v) for k,v in metadata['timesteps'].items()}
    path = folder/'well.res'
    with path.open('rb') as file:
        file.seek(128)
        size, slots, props, allocated, valid = struct.unpack('<5I',file.read(20))
    if (size != 8 or valid > allocated or path.stat().st_size != 1024 + size*slots*props*valid
            or any(index[d] >= valid for d in [START,*report_days])):
        raise ValueError('The TN results do not span the deck schedule')
    data = np.memmap(path, dtype='<f8', mode='r', offset=1024, shape=(valid,props,slots))
    columns = {s:int(metadata['properties'][key]) for s,key in {
        'pressure_limit_bar':'WELL_LIMIT_BHP', 'oil':'WELL_CALC_OIL_RATE', 'water':'WELL_CALC_WATER_RATE',
        'gas':'WELL_CALC_GAS_RATE', 'water_in':'WELL_CALC_WATER_INJ', 'gas_in':'WELL_CALC_GAS_INJ'}.items()}
    units = metadata['units']
    if int(units['WELL_LIMIT_BHP']) != 21:
        raise ValueError('Unexpected stored native pressure units')
    well_index = {w:int(metadata['objects'][f"'{w}'"]) for w in wells}
    results = {}
    for key in [START,*report_days]:
        frame = data[index[key]]
        results[key] = {w:{name:float(frame[col,i]) for name,col in columns.items()} for w,i in well_index.items()}
    return results


def schedule_for(report_days, updates, wells, reference):
    modes = Counter()
    roles = {'produce_liquid_rate':'production','inject_water_rate':'injection','inject_gas_rate':'injection'}
    shut = {'mode':'shut','target':0.}
    current = {w:shut.copy() for w in wells}
    events, audit = [{'day':0,'wells':current.copy()}], []
    for day, after in zip(report_days,report_days[1:]):
        previous = current.copy()
        for well, rows in updates.get(day,{}).items():
            next_frame = reference[after][well]
            positive = [row for row in rows if row['state']=='OPEN' and row['target']>0.]
            role_candidates = {r['role'] for r in positive}
            direction = ('injection' if next_frame['water_in']+next_frame['gas_in']>1.e-6
                         else 'production' if next_frame['oil']+next_frame['water'] < -1.e-6 else None)
            same_day = len(role_candidates)>1
            if same_day and direction not in role_candidates:
                raise ValueError(f'TN reference shows no decisive executed direction for {well} {day}')
            selected = next((r for r in reversed(positive) if not same_day or r['role']==direction),None)
            if selected:
                role = selected['role']
                if direction == role and next_frame['pressure_limit_bar']>0.:
                    bhp_limit = next_frame['pressure_limit_bar']/10.
                    origin = 'matching TN effective well limit on following report'
                else:
                    # Confirmed default limits used in the original run for the same control role.
                    bhp_limit = {'production':.1013,'injection':689.12}[role]
                    origin = 'TN common effective limit for control role'
                current[well] = {'mode':selected['mode'],'target':selected['target'],'bhp_limit':bhp_limit}
                modes[current[well]['mode']] += 1
            else:
                applicable = [r for r in rows if r['role']==roles.get(current[well]['mode'])]
                if applicable or not roles.get(current[well]['mode']):
                    current[well] = shut.copy()
                    modes['shut'] += 1
                origin = 'zero or shut event for the current direction'
            for row in rows:
                audit.append(dict(**row,simulated_mode=current[well]['mode'],used_target=current[well]['target'],
                                  effective_limit_MPa=current[well].get('bhp_limit'),paired_report=after.isoformat(),
                                  tn_report_direction=direction,dual_positive=same_day,
                                  selected=row is selected,decision=origin))
        if current != previous:
            events.append({'day':(day-START).days,'wells':current.copy()})
    return {'events':events,'end_day':(report_days[-1]-START).days}, audit, modes


def write(path, value):
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf8')


def bound_controls(plan, audit, network, param):
    """Use a conservative node-pressure envelope within the TN PVT table coverage."""
    pvt=param['physics']['pvt_tables']
    low=max(pvt['oil'][0]['p_MPa'][0],pvt['gas'][0]['p_MPa'])
    high=min(pvt['oil'][0]['p_MPa'][-1],pvt['gas'][-1]['p_MPa'])
    depths=param['physics']['depth_m']
    wells={w:[depths[c['node']] for c in network['completions'] if c['well']==w] for w in network['wells']}
    # Margin protects connected phases against converting the well datum pressure to node pressure.
    extent=max(max(z)-min(z) for z in wells.values())
    head=0.012 * extent
    floor, ceiling=low + head, high - head
    if floor>=ceiling:
        raise ValueError('Well depths span the pressure envelope')
    for event in plan['events']:
        for control in event['wells'].values():
            mode=control['mode']
            if mode.startswith('produce'):
                control['bhp_limit']=max(floor,control['bhp_limit'])
            elif mode.startswith('inject'):
                control['bhp_limit']=min(ceiling,control['bhp_limit'])
    for row in audit:
        mode, limit = row['simulated_mode'],row['effective_limit_MPa']
        row['case_limit_MPa']=(max(floor,limit) if mode.startswith('produce') else min(ceiling,limit)) if limit else None
    return {'pressure_table_lower_MPa':low,'pressure_table_upper_MPa':high,
            'well_head_margin_MPa':head,'producer_min_MPa':floor,'injector_max_MPa':ceiling}


def run(deck, reference, prior, out, *, prepare_only=False, run_days=None, pvt_envelope=False):
    out.mkdir(parents=True,exist_ok=False)
    network = load(prior/'model/network.json')
    param = read_json(prior/'parameters_input.json')
    param['provenance']['well_controls']='TN deck WCONHIST/WCONINJH, effective TN limit from reference well result'
    source_deck = reference/'INCLUDE'/deck.name
    if sha256(deck) != sha256(source_deck):
        raise ValueError('The TN original run uses a different schedule file')
    reference_data = reference/'RESULTS/2-8'
    days, updates = records(deck.read_text('utf-8-sig',errors='replace').splitlines(),network['wells'])
    native = reference_results(reference_data,days,network['wells'])
    plan, audit, modes = schedule_for(days,updates,network['wells'],native)
    envelope = bound_controls(plan, audit, network, param) if pvt_envelope else None
    if envelope:
        param['provenance']['pvt_envelope'] = envelope
    opts = {'dt':7.,'min_dt':1.e-5,'tol':2.e-10,'max_newton':28}
    for name,value in [('parameters_input.json',param),('schedule_input.json',plan),('solver_options.json',opts),('network.json',network)]:
        write(out/name,value)
    with (out/'well_control_trace.csv').open('w',newline='',encoding='utf-8-sig') as f:
        output=csv.DictWriter(f, fieldnames=list(audit[0])); output.writeheader(); output.writerows(audit)
    control_audit = {'start_date':START.isoformat(),'end_date':days[-1].isoformat(),'control_days':len(plan['events']),
                     'total_records':len(audit),'dual_positive_well_days':sum(r['dual_positive'] and r['selected'] for r in audit),
                     'modes':dict(modes),'pvt_envelope':envelope,'schedule_sha256':sha256(deck),'reference_well_meta_sha256':sha256(reference_data/'well.meta')}
    write(out/'schedule_audit.json',control_audit)
    print(json.dumps(control_audit),flush=True)
    if prepare_only:
        return
    if run_days:
        opts['stop_day'] = float(run_days)
    start = time.perf_counter()
    result=simulate(network,param,plan,{**opts, 'checkpoint':out/'history_restart.npz', 'checkpoint_final_only':True})
    summary = {k:v for k,v in result.items() if not isinstance(v,np.ndarray) and k!='attempts'}
    summary.update(control_audit, scope='field_engineering_forward', elapsed_s=time.perf_counter()-start,
                   peak_resident_bytes=psutil.Process().memory_info().peak_wset)
    write(out/'baseline_forward.json',summary)
    if 'day' in result:
        np.savez_compressed(out/'baseline_forward.npz',**{k:v for k,v in result.items() if isinstance(v,np.ndarray)})
        with (out/'newton_attempts.jsonl').open('w',encoding='utf8') as file:
            for row in result['attempts']:
                file.write(json.dumps(row,ensure_ascii=False,allow_nan=False)+'\n')
    print(json.dumps({key:summary.get(key) for key in ('status','reason','metrics','elapsed_s','peak_resident_bytes')}),flush=True)
    if result['status']!='success':
        raise RuntimeError(result['reason'])


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--prepare-only',action='store_true')
    parser.add_argument('--run-days',type=int)
    parser.add_argument('--pvt-envelope',action='store_true')
    parser.add_argument('--deck',type=Path,default=ROOT.parent/'2-8数模/INCLUDE/2-8_SCHEDULE.inc')
    parser.add_argument('--reference',type=Path,default=ROOT.parent/'NODSIM_2026-11-27/cases/2-8(1)_history_fit/tnavigator_field_reference_gpu_20261128')
    parser.add_argument('--prior',type=Path,default=ROOT/'evidence/s04-ab/tn-engineering-forward-inventory')
    args=parser.parse_args()
    run(args.deck,args.reference,args.prior,args.output,prepare_only=args.prepare_only,run_days=args.run_days,pvt_envelope=args.pvt_envelope)
