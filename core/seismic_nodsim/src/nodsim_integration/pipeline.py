"""Configuration-driven integration of the frozen Builder, Solver and History APIs."""
from copy import deepcopy
import json
from pathlib import Path
import numpy as np
import yaml
from threadpoolctl import threadpool_limits
from nodsim_core.network import load, validate
from nodsim_history import history_match, forecast
from nodsim_history.ensemble import evaluate
from nodsim_history.observations import prepare, schedule_for
from nodsim_history.parameterization import Parameterization
from nodsim_solver import simulate, simulate_batch
from .tables import day, group_table, injection_controls, make_schedule, observations, physics_tables, rows


def write(path, value):
    Path(path).write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf8')


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def raw(path, result):
    np.savez_compressed(path,**{key:value for key,value in result.items() if isinstance(value,np.ndarray)})


class FieldBlocked(ValueError):
    """The case lacks a traceable physical or observation input."""


def missing_field_evidence(config):
    evidence=config.get('field_evidence',{})
    required=['production','controls','PVT','relperm','initial','rock_compressibility','network_parameters']
    return [key for key in required if evidence.get(key,{}).get('status')!='verified' or not evidence[key].get('source')]


def field_gate(config, network, base, plan, data, cutoff):
    if config.get('scope')!='field':
        return
    missing=missing_field_evidence(config)
    if network['parameter_status'].lower().find('synthetic')>=0 or 'synthetic' in str(base.get('provenance','')).lower():
        missing.append('field calibrated initial physical inputs')
    if data:
        valid,_=prepare(data,network,plan,cutoff)
        if not any(r['period']=='history' for r in valid): missing.append('independent history observations')
    elif config['mode'] in ('history','integrated'):
        missing.append('independent observations')
    if missing:
        raise FieldBlocked('Field application blocked: '+', '.join(dict.fromkeys(missing)))


def materialize_multipliers(network, multipliers):
    """Apply baseline multipliers before fitting new grouped multipliers."""
    answer=deepcopy(network)
    ids={'PV':[(str(n['id']),n) for n in answer['nodes']],
         'WI':[(c['id'],c) for c in answer['completions']]}
    for key in ('Tflow','Tex'):
        ids[key]=[(f"{v['a']}:{v['b']}",v) for v in answer['links']]
    for key,specification in multipliers.items():
        if key not in ids: raise ValueError(f'unknown parameter {key}')
        entries=ids[key]
        if isinstance(specification,dict):
            keyed={str(k):float(v) for k,v in specification.items()}
            if set(keyed)-{r[0] for r in entries}: raise ValueError(f'unknown {key} object ID')
            factors=[keyed.get(k,1.) for k,_ in entries]
        elif np.ndim(specification)==0:
            factors=[float(specification)]*len(entries)
        else:
            factors=np.asarray(specification,float)
        if (len(factors)!=len(entries) or not np.isfinite(factors).all() or
                np.any(np.asarray(factors)<=0.)):
            raise ValueError(f'baseline {key} multipliers must be finite and positive')
        for (_,record),factor in zip(entries,factors):
            if key=='PV':
                record['pv']*=float(factor)
                record['pv_by_medium']={k:x*float(factor) for k,x in record['pv_by_medium'].items()}
            else:
                record[key]*=float(factor)
    validate(answer)
    return answer


