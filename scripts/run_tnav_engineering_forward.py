"""Prepare and run the first Yingmai engineering forward case from the native TN deck."""

import argparse
import csv
from datetime import date
import json
from pathlib import Path
import re
import shutil

import numpy as np
from scipy.optimize import brentq
from scipy.special import expit, logit
from scipy.spatial import cKDTree

from core.io import sha256
from nodsim_core.network import load
from nodsim_integration.field_preparation import normalized_deck, pressure_only_pvt_candidate
from nodsim_solver import simulate
from scripts.map_tnav_seismic_initial import named_arrays, restart, tabulate, world_points

ROOT = Path(__file__).resolve().parents[1]
SECTION = re.compile(r"[A-Z][A-Z_0-9]+\Z")
MONTHS = 'JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC'.split()


def controls(text, wells, start, end):
    """Replay the supported early schedule and retain the original rate and pressure fields."""
    current = {well: {'mode':'shut', 'target':0.} for well in wells}
    events, audit = {0: current.copy()}, []
    keyword, current_date = None, start
    for number, line in enumerate(text.splitlines(), 1):
        line = line.split('--', 1)[0].strip()
        if not line:
            continue
        if SECTION.fullmatch(line):
            keyword = line
            if keyword.startswith('WCON') and keyword != 'WCONHIST' or keyword in {'TSTEP', 'WELOPEN', 'WELTARG'}:
                raise ValueError(f'Unsupported early schedule keyword {keyword} at line {number}')
            continue
        if line == '/':
            keyword = None
            continue
        if keyword == 'DATES':
            day, month, year = line.rstrip('/').split()
            control_date = date(int(year), MONTHS.index(month.upper()) + 1, int(day))
            if control_date < current_date:
                raise ValueError(f'Nonmonotonic schedule at line {number}')
            current_date = control_date
            if current_date >= end:
                break
        if keyword != 'WCONHIST':
            continue
        record = line.rstrip('/').split()
        well, status, mode = record[:3]
        well = well.strip("'\"")
        if well not in current or status not in {'OPEN', 'SHUT'} or mode != 'LRAT' or len(record) != 8 or record[6] != '3*':
            raise ValueError(f'Unsupported WCONHIST row at line {number}')
        oil, water, gas, bhp_bar = map(float, [*record[3:6], record[7]])
        if not np.isfinite([oil, water, gas, bhp_bar]).all() or min(oil, water, gas) < 0 or bhp_bar <= 0:
            raise ValueError(f'Invalid historical rates or BHP at line {number}')
        elapsed = (current_date - start).days
        audit.append(dict(date=current_date.isoformat(), source_line=number, well=well, state=status,
                          oil_sm3_d=oil, water_sm3_d=water, gas_sm3_d=gas, source_bhp_MPa=bhp_bar/10.))
        current[well] = ({'mode':'produce_liquid_rate','target':oil+water,'bhp_limit':bhp_bar/10.}
                         if status == 'OPEN' else {'mode':'shut','target':0.})
        events[elapsed] = current.copy()
    if not any(control['mode'] != 'shut' for day in events.values() for control in day.values()):
        raise ValueError('Selected window has no open wells')
    return {'end_day':(end-start).days,'events':[{'day':day, 'wells':event} for day,event in sorted(events.items())]}, audit


def allocate_pv(nominal, overlap, target):
    """Keep direct overlap, then apportion the residual TN reference PV by seismic prior weight."""
    nominal, overlap = np.asarray(nominal,float), np.asarray(overlap,float)
    remainder = target - overlap.sum()
    if (nominal.ndim != 1 or nominal.shape != overlap.shape or not len(nominal)
            or not np.isfinite(np.r_[nominal,overlap,target]).all() or np.any(nominal <= 0)
            or np.any(overlap < 0) or remainder <= 0):
        raise ValueError('Invalid TN overlap or PV constraint')
    return overlap + remainder * nominal/nominal.sum()


