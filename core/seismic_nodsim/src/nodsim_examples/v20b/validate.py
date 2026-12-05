"""Run and save the V2.0-B acceptance cases and backend diagnostics."""
import argparse
import hashlib
import json
from pathlib import Path
import platform
from time import perf_counter
from copy import deepcopy

import numpy as np
import pandas as pd

from nodsim_core.network import load
from nodsim_solver import simulate, simulate_batch
from .cases import FROZEN, standards, frozen_case

ROOT=Path(__file__).resolve().parents[2]
FROZEN_HASH='e795dee2fe7652dfd9f4c69fd0e91acf2d95fc1e41a54784b9a1eddbee58beba'
COMP=('water','oil','gas')


def dump(path,obj):
    Path(path).write_text(json.dumps(obj,indent=2,ensure_ascii=False,allow_nan=False),encoding='utf-8')


def table(path,rows):
    pd.DataFrame(rows).to_csv(path,index=False,encoding='utf-8-sig',float_format='%.15g')


def save_case(root,name,model,parameters,schedule,options,result):
    target=root/name
    target.mkdir(exist_ok=True,parents=True)
    for key,value in [('network',model),('parameters',parameters),('schedule',schedule),('options',options)]:
        dump(target/f'{key}.json',value)
    dump(target/'physics.json',parameters['physics'])
    dump(target/'initial.json',parameters['initial'])
    dump(target/'split_parameters.json',{**parameters, 'physics':'physics.json', 'initial':'initial.json'})
    dump(target/'run.json',{k:result[k] for k in ('status','reason','metrics','backend','well_names',
           'completion_ids','completion_wells','attempts') if k in result})
    if 'day' not in result:
        return
    np.savez_compressed(target/'raw.npz',**{k:v for k,v in result.items() if isinstance(v,np.ndarray)})
    t=result['day']
    table(target/'steps.csv',[dict(day=day,dt=result['dt'][i],Newton=result['iterations'][i],
           residual=result['local_residual'][i],closure=result['saturation_closure'][i],event=result['event_index'][i],
           **{f'balance_{s}':result['absolute_balance'][i,k] for k,s in enumerate(COMP)},
           **{f'relative_{s}':result['relative_balance'][i,k] for k,s in enumerate(COMP)},
           **{f'inventory_{s}':result['inventory'][i,k] for k,s in enumerate(COMP)},
           **{f'well_net_{s}':result['cumulative_net'][i,k] for k,s in enumerate(COMP)},
           ) for i,day in enumerate(t)])
    table(target/'nodes.csv',[dict(day=day,node=node,pressure_MPa=result['pressure'][i,node],
           pv_m3=result['pv'][i,node],Rs=result['rs'][i,node],Rv=result['rv'][i,node],
           **{f'S_{s}':result['saturation'][i,node,k] for k,s in enumerate(COMP)})
           for i,day in enumerate(t) for node in range(len(model['nodes']))])
    table(target/'wells.csv',[dict(day=day,well=w,bhp_MPa=result['well_bhp'][i,j],mode=result['well_mode'][i,j],
           event=result['event_index'][i],
           **{f'net_{s}_sm3d':result['well_rate'][i,j,k] for k,s in enumerate(COMP)},
           **{f'production_{s}_sm3d':max(0.,-result['well_rate'][i,j,k]) for k,s in enumerate(COMP)},
           **{f'injection_{s}_sm3d':max(0.,result['well_rate'][i,j,k]) for k,s in enumerate(COMP)})
           for i,day in enumerate(t) for j,w in enumerate(result['well_names'])])
    table(target/'completions.csv',[dict(day=day,well=result['completion_wells'][j],completion=perf,
           node=result['completion_nodes'][j],
           **{f'net_{s}_sm3d':result['completion_rate'][i,j,k] for k,s in enumerate(COMP)},
           **{f'phase_{s}_rm3d':result['completion_reservoir_rate'][i,j,k] for k,s in enumerate(COMP)})
           for i,day in enumerate(t) for j,perf in enumerate(result['completion_ids'])])
    if len(model['links']):
        table(target/'edges.csv',[dict(day=day,a=edge['a'],b=edge['b'],Tflow=edge['Tflow'],Tex=edge['Tex'],
              **{f'phase_{s}_rm3d':result['edge_reservoir_rate'][i,j,k] for k,s in enumerate(COMP)},
              **{f'component_{s}_sm3d':result['edge_component_rate'][i,j,k] for k,s in enumerate(COMP)},
              **{f'exchange_phase_{s}_sm3d':result['exchange_phase_rate'][i,j,k] for k,s in enumerate(COMP)},
              **{f'exchange_component_{s}_sm3d':result['exchange_component_rate'][i,j,k] for k,s in enumerate(COMP)})
              for i,day in enumerate(t) for j,edge in enumerate(model['links'])])