def build_network(config, path, output):
    builder=config.get('builder',{})
    if config.get('network') and not builder.get('rebuild'):
        return load(path(config['network']))
    if not builder.get('config'):
        raise ValueError('supply a saved network or Builder input configuration')
    from nodsim_builder.stage_a_r1 import run
    configured=path(builder['config'])
    root=path(builder.get('project_root','.'))
    if builder.get('recompute_source'):
        from nodsim_builder.stage_a_source import run as source_run
        from nodsim_builder.stage_a_network import run as static_run
        from nodsim_builder.stage_a_branch import run as branch_run
        from nodsim_builder.stage_a_verify import run as verify_run
        source_config=path(builder['source_config'])
        source=output/'raw_builder_geometry'
        branch=output/'raw_builder_partitions'
        r1_config=yaml.safe_load(configured.read_text(encoding='utf-8-sig'))
        with threadpool_limits(1):
            source_run(root,source,source_config)
            static_run(source,branch,source_config)
            verify_run(source,branch)
            branch_run(source,branch,source_config)
            verify_run(source,branch)
        references={'baseline_network':branch/'branch_n040/network.json',
                    'baseline_ownership':branch/'branch_n040/source_mapping.npz',
                    'baseline_path_audit':branch/'branch_n040/parallel_path_audit.csv',
                    'source_geometry':source/'geometric_support.npz',
                    'completion_geometry':source/'open_completion_geometry.csv',
                    'well_tracks':source/'well_trajectory.csv','source_quality':source/'raw_data_quality.json'}
        r1_config['inputs'].update({key:str(value.resolve()) for key,value in references.items()})
        configured=output/'builder_r1_effective.yaml'
        configured.write_text(yaml.safe_dump(r1_config,allow_unicode=True),encoding='utf8')
    with threadpool_limits(1):
        run(root,configured,output/'builder')
    return load(output/'builder/B_fracture_carrier/network.json')


def sensitivity_screen(network,base,plan,data,groups,cutoff,options,workers,threshold, forward_batch=simulate_batch):
    space=Parameterization(network,groups)
    historical=schedule_for(plan,cutoff,[])
    eligible=[row for row in data if row['day']<=cutoff]
    used,_=prepare(eligible,network,historical,cutoff)
    if not used:
        raise ValueError('no independent history observations available for sensitivity screening')
    subplan=schedule_for(historical,cutoff,used)
    delta=np.minimum(np.log(1.2),np.minimum(-space.bounds[0],space.bounds[1])*.9)
    basis=np.diag(delta)
    result=evaluate(network,base,space,np.concatenate([basis,-basis]),subplan,used,options,workers,forward_batch)
    if result['failed']:
        raise ValueError(f'sensitivity forwards failed: {result["failed"]}')
    sigma=np.array([row['sigma'] for row in used]); positive,negative=np.split(result['responses'],2)
    swing=np.sqrt(np.mean(((positive-negative)/sigma)**2,axis=1))
    report=[dict(name=g['name'],kind=g['kind'],rms_response_sigma=float(value),low=float(np.exp(-dm)),high=float(np.exp(dm)),
                 active=bool(value>=threshold)) for g,value,dm in zip(groups,swing,delta)]
    return [g for g,v in zip(groups,swing) if v>=threshold],report,result['attempts']