def reconcile_water(volume, overlap, sampled_sw, stock_factor, stock_target):
    """Keep the overlapping water volume and constrain the residual pore space using TN stock water."""
    volume, overlap, sampled_sw, stock_factor = (np.asarray(x,float) for x in (volume,overlap,sampled_sw,stock_factor))
    if (volume.ndim != 1 or any(x.shape != volume.shape for x in (overlap,sampled_sw,stock_factor))
            or not np.isfinite(np.r_[volume,overlap,sampled_sw,stock_factor,stock_target]).all()
            or np.any(volume <= 0.) or np.any(overlap < 0.) or np.any(overlap > volume)
            or np.any((sampled_sw < 0.) | (sampled_sw > 1.)) or np.any(stock_factor <= 0.)):
        raise ValueError('Invalid water stock constraint inputs')
    direct_water = overlap * sampled_sw
    remainder = volume - overlap
    target = stock_target - float(direct_water @ stock_factor)
    cap = float(remainder @ stock_factor)
    if not 0. < target < cap:
        raise ValueError('TN stock water is outside the available pore volume')
    prior = logit(np.clip(sampled_sw, 1.e-9, 1.-1.e-9))
    shift = brentq(lambda x: float((remainder * expit(prior+x)) @ stock_factor)-target, -80., 80.)
    return (direct_water + remainder * expit(prior + shift)) / volume


def complete_state(tn, network, overlap_path):
    grid = dict(named_arrays(tn/'2-8.EGRID', {'GRIDHEAD','ACTNUM','COORD','ZCORN'}))
    deck_init = dict(named_arrays(tn/'2-8.INIT', {'PORV','SATNUM'}))
    frame = restart(tn/'2-8.UNRST')
    active = np.flatnonzero(grid['ACTNUM'])
    pv = np.asarray(deck_init['PORV'][active],float)
    satnum = np.asarray(deck_init['SATNUM'],int)
    if len(satnum) == len(grid['ACTNUM']):
        satnum = satnum[active]
    fields = np.column_stack([frame['PRESSURE']/10., frame['SWAT'], frame['SGAS']]).astype(float)
    if len(active) != len(satnum) or len(active) != len(fields):
        raise ValueError('TN state, regions and grid have different active counts')
    with overlap_path.open(encoding='utf-8-sig',newline='') as stream:
        direct = list(csv.DictReader(stream))
    nodes = network['nodes']
    if [int(record['node_id']) for record in direct] != [node['id'] for node in nodes]:
        raise ValueError('TN direct overlap rows differ from the seismic network')
    volume = allocate_pv([node['pv'] for node in nodes], [float(r['tn_overlap_pv_ref_m3']) for r in direct], pv.sum())
    candidates = np.flatnonzero((pv>0) & (satnum>0))
    centers = world_points(grid,active[candidates],(.5,.5,.5))
    tree = cKDTree(centers)
    distances, neighbors = tree.query([node['xyz'] for node in nodes], k=16)
    rows = []
    for node, overlap, dist, nearby, node_pv in zip(nodes,direct,distances,neighbors,volume):
        index = candidates[nearby]
        weights = pv[index] / np.maximum(dist, 1.)**2
        region = int(np.bincount(satnum[index],weights).argmax())
        if overlap['pressure_MPa']:
            pressure, sw, sg = (float(overlap[name]) for name in ('pressure_MPa','sw','sg'))
            source = 'TN target-cell overlap'
        else:
            pressure, sw, sg = np.average(fields[index],axis=0,weights=weights)
            source = 'TN nearest 16 cell engineering extrapolation'
        rows.append(dict(node_id=node['id'],pressure_MPa=float(pressure),sw=float(sw),sg=float(sg),
                         so=float(1.-sw-sg),SATNUM=region,tn_depth_m=float(np.average(centers[nearby,2],weights=weights)),
                         nominal_xyz_nearest_tn_distance_m=float(dist[0]),initial_source=source,
                         tn_overlap_pv_m3=float(overlap['tn_overlap_pv_ref_m3']),engineering_pv_ref_m3=float(node_pv)))
    return rows