def criteria(name,r,model,schedule,dt):
    if r['status']!='success':
        return {'ran_to_end':False,'reason':r['reason']}
    q,sw,sg=r['well_rate'],r['saturation'][:,:,0],r['saturation'][:,:,2]
    result=dict(ran_to_end=abs(r['day'][-1]-schedule['end_day'])<1e-10,
                component_balance=r['metrics']['max_component_balance']<=1e-6,
                true_saturation_closure=r['metrics']['max_saturation_closure']<=1e-6,
                saturation_bounds=r['saturation'].min()>=-1e-10 and r['saturation'].max()<=1.+1e-8,
                flash_reconstruct=r['metrics']['max_flash_reconstruction_error']<=1e-9)
    for w in model['wells']:
        mask=np.asarray(r['completion_wells'])==w
        wi=r['well_names'].index(w)
        result['completion_sums']=result.get('completion_sums',True) and bool(np.allclose(r['completion_rate'][:,mask].sum(1),q[:,wi],atol=1e-12,rtol=0.))
    if name=='B01':
        expected=20.+.25*r['day']
        result['analytic_pressure']=np.max(abs(r['pressure'][:,0]-expected))<1e-8
        result['same_host_distinct_WI']=np.max(abs(r['completion_rate'][:,:,0]-[.0625,.1875]))<1e-10
    elif name=='B02':
        expected=20.+(1.+2.*dt)**(-np.arange(len(r['day'])))
        result['analytic_BE_transfer']=np.max(abs(r['pressure'][:,0]-expected))<1e-8
    elif name=='B03':
        result['steady_gravity_and_rate']=np.max(abs(r['pressure']-[21.5,20.5980665,19.696133]))<1e-9 and np.max(abs(r['edge_phase_rate'][:,:,0]-2.))<1e-8
    elif name=='B04':
        result['upstream_displacement_and_positive_oil']=sw[-1,0]>sw[-1,1]>sw[-1,2]>sw[0,2] and -q[-1,1,1]>0.
    elif name=='B05':
        result['gas_front_and_production']=sg[-1,0]>sg[0,0] and np.all(q[-1,1]<0.)
    elif name=='B06':
        result['gas_appears_and_disappears']=sg[0,0]==0. and sg[:,0].max()>1e-4 and sg[-1,0]==0.
        result['Rs_Rv_used']=np.ptp(r['rs'][:,0])>.01 and r['rv'][:,0].max()>0.
    elif name=='B07':
        exchange=r['exchange_component_rate'][:,1,0]
        result['exchange_bidirectional']=exchange.min()<-1e-4 and exchange.max()>1e-4
        result['flow_edge_has_no_exchange']=np.all(r['exchange_component_rate'][:,0]==0.)
    elif name=='B08':
        i=r['event_index']; accepted=r['dt']>0.
        result['rate_limit_shut_reverse']=np.all(r['well_mode'][(i==1)&accepted,0]=='bhp_limit') and np.all(r['well_rate'][(i==2)&accepted,0]==0.) and np.all(q[(i==3)&accepted,0,0]>0.)
        result['controlled_rate']=np.max(abs(q[(i==0)&accepted,0,1]+.25))<1e-10
        result['bhp_limit_value']=np.max(abs(r['well_bhp'][(i==1)&accepted,0]-18.))<1e-10
    elif name=='B09':
        result['both_storage_types_exchange']=np.all(np.max(abs(r['exchange_phase_rate'][:,1:]),axis=(0,2))>0.)
    elif name.startswith('B10'):
        result['frozen_topology_count']=len(r['well_names'])==16 and len(r['completion_ids'])==103 and r['pressure'].shape[1]==48 and len(r['edge_index'])==44
        result['all_completions_have_rate_history']=np.all(np.max(abs(r['completion_rate'][1:]),axis=(0,2))>0.)
    elif name=='X01_N2':
        result['N2_conserved_and_arrives_downstream']=r['metrics']['n2_balance_peak']<1e-9 and r['n2_fraction'][-1,-1]>0. and r['n2_fraction'].max()<=1.+1e-9
    return {k:bool(v) for k,v in result.items()}


def max_difference(a,b):
    if a['status']!=b['status'] or a['status']!='success' or not np.array_equal(a['day'],b['day']):
        return None
    return {k:float(np.max(abs(a[k]-b[k]))) for k in ('pressure','saturation','well_rate','completion_rate')}