def execute(config_path, destination=None, *, forward_batch=None):
    config_path=Path(config_path).resolve()
    config=read(config_path) if config_path.suffix.lower()=='.json' else yaml.safe_load(config_path.read_text(encoding='utf-8-sig'))
    def path(value): return (config_path.parent/Path(value)).resolve()
    def table_source(value):
        if isinstance(value,dict): return {**value,'path':path(value['path'])}
        return path(value)
    output=Path(destination).resolve() if destination else path(config['output'])
    output.mkdir(parents=True,exist_ok=False)
    mode=config['mode']
    append=dict(mode=mode,scope=config.get('scope','synthetic'))
    try:
        if mode not in ('static','forward','history','predict','integrated'):
            raise ValueError(f'unknown execution mode {mode}')
        network=build_network(config,path,output)
        write(output/'network_input.json',network)
        append['network']=validate(network)
        write(output/'config_snapshot.json',config)
        if mode=='static':
            write(output/'status.json',append|{'status':'success'})
            return output
        if config.get('scope')=='field':
            missing=missing_field_evidence(config)
            if missing:
                raise FieldBlocked('Field application blocked: '+', '.join(missing))
        base=read(path(config['parameters']))
        base=physics_tables(base,{k:table_source(v) for k,v in config.get('physics_tables',{}).items()},network)
        base.update(config.get('parameter_overrides',{}))
        if mode in ('history','integrated') and base.get('multipliers'):
            network=materialize_multipliers(network,base.pop('multipliers'))
            write(output/'network_input.json',network)
            append['network']=validate(network)
        if config.get('schedule'):
            plan=read(path(config['schedule']))
        else:
            controls=rows(table_source(config['control_table'])) if config.get('control_table') else []
            if config.get('injection_table'):
                controls.extend(injection_controls(rows(table_source(config['injection_table']))))
            if not controls:
                raise ValueError('supply the schedule or approved control records')
            plan=make_schedule(controls,network,config['start_date'],config['end_date'],config.get('well_aliases'))
        data=[]
        for kind,sources in config.get('observations',{}).items():
            inputs=sources if isinstance(sources,list) else [sources]
            for dataset in inputs:
                data.extend(observations(rows(table_source(dataset)),kind,network,config['start_date'],config.get('well_aliases')))
        cutoff=day(config['history_end_date'],config['start_date']) if config.get('history_end_date') else config.get('history_end',0.)
        field_gate(config,network,base,plan,data,cutoff)
        write(output/'parameters_input.json',base)
        write(output/'schedule_input.json',plan)
        options=dict(config.get('options',{}))
        for key in ('dt','min_dt','tol','stop_day'):
            if key in options and options[key] is not None:
                options[key]=float(options[key])
        if mode in ('forward','predict','integrated'):
            solved=simulate(network,base,plan,options)
            raw(output/'baseline_forward.npz',solved)
            result={k:solved[k] for k in ('status','reason','metrics','well_names','completion_ids','attempts') if k in solved}
            write(output/'baseline_forward.json',result)
            if solved['status']!='success': raise ValueError(str(solved['reason']))
        if mode in ('history','integrated'):
            groups=group_table(table_source(config['group_table'])) if config.get('group_table') else read(path(config['groups']))
            fit=config.get('fit',{})
            workers=fit.get('workers',1)
            if 'sensitivity_threshold_sigma' in fit:
                groups,screen,audit=sensitivity_screen(network,base,plan,data,groups,cutoff,options,workers,fit['sensitivity_threshold_sigma'],forward_batch or simulate_batch)
                write(output/'sensitivity_screen.json',{'groups':screen,'attempts':audit,'history_end':cutoff,
                      'threshold_sigma':fit['sensitivity_threshold_sigma']})
            write(output/'active_groups.json',groups)
            historical=history_match(network,base,plan,[row for row in data if row['day']<=cutoff],groups,history_end=cutoff,
                 options=options,members=fit.get('members',40),alphas=fit.get('alphas',[4.]*4),seed=fit.get('seed',4100),workers=workers,forward_batch=forward_batch)
            write(output/'history_audit.json',{'status':historical['status'],'iterations':historical['iterations'],'observations':historical['audit'],
                'attempts':[stage['attempts'] for stage in historical['stages']]})
            if historical['status']!='success': raise ValueError('history has unrecovered members')
            np.savez_compressed(output/'history_ensembles.npz',prior=historical['prior'],posterior=historical['posterior'],
                    history_parameters=np.stack([r['members'] for r in historical['stages']]),
                    history_response=np.stack([r['responses'] for r in historical['stages']]))
            physical=historical['posterior'].mean(axis=0)
            posterior=Parameterization(network,groups).posterior_network(physical)
            posterior['parameter_status']=config.get('scope','synthetic')+'_ESMDA_posterior'
            write(output/'posterior_network.json',posterior)
            append.update(active_parameters=len(groups),history_observations=len(historical['rows']))
            if mode=='integrated':
                blind=forecast(network,base,plan,data,groups,historical['prior'],historical['posterior'],history_end=cutoff,
                              options=options,workers=workers,forward_batch=forward_batch)
                write(output/'forecast_audit.json',{'status':blind['status'],'observations':blind['audit'],
                    'attempts':{label:run['attempts'] for label,run in blind['runs'].items()}})
                if blind['status']!='success': raise ValueError('forecast has unrecovered members')
                from .report import export_forecast
                export_forecast(output,network,base,options,cutoff,blind,historical,scope=append['scope'])
                append['holdout_observations']=sum(r['period']=='prediction' for r in blind['rows'])
                if 'scientific_figures' in config:
                    figure_inputs=config['scientific_figures']
                    from nodsim_examples.v20d.figures import make_figures
                    make_figures(output,path(figure_inputs['truth_case']),path(figure_inputs['trajectories']))
        write(output/'status.json',append|{'status':'success'})
    except (ValueError,TypeError,KeyError,OSError,RuntimeError,IndexError) as error:
        write(output/'status.json',append|{'status':'blocked' if isinstance(error,FieldBlocked) else 'failed','reason':str(error)})
        raise
    return output