def run(output):
    tn = ROOT.parent/'NODSIM/2-8/tnavigator_init'
    include = ROOT.parent/'2-8数模/INCLUDE'
    prior = ROOT/'evidence/s04-ab/tn-initial-review'
    start,end = date(2011,4,1),date(2011,5,1)
    output.mkdir(parents=True,exist_ok=False)
    for name in ('RP','PVT','PROPS','SCHEDULE','SOLUTION'):
        filename = f'2-8_{name}.inc'
        if sha256(include/filename) != sha256(tn/'INCLUDE'/filename):
            raise ValueError(f'Deck input differs from restart source {filename}')
    network = load(prior/'network.json')
    rows = complete_state(tn,network,prior/'node_initial_state.csv')
    pvt,rp,_,_,engineering = normalized_deck(include)
    tables = {}
    for entry in rp:
        group = tables.setdefault(str(entry['table']),{}).setdefault(entry['keyword'],[])
        group.append([entry[col] for col in ('saturation','kr_displacing','kr_oil','pc_MPa')])
    phy = pressure_only_pvt_candidate(pvt,engineering)
    phy.update(p_ref=engineering['rock']['reference_pressure_MPa'],rock_cr=engineering['rock']['compressibility_per_MPa'],
               gravity=True,depth_m=[r['tn_depth_m'] for r in rows],depth_status='metres_positive_down_verified',
               relperm_tables=tables,node_relperm_regions=[str(r['SATNUM']) for r in rows])
    inventory = json.loads((prior/'mapping_review.json').read_text('utf8'))
    water = phy['pvt_tables']['water']
    pressure = np.array([row['pressure_MPa'] for row in rows])
    bw = water['formation_volume_factor'] * np.exp(-water['compressibility_per_mpa'] *
                                                     (pressure-water['reference_pressure_mpa']))
    pv_factor = 1. + phy['rock_cr'] * (pressure-phy['p_ref'])
    if any(row['sg'] for row in rows):
        raise ValueError('This inventory reconciliation assumes no initial free gas')
    sw = reconcile_water([r['engineering_pv_ref_m3'] for r in rows], [r['tn_overlap_pv_m3'] for r in rows],
                         [r['sw'] for r in rows], pv_factor/bw, inventory['tn_reconstructed_water_stock_sm3'])
    for row, value in zip(rows,sw):
        row['tn_sampled_sw'] = row['sw']
        row['sw'], row['so'] = float(value), 1.-float(value)
    params = {'physics':phy,'initial':{name:[r[col] for r in rows] for name,col in
               [('pressure','pressure_MPa'),('sw','sw'),('sg','sg')]},
              'multipliers':{'PV':{str(r['node_id']):r['engineering_pv_ref_m3']/n['pv'] for r,n in zip(rows,network['nodes'])}},
              'provenance':{'scope':'field_engineering_forward','initial_report_date':start.isoformat(),
                            'pv':'TN reference PV constrained by overlap plus allocation of remainder by Builder PV prior',
                            'well_controls':'Deck WCONHIST LRAT, with its BHP field used as an engineering lower bound',
                            'water_inventory':'TN surface-water stock constraint on nonoverlap pore volumes',
                            'boundary':'closed network sensitivity case; TN analytical aquifer is outside this calculation', 'conductance':'existing geometric Tflow/Tex/WI priors',
                            'depth':'PV/distance weighted nearby TN grid depths registered by nominal coordinates',
                            'satnum':'PV/distance weighted majority of the local 16 TN cells',
                            'pvt':'original TN PVDO/PVDG/PVTW, no compositional transfer'}}
    schedule, audit = controls((include/'2-8_SCHEDULE.inc').read_text('utf-8-sig',errors='replace'),network['wells'],start,end)
    opts = {'dt':1.,'min_dt':1.e-6,'tol':2.e-10,'max_newton':28}
    for name,data in [('parameters_input.json',params),('schedule_input.json',schedule),('solver_options.json',opts)]:
        (output/name).write_text(json.dumps(data,ensure_ascii=False,allow_nan=False),encoding='utf8')
    tabulate(output/'engineering_initial_state.csv',rows)
    tabulate(output/'engineering_well_controls.csv',audit)
    result = simulate(network,params,schedule,opts)
    report = {name:result[name] for name in ('status','reason','metrics','well_names','completion_ids','attempts') if name in result}
    report.update(start_date=start.isoformat(),end_date=end.isoformat(),scope='field_engineering_forward',
                  reference_inventory_sm3={'water':inventory['tn_reconstructed_water_stock_sm3'],
                                           'oil':inventory['tn_reconstructed_oil_stock_sm3']})
    if result['status'] == 'success':
        report['initial_inventory_sm3'] = dict(zip(('water','oil','gas'),result['initial_inventory'].tolist()))
        np.testing.assert_allclose(report['initial_inventory_sm3']['water'], report['reference_inventory_sm3']['water'],rtol=2e-8)
        np.testing.assert_allclose(report['initial_inventory_sm3']['oil'], report['reference_inventory_sm3']['oil'],rtol=0.01)
    (output/'baseline_forward.json').write_text(json.dumps(report,ensure_ascii=False,allow_nan=False),encoding='utf8')
    print(json.dumps({key:report.get(key) for key in ('status','reason','metrics')},ensure_ascii=False),flush=True)
    if result['status'] != 'success' or result['metrics']['final_day'] != schedule['end_day']:
        raise RuntimeError(result['reason'] or 'Run ended before the requested day')
    np.savez_compressed(output/'baseline_forward.npz',**{k:v for k,v in result.items() if isinstance(v,np.ndarray)})


