"""Evaluate versioned development plans using a single Solver restart state."""

from concurrent.futures import ProcessPoolExecutor
from copy import deepcopy
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np

from core.io import read_json
from core.s03 import forecast_schedule
from nodsim_optimization.bayesian import optimize
from nodsim_solver import simulate
from nodsim_solver.flux import MODES


def prepare_plan(history, specification, wells):
    cutoff = history['end_day']
    duration = float(specification['days'])
    if not 0 < duration <= 3650 or not np.isfinite(duration):
        raise ValueError('预测时长需在 0 至 3650 天内')
    schedule = {0.:deepcopy(history['events'][-1]['wells'])}
    seen=set()
    for event in specification['events']:
        day = float(event['day'])
        name, mode = event['well'], event['mode']
        if not 0<=day<duration or (day,name) in seen or name not in wells or mode not in MODES:
            raise ValueError('井控井名、事件日、方式或同井同日记录有误')
        seen.add((day,name))
        target = float(event['target'])
        limit = event.get('bhp_limit')
        if not np.isfinite(target) or target<0 or (mode!='shut' and mode.endswith('_bhp') and target<=0):
            raise ValueError('请输入有限、有效的井控目标')
        control={'mode':mode,'target':target}
        if limit not in (None,''):
            limit=float(limit)
            if not np.isfinite(limit) or limit<=0:
                raise ValueError('井底压力约束须为正的 MPa 数值')
            control['bhp_limit']=limit
        schedule.setdefault(day,{})[name]=control
    combined={}
    future=[]
    for day,changes in sorted(schedule.items()):
        combined={**combined,**changes}
        future.append({'day':cutoff+day,'wells':combined})
    return forecast_schedule(history,{'end_day':cutoff+duration,'events':future})


def plan_metrics(result, constraints, goal):
    if result['status']!='success':
        return {'objective':0.,'feasible':False,'reason':result.get('reason')}
    day = result['day']
    rates = result['well_rate'][1:]
    dt=np.diff(day)[:,None,None]
    produced=np.sum(np.maximum(0.,-rates)*dt,axis=(0,1))
    injected=np.sum(np.maximum(0.,rates)*dt,axis=(0,1))
    pressure=result['pressure']; weights=result['pv']
    min_p,max_p=float(pressure.min()),float(pressure.max())
    balance=result['metrics']['max_component_balance']
    violated=[]
    for value, name, limit in ((min_p,'min_pressure_MPa',constraints.get('min_pressure_MPa',0.)),
                               (max_p,'max_pressure_MPa',constraints.get('max_pressure_MPa',float('inf'))),
                               (injected[0],'max_water_sm3',constraints.get('max_water_sm3',float('inf'))),
                               (injected[2],'max_gas_sm3',constraints.get('max_gas_sm3',float('inf')))):
        if (value<limit if name.startswith('min') else value>limit):
            violated.append(name)
    if balance>1e-7:
        violated.append('component_balance')
    objective=float(produced[1])
    if goal=='oil_per_water':
        objective/=1.+float(injected[0])
    if goal=='min_water_production':
        objective=-float(produced[0])
    return {'objective':objective,'feasible':not violated,'violations':violated,
            'produced_sm3':dict(zip(('water','oil','gas'),produced.tolist())),
            'injected_sm3':dict(zip(('water','oil','gas'),injected.tolist())),
            'pressure_range_MPa':[min_p,max_p],'component_balance':balance,
            'days':(day-day[0]).tolist(),
            'oil_sm3':np.r_[0.,np.cumsum(np.maximum(0.,-rates[:,:,1]).sum(1)*np.diff(day))].tolist(),
            'mean_pressure_MPa':(np.sum(pressure*weights,axis=1)/np.sum(weights,axis=1)).tolist()}


