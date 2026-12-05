"""Run and compare recoverable development scenarios from one engineering checkpoint."""

import argparse
from copy import deepcopy
import csv
from pathlib import Path
from time import perf_counter

import numpy as np

from core.io import read_json, sha256
from core.s03 import forecast_schedule
from nodsim_optimization.search import choose
from nodsim_solver import simulate
from scripts.run_yingmai_full_history import write
from server.research_history import history_statistics


def recovery_metrics(result, dimensions):
    if result['status']!='success':
        return {'objective':0.,'feasible':False,'reason':result.get('reason')}
    dt=np.diff(result['day'])[:,None,None]
    rates=result['well_rate'][1:]
    produced=np.sum(np.maximum(0.,-rates)*dt,axis=(0,1))
    injected=np.sum(np.maximum(0.,rates)*dt,axis=(0,1))
    pressure=result['pressure']
    low,high=dimensions['pressure_range_MPa']
    balance=result['metrics']['max_component_balance']
    return {'objective':float(produced[1]),'feasible':bool(pressure.min()>=low and pressure.max()<=high
                and balance<1.e-7 and injected[0]<=dimensions['water_injection_cap_sm3']),
            'produced_sm3':dict(zip(('water','oil','gas'),produced.tolist())),
            'injected_sm3':dict(zip(('water','oil','gas'),injected.tolist())),
            'pressure_end_range_MPa':[float(pressure[-1].min()),float(pressure[-1].max())],
            'max_component_balance':balance}


def sample_controls(history, multipliers=(0.75,1.,1.15), days=90):
    cutoff=history['end_day']
    result=[]
    for multiplier in multipliers:
        wells=deepcopy(history['events'][-1]['wells'])
        for control in wells.values():
            if control['mode']=='produce_liquid_rate':
                control['target']*=multiplier
        result.append({'name':f'产液目标 {multiplier:.0%}', 'production_multiplier':multiplier,
                       'schedule':{'end_day':cutoff+days,'events':[{'day':cutoff,'wells':wells}]}})
    return result


def summarize_history(source, out):
    network = read_json(source / 'network.json')
    with np.load(source / 'baseline_forward.npz', allow_pickle=False) as arrays:
        statistics = history_statistics(network, arrays)
    for role in ('node_inventory', 'edge_throughput'):
        records = statistics.pop(role)
        with (out / f'{role}.csv').open('w', newline='', encoding='utf-8-sig') as file:
            writer = csv.DictWriter(file, list(records[0]))
            writer.writeheader()
            writer.writerows(records)
    statistics.pop('first_day')
    write(out / 'history_diagnostics.json', statistics)

def run(source,out,override=None,workers=3):
    out.mkdir(parents=True,exist_ok=False)
    network=read_json(source/'network.json'); params=read_json(source/'parameters_input.json')
    history=read_json(source/'schedule_input.json'); opts=read_json(source/'solver_options.json')
    summary=read_json(source/'baseline_forward.json')
    checkpoint=source/'history_restart.npz'
    assert summary['metrics']['final_day']==history['end_day'] and summary['status']=='success'
    settings={**opts,'restart':checkpoint}
    cutoff=history['end_day']
    guidance=summary['pvt_envelope']
    default_goals={'pressure_range_MPa':[guidance['pressure_table_lower_MPa'],guidance['pressure_table_upper_MPa']],
                   'water_injection_cap_sm3':0.}
    choices=sample_controls(history) if override is None else override['choices']
    limits=default_goals if override is None else override['constraints']
    if not choices or len({v['name'] for v in choices})!=len(choices):
        raise ValueError('Scenario names must be distinct')
    plans=[forecast_schedule(history,v['schedule']) for v in choices]
    wall=perf_counter()
    if workers>1:
        from concurrent.futures import ProcessPoolExecutor
        with ProcessPoolExecutor(max_workers=min(workers,len(plans))) as pool:
            futures=[pool.submit(simulate,network,params,plan,settings) for plan in plans]
            result=[work.result() for work in futures]
    else:
        result=[simulate(network,params,plan,settings) for plan in plans]
    metrics=[recovery_metrics(r,limits) for r in result]
    with np.load(source/'baseline_forward.npz',allow_pickle=False) as previous:
        for r in result:
            if r['status']=='success':
                assert r['day'][0]==cutoff
                for key in ('pressure','saturation','component_concentration','cumulative_net','rs','rv'):
                    np.testing.assert_array_equal(r[key][0],previous[key][-1],err_msg=key)
    names=[v['name'] for v in choices]
    selection=choose(list(range(len(choices))),lambda i: metrics[i],
                    lambda i: recovery_metrics(simulate(network,params,plans[i],settings),limits))
    selected=selection['preferred']['choice']
    if selection['status']!='VERIFIED_SMOKE' or not np.isclose(selection['independent']['objective'], metrics[selected]['objective']):
        raise ValueError('Independent selected-plan recalculation failed')
    for i,(record,choice) in enumerate(zip(result,choices),1):
        if record['status']=='success':
            np.savez_compressed(out/f'scenario_{i:02}.npz',**{k:v for k,v in record.items() if isinstance(v,np.ndarray)})
        write(out/f'scenario_{i:02}_schedule.json',choice['schedule'])
    evidence={'scope':'research_forecast_from_engineering_prior','history_end_day':cutoff,
              'history_end_date':summary['end_date'],'checkpoint_sha256':sha256(checkpoint),'same_cutoff_state_exact':True,
              'constraints':limits,'trials':[{'name':name,**m} for name,m in zip(names,metrics)],
              'selected_plan':names[selected],'independent_rerun':selection['independent'],
              'workers':min(workers,len(plans)), 'wall_s':perf_counter()-wall}
    write(out/'forecast_comparison.json',evidence)
    summarize_history(source,out)
    print(evidence,flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('history',type=Path);parser.add_argument('output',type=Path)
    parser.add_argument('--plans',type=Path);parser.add_argument('--workers',type=int,default=3)
    config=parser.parse_args()
    run(config.history,config.output,read_json(config.plans) if config.plans else None,config.workers)