def register_forward(output, workspace):
    from core.io import read_json
    from server.field_review import APPROVED_FILES, register
    from server.store import Store, safe_relative

    output = output.resolve()
    run_result = read_json(output/'baseline_forward.json')
    schedule = read_json(output/'schedule_input.json')
    if (run_result.get('status') != 'success' or run_result.get('scope') != 'field_engineering_forward'
            or run_result['metrics']['final_day'] != schedule['end_day']):
        raise ValueError('Run the engineering schedule to completion before registration')
    prior = ROOT/'evidence/s04-ab/tn-initial-review'
    source_revision = sha256(prior/'field_preparation.json')
    review = read_json(prior/'field_preparation.json')
    bundle = output/'model'
    bundle.mkdir(exist_ok=True)
    for name in (set(APPROVED_FILES.values()) | set(review['provenance'])) - {'field_preparation.json'}:
        source = safe_relative(prior.resolve(), name)
        pin = review['provenance'].get(name)
        if pin is not None and sha256(source) != pin:
            raise ValueError(f'Mismatched source input {name}')
        shutil.copyfile(source, safe_relative(bundle, name))
    for name in ('parameters_input.json','schedule_input.json','solver_options.json','engineering_initial_state.csv',
                 'engineering_well_controls.csv'):
        source = output/name
        if not source.is_file() and name == 'engineering_initial_state.csv':
            source = ROOT/'evidence/s04-ab/tn-engineering-forward-inventory'/name
        if not source.is_file() and name == 'engineering_well_controls.csv':
            source = output/'well_control_trace.csv'
        shutil.copyfile(source,bundle/name)
        review['provenance'][name] = sha256(bundle/name)
    review['engineering_forward'] = {'source_revision':source_revision,'start_date':run_result['start_date'],
                                     'end_date':run_result['end_date'],'duration_days':schedule['end_day'],
                                     'inventory_constraint':bool(run_result.get('initial_inventory_sm3') or run_result.get('pvt_envelope')),
                                     'pvt_envelope':run_result.get('pvt_envelope')}
    review['forward'] = {'ready':True,'blockers':[]}
    (bundle/'field_preparation.json').write_text(json.dumps(review,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf8')
    return register(Store(workspace),'yingmai',bundle)['id']


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--register-workspace', type=Path)
    parser.add_argument('--register-only', action='store_true')
    args = parser.parse_args()
    if args.register_only and args.register_workspace is None:
        parser.error('--register-only requires --register-workspace')
    if not args.register_only:
        run(args.output)
    if args.register_workspace:
        print(register_forward(args.output, args.register_workspace))