def benchmark(model,par,schedule,baseline):
    import importlib.metadata
    results=[]
    for backend in ('cpu_dense','cpu_sparse','cuda_dense'):
        current=simulate(model,par,schedule,{'dt':1.,'backend':backend})
        if 'day' not in current:
            results.append(dict(backend=backend,status=current['status'],reason=current['reason']))
            continue
        start=perf_counter()
        current=simulate(model,par,schedule,{'dt':1.,'backend':backend})
        duration=perf_counter()-start
        results.append(dict(backend=backend,status=current['status'],reason=current['reason'],duration_s=duration,
                            comparison=max_difference(baseline,current)))
    ensemble=[]
    for index in range(8):
        member=deepcopy(par)
        member['multipliers']=dict(PV=1.+.025*(index-3), Tflow=1.+.02*(3-index),Tex=1.+.03*index,WI=1.+.01*index)
        ensemble.append(member)
    base_ensemble=None
    for workers in (1,2,4):
        start=perf_counter()
        runs=simulate_batch(model,ensemble,schedule,{'dt':1.},workers=workers)
        duration=perf_counter()-start
        if base_ensemble is None:
            base_ensemble=runs
        results.append(dict(backend='cpu_ensemble',workers=workers,members=len(runs),duration_s=duration,
                            status='success' if all(r['status']=='success' for r in runs) else 'failed',
                            comparisons=[max_difference(a,b) for a,b in zip(base_ensemble,runs)]))
    return dict(python=platform.python_version(),processor=platform.processor(),
                libraries={p:importlib.metadata.version(p) for p in ('numpy','scipy','numba','pandas','threadpoolctl')},
                procedure='First single-run per backend warms signatures. Second wall-time includes forward setup, solver and in-memory output. Ensemble wall-time includes process startup and data transfer.',runs=results)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=ROOT/'outputs/v20b')
    parser.add_argument('--network',type=Path,default=FROZEN)
    args=parser.parse_args()
    root=args.output
    root.mkdir(exist_ok=True,parents=True)
    assert hashlib.file_digest(args.network.open('rb'),'sha256').hexdigest()==FROZEN_HASH
    model=load(args.network)
    contracts=standards()
    for mode in ('water','oil_water','black_oil'):
        p,s=frozen_case(model,mode)
        contracts['B10_'+mode]=(model,p,s,1.)
    tm,tp,ts,th=deepcopy(contracts['B05'])
    ts['events'][0]['wells']['I']['n2_fraction']=.4
    contracts['X01_N2']=(tm,tp,ts,th)
    summary=[]
    for label,(m,p,s,h) in contracts.items():
        options={'dt':h}
        if label=='X01_N2':
            options['n2_tracer']=True
        result=simulate(m,p,s,options)
        save_case(root,label,m,p,s,options,result)
        checks=criteria(label,result,m,s,h)
        entry=dict(case=label,PASS=all(v is True for v in checks.values()),checks=checks,**result.get('metrics',{}))
        summary.append(entry)
        print(label,entry['PASS'],json.dumps(result.get('metrics', result.get('reason'))),flush=True)
        if label=='B10_black_oil':
            baseline=result
    dump(root/'acceptance.json',summary)
    table(root/'acceptance.csv',[{k:v for k,v in row.items() if k not in ('checks','component_balance_peak')} for row in summary])
    m,p,s,h=contracts['B10_black_oil']
    half=simulate(m,p,s,{'dt':.5})
    save_case(root,'B10_black_oil_half_step',m,p,s,{'dt':.5},half)
    quarter=simulate(m,p,s,{'dt':.25})
    save_case(root,'B10_black_oil_quarter_step',m,p,s,{'dt':.25},quarter)
    variants=[]
    for a,b,steps in [(baseline,half,'1_vs_0.5'),(half,quarter,'0.5_vs_0.25')]:
        if a['status']==b['status']=='success':
            daily=np.arange(0.,61.)
            ia=np.searchsorted(a['day'],daily); ix=np.searchsorted(b['day'],daily)
            if not (np.allclose(b['day'][ix],daily,atol=1e-10,rtol=0) and np.allclose(a['day'][ia],daily,atol=1e-10,rtol=0)):
                raise AssertionError('missing daily output at a comparison time')
            variants.append(dict(dt_days=steps,max_pressure_delta_MPa=float(np.max(abs(a['pressure'][ia]-b['pressure'][ix]))),
              max_saturation_delta=float(np.max(abs(a['saturation'][ia]-b['saturation'][ix]))),
              end_component_net_delta_sm3=(a['cumulative_net'][-1]-b['cumulative_net'][-1]).tolist()))
    checkpoint=root/'stable_checkpoint_day21.npz'
    first=simulate(m,p,s,{'dt':1.,'stop_day':21.,'checkpoint':str(checkpoint)})
    suffix=simulate(m,p,s,{'dt':1.,'restart':str(checkpoint)})
    restart_idx=int(np.flatnonzero(baseline['day']==21.)[0])
    portion={k:baseline[k][restart_idx:] for k in ('day','pressure','saturation','well_rate','completion_rate')}
    # The checkpoint snapshot rates use the new event. Filter it for time integration comparison.
    portion={k:v[1:] for k,v in portion.items()} | {'status':baseline['status']}
    continuation={k:suffix[k][1:] for k in ('day','pressure','saturation','well_rate','completion_rate')} | {'status':suffix['status']}
    restart_diff=max_difference(portion,continuation)
    dump(root/'numerical_diagnostics.json',dict(timestep=variants,restart=dict(max_difference=restart_diff,
         first_status=first['status'],resumed_status=suffix['status'],ends_at_day=suffix['metrics']['final_day'])))
    print('restart', restart_diff, 'timestep', variants,flush=True)
    perf=benchmark(m,p,s,baseline)
    dump(root/'performance.json',perf)
    print('performance', json.dumps(perf),flush=True)
    if not all(row['PASS'] for row in summary) or restart_diff is None or any(v>1e-10 for v in restart_diff.values()):
        raise SystemExit(1)


if __name__=='__main__':
    main()
