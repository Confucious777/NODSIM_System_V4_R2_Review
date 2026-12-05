"""Run three ES-MDA experiments using the frozen black-oil Solver."""
import argparse
import csv
from copy import deepcopy
import hashlib
from pathlib import Path
from time import perf_counter
import numpy as np
import pandas as pd
from nodsim_examples.v20b.validate import dump,table
from nodsim_core.network import validate
from nodsim_solver import simulate
from nodsim_history import history_match, forecast
from nodsim_history.parameterization import Parameterization
from nodsim_history.observations import schedule_for, vector
from nodsim_history.diagnostics import normalized_ensemble, per_series
from nodsim_history.sensitivity import correlation
from nodsim_history.uncertainty import bands, coverage
from .cases import ROOT, FROZEN, fixture, observation_templates

OUT=ROOT/'outputs/v20c'
HASH='e795dee2fe7652dfd9f4c69fd0e91acf2d95fc1e41a54784b9a1eddbee58beba'


def write_observations(path, rows):
    fields=('day','start_day','location','kind','value','sigma','unit','truth')
    with path.open('w', encoding='utf-8-sig', newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def raw(target,result):
    if result is None:
        return
    np.savez_compressed(target,**{k:v for k,v in result.items() if isinstance(v,np.ndarray)})


def synthetic(net,p,plan,space,true,history_end,pressures,options,seed):
    templates=list(observation_templates(net,plan,history_end,pressures))
    prepared=schedule_for(plan,plan['end_day'],templates)
    answer=simulate(net,space.parameters(np.log(true),p),prepared,options)
    if answer['status']!='success':
        raise RuntimeError(f"truth simulation failed: {answer['reason']}")
    true_response=vector(answer,templates)
    rng=np.random.default_rng(seed)
    for row,value in zip(templates,true_response):
        kind=row['kind']
        base={'oil_rate':.018,'water_rate':.012,'gas_rate':.17,'bhp':.045,'pressure':.025}[kind]
        sigma=(max(base,.055*abs(value)) if kind.endswith('_rate') else base)
        noise=rng.normal()*sigma
        if kind.endswith('_rate'):
            noise=max(noise,-.9*value) if value>1e-8 else 0.
        row.update(value=float(value+noise) if row['day']<=history_end else float(value),
                   sigma=float(sigma),truth=float(value))
    return templates,answer


def summarize(target, key, model, base, plan, groups, truth, cutoff, member_count, options, observations, hist, pred, t0):
    point=hist['posterior'].mean(0)
    space=Parameterization(model,groups)
    postnet=space.posterior_network(point)
    validate(postnet)
    postnet['parameter_status']='synthetic_ESMDA_posterior'
    dump(target/'posterior_network.json',postnet)
    dump(target/'posterior_parameters.json',space.parameters(point,base))
    prior_result=simulate(model,base,pred['plan'],options)
    posterior_result=simulate(postnet,base,pred['plan'],options)
    raw(target/'nominal_forward.npz',prior_result); raw(target/'posterior_point_forward.npz',posterior_result)
    rows=pred['rows']
    table(target/'observation_audit.csv',pred['audit'])
    obs=np.array([v['value'] for v in rows]); sigma=np.array([v['sigma'] for v in rows]); true=np.array([observations[r['row_id']]['truth'] for r in rows])
    prior=pred['runs']['prior']['responses']; posterior=pred['runs']['posterior']['responses']
    predicted={name:bands(value) for name,value in [('prior',prior),('posterior',posterior)]}
    for name,value in [('nominal',prior_result),('posterior_point',posterior_result)]:
        if value['status']=='success':
            predicted[name]={'point':vector(value,rows)}
    table(target/'responses.csv',[r|{'truth':true[i]}|{f'{label}_{quantile}':values[i] for label,series in predicted.items()
            for quantile,values in series.items()} for i,r in enumerate(rows)])
    table(target/'per_well_variable_error.csv',per_series(rows,prior.mean(0),posterior.mean(0)))
    counts={}
    for period in ('history','prediction'):
        mask=np.array([r['period']==period for r in rows])
        counts[period]={'observations':int(mask.sum())}
        for label in ('prior','posterior'):
            sims=pred['runs'][label]['responses'][:,mask]
            counts[period][label]=normalized_ensemble(sims,obs[mask],sigma[mask])|{
                'coverage_90_of_truth':coverage(sims,true[mask]),'mean_width_90_sigma':float(np.mean((np.quantile(sims,.95,axis=0)-np.quantile(sims,.05,axis=0))/sigma[mask]))}
        if 'nominal' in predicted:
            counts[period]['nominal_nrmse']=float(np.sqrt(np.mean(((predicted['nominal']['point'][mask]-obs[mask])/sigma[mask])**2)))
        if 'posterior_point' in predicted:
            counts[period]['posterior_point_nrmse']=float(np.sqrt(np.mean(((predicted['posterior_point']['point'][mask]-obs[mask])/sigma[mask])**2)))
    support=np.exp(hist['prior']); updated=np.exp(hist['posterior'])
    names=[g['name'] for g in groups]
    corr=correlation(hist['posterior'])
    sensitivity=hist['sensitivity']
    reference_correlations=corr.copy(); np.fill_diagonal(reference_correlations,0.)
    table(target/'parameter_summary.csv',[dict(name=g['name'],kind=g['kind'],truth=truth[i],lower=g['lower'],upper=g['upper'],
              prior_p05=np.quantile(support[:,i],.05),prior_median=np.median(support[:,i]),prior_mean=support[:,i].mean(),
              prior_p95=np.quantile(support[:,i],.95),posterior_p05=np.quantile(updated[:,i],.05),posterior_median=np.median(updated[:,i]),
              posterior_mean=updated[:,i].mean(),posterior_p95=np.quantile(updated[:,i],.95),archive_point=np.exp(point[i]),
              spread_ratio=hist['posterior'][:,i].std(ddof=1)/hist['prior'][:,i].std(ddof=1),
              sensitivity=sensitivity['rms'][i],strongest_correlation=reference_correlations[i,np.argmax(abs(reference_correlations[i]))],
              correlation_with=names[np.argmax(abs(reference_correlations[i]))]) for i,g in enumerate(groups)])
    pd.DataFrame(corr,index=names,columns=names).to_csv(target/'posterior_correlations.csv',encoding='utf-8-sig')
    np.savez_compressed(target/'ensemble_arrays.npz', prior_log=hist['prior'],posterior_log=hist['posterior'],
               prior_response=prior,posterior_response=posterior,sensitivity=sensitivity['coefficients'],
               sensitivity_singular_values=sensitivity['singular_values'], history_parameters=np.stack([v['members'] for v in hist['stages']]),
               history_response=np.stack([v['responses'] for v in hist['stages']]))
    for label,run in pred['runs'].items():
        dest=target/'accepted_forwards'/label; dest.mkdir(exist_ok=True,parents=True)
        for i,result in enumerate(run['results']):
            raw(dest/f'{i:03}.npz',result)
        dump(target/f'{label}_forward_index.json',[dict(member=i,well_names=r['well_names'],completion_ids=r['completion_ids'],metrics=r['metrics']) for i,r in enumerate(run['results'])])
    timing={label:res['seconds'] for label,res in pred['runs'].items()}
    all_metrics=[x['metrics'] for res in pred['runs'].values() for x in res['results']]
    result=dict(case=key,status='success',history_end=cutoff,end_day=plan['end_day'],members=member_count,
                parameters=len(groups),nodes=len(model['nodes']),wells=len(model['wells']),completions=len(model['completions']),
                scores=counts,iterations=hist['iterations'],history_wall_seconds=hist['seconds'],forecast_wall_seconds=timing,
                total_wall_seconds=perf_counter()-t0,
                max_balance=float(max(x['max_component_balance'] for x in all_metrics)),
                max_saturation_closure=float(max(x['max_saturation_closure'] for x in all_metrics)),
                regressor_rank=sensitivity['regressor_rank'],
                response_singular_values=sensitivity['singular_values'].tolist(),
                failed_attempts=sum(e['failures'] for e in hist['iterations'])+sum(sum(bool(a['reason']) for a in v['attempts']) for v in pred['runs'].values()),
                criterion_history_improves=counts['history']['posterior']['mean_model_nrmse']<.8*counts['history']['prior']['mean_model_nrmse'],
                criterion_forecast_improves=counts['prediction']['posterior']['mean_model_nrmse']<counts['prediction']['prior']['mean_model_nrmse'])
    dump(target/'summary.json',result)
    print(key,'history',counts['history']['prior']['mean_model_nrmse'],counts['history']['posterior']['mean_model_nrmse'],
          'prediction',counts['prediction']['prior']['mean_model_nrmse'],counts['prediction']['posterior']['mean_model_nrmse'],
          'elapsed',result['total_wall_seconds'],flush=True)
    return result


def run(key,target,workers):
    t0=perf_counter(); target.mkdir(parents=True,exist_ok=True)
    net,base,plan,groups,truth,cutoff,member_count,pressures=fixture(key)
    validate(net)
    options={'dt':1. if key=='C03' else .5,'min_dt':1e-5,'max_newton':28,'tol':2e-10}
    space=Parameterization(net,groups)
    for name,value in [('network',net),('parameters',base),('schedule',plan),('groups',groups),('config',dict(case=key,history_end=cutoff,ensemble=member_count,
            seed=1110+int(key[-1]),observation_seed=3310+int(key[-1]),alphas=[4.,4.,4.,4.],workers=workers,options=options,
            pressure_nodes=pressures)),('synthetic_truth_multipliers',dict(zip(space.names,truth)))]:
        dump(target/f'{name}.json',value)
    observations,answer=synthetic(net,base,plan,space,truth,cutoff,pressures,options,3310+int(key[-1]))
    raw(target/'truth_forward.npz',answer)
    write_observations(target/'observations.csv',observations)
    archived_historical=[deepcopy(row) for row in observations if row['day']<=cutoff]
    write_observations(target/'history_only_input.csv',archived_historical)
    write_observations(target/'withheld_input.csv',[row for row in observations if row['day']>cutoff])
    print(key,'truth succeeded; history updates starting',flush=True)
    hist=history_match(net,base,plan,archived_historical,groups,history_end=cutoff,options=options,workers=workers,
                       members=member_count,seed=1110+int(key[-1]))
    dump(target/'history_attempts.json',[dict(iteration=v['iteration'],failed=v['failed'],attempts=v['attempts']) for v in hist['stages']])
    dump(target/'history_iterations.json',hist['iterations'])
    if hist['status']!='success':
        raise RuntimeError(f'{key} history has unrecovered members')
    np.savez_compressed(target/'frozen_ensemble_before_forecast.npz',prior=hist['prior'],posterior=hist['posterior'])
    print(key,'history complete; forecast validation starting',flush=True)
    pred=forecast(net,base,plan,observations,groups,hist['prior'],hist['posterior'],history_end=cutoff,options=options,workers=workers)
    dump(target/'forecast_attempts.json',{s:dict(failed=v['failed'],attempts=v['attempts']) for s,v in pred['runs'].items()})
    dump(target/'forecast_schedule_with_reporting.json',pred['plan'])
    if pred['status']!='success':
        raise RuntimeError(f'{key} prediction has unrecovered members')
    return summarize(target,key,net,base,plan,groups,truth,cutoff,member_count,options,observations,hist,pred,t0)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--case',choices=['C01','C02','C03','all'],default='all')
    parser.add_argument('--output',type=Path,default=OUT)
    parser.add_argument('--workers',type=int,default=6)
    args=parser.parse_args()
    if hashlib.sha256(FROZEN.read_bytes()).hexdigest()!=HASH:
        raise RuntimeError('frozen seismic network digest differs from approved A-R1 network')
    for key in ('C01','C02','C03') if args.case=='all' else [args.case]:
        run(key,args.output/key,args.workers)