def run_plans(bound, config, out, emit):
    network=read_json(bound['solver_network'])
    parameters=read_json(bound['parameters_input'])
    history=read_json(bound['schedule_input'])
    opts=read_json(bound['solver_axes'])['options']
    opts.update(restart=bound['restart'])
    cases=config['plans']
    plans=[prepare_plan(history,case,network['wells']) for case in cases]
    constraints=config.get('constraints',{})
    for key,value in constraints.items():
        if key not in ('min_pressure_MPa','max_pressure_MPa','max_water_sm3','max_gas_sm3') or type(value) not in (int,float) or not np.isfinite(value) or value<0:
            raise ValueError('工程约束字段或数值无效')
    if constraints.get('min_pressure_MPa',0)>constraints.get('max_pressure_MPa',float('inf')):
        raise ValueError('最高压力低于最低压力')
    goal = config.get('objective','oil')
    trials, results = [], []
    mode=config['method']
    independent=None
    selected=None
    with np.load(bound['restart'],allow_pickle=False) as checkpoint:
        checkpoint_state=checkpoint['x'].copy()
        cutoff=float(checkpoint['day'])
    if cutoff!=history['end_day']:
        raise ValueError('Restart 与历史制度截止时间不一致')

    def record(plan, tag, res=None):
        if res is None:
            res=simulate(network,parameters,plan,opts)
        if res['status']=='success':
            np.testing.assert_array_equal(np.column_stack((res['pressure'][0],res['component_concentration'][0])), checkpoint_state)
            if res['day'][0]!=cutoff or res['day'][-1]!=plan['end_day']:
                raise ValueError('Restart 预测时间轴不一致')
        results.append((tag,plan,res))
        return plan_metrics(res,constraints,goal)

    if mode=='bayes':
        if len(plans)!=1:
            raise ValueError('贝叶斯优化请选择一个基础方案')
        variables=config.get('variables',[])
        fields=[]
        used=set()
        for entry in variables:
            well, prop = entry['well'], entry['field']
            slot=(well,prop)
            control=next(e['wells'][well] for e in plans[0]['events'] if e['day']==cutoff)
            if (slot in used or prop not in ('target','bhp_limit') or prop not in control or control['mode']=='shut'
                    or entry['low']<0 or (prop=='bhp_limit' and entry['low']<=0)
                    or (control['mode'].endswith('_bhp') and entry['low']<=0)):
                raise ValueError('优化项须对应预测起始日有效且唯一的井控参数')
            used.add(slot)
            fields.append(slot)

        def scenario(values):
            candidate=deepcopy(plans[0])
            event=next(e for e in candidate['events'] if e['day']==cutoff)
            for (name, field), value in zip(fields,values):
                initial=event['wells'][name][field]
                initial_mode=event['wells'][name]['mode']
                for section in candidate['events']:
                    if section['day']<cutoff:
                        continue
                    control=section['wells'][name]
                    if control.get(field)!=initial or control['mode']!=initial_mode:
                        break
                    control[field]=value
            return candidate

        def evaluate(values):
            k=len(results)+1
            emit('evaluate',f'Bayesian candidate {k}')
            return record(scenario(values),f'候选 {k}')

        trials, selected=optimize([(v['low'],v['high']) for v in variables], config.get('evaluations',8),evaluate)
        if selected is not None:
            q=record(scenario(trials[selected]['variables']),'独立复算')
            if not q['feasible'] or not np.isclose(q['objective'],trials[selected]['objective'],rtol=1e-10,atol=1e-10):
                raise ValueError('推荐方案独立物理复算未通过')
            independent=q
    else:
        workers=min(config.get('workers',2),len(plans))
        emit('forecast',f'Running {len(plans)} plans with {workers} processes')
        with ProcessPoolExecutor(max_workers=workers) as pool:
            work=[pool.submit(simulate,network,parameters,plan,opts) for plan in plans]
            for case,plan,future in zip(cases,plans,work):
                trials.append(record(plan,case['name'],future.result()))
    for row,(name,_,_) in zip(trials,results):
        row['name']=name
    with ZipFile(out.directory/'scenarios.zip','w',ZIP_DEFLATED) as bundle:
        from tempfile import TemporaryDirectory
        import json
        with TemporaryDirectory(dir=out.directory,prefix='scenarios-') as name:
            scratch=Path(name)
            for i,(tag,plan,res) in enumerate(results,1):
                label=f'plan_{i:02}'
                if 'day' in res:
                    path=scratch/(label+'.npz')
                    np.savez_compressed(path,**{k:v for k,v in res.items() if isinstance(v,np.ndarray)})
                    bundle.write(path,path.name)
                bundle.writestr(label+'_schedule.json',json.dumps({'name':tag,'schedule':plan},ensure_ascii=False,allow_nan=False))
    out.register('scenario_arrays','scenarios.zip')
    out.json('comparison','comparison.json',{'method':mode,'cutoff_day':cutoff,'objective':goal,'constraints':constraints,
              'trials':trials,'selected':selected,'independent':independent,'source_job_id':config['source_job_id']})
    return {'plans':len(trials),'feasible_plans':sum(r['feasible'] for r in trials),'restart_day':cutoff,
            'independent_verified':independent is not None}
