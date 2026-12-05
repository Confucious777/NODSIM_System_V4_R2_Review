"""Calibrate from a case directory containing network, parameters, schedule, groups and observations."""
import argparse
import json
from pathlib import Path
import numpy as np
from . import history_match, forecast
from .parameterization import Parameterization
from .diagnostics import normalized_ensemble


def load(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def write(path, data):
    path.write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf8')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('case',type=Path)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--workers',type=int)
    parser.add_argument('--evaluate-withheld',action='store_true')
    args=parser.parse_args()
    root=args.case
    network,base,schedule,groups,config=[load(root/f'{x}.json') for x in ('network','parameters','schedule','groups','config')]
    options=config.get('options',{})
    cutoff=config['history_end']
    workers=args.workers if args.workers is not None else config.get('workers',1)
    args.output.mkdir(parents=True,exist_ok=False)
    history=root/'history_only_input.csv'
    data=history if history.is_file() else root/'observations.csv'
    result=history_match(network,base,schedule,data,groups,history_end=cutoff,options=options,
                         members=config.get('ensemble',40),alphas=config.get('alphas',[4.]*4),
                         seed=config.get('seed',2026),workers=workers)
    write(args.output/'history_audit.json',{'status':result['status'],'iterations':result['iterations'],
        'accepted_observations':result['rows'],'observation_audit':result['audit'],
        'stages':[{'iteration':s['iteration'],'failed':s['failed'],'attempts':s['attempts']} for s in result['stages']]})
    if result['status']!='success':
        return 1
    np.savez_compressed(args.output/'frozen_ensemble_before_forecast.npz',prior=result['prior'],posterior=result['posterior'])
    write(args.output/'posterior_network.json',Parameterization(network,groups).posterior_network(result['posterior'].mean(0)))
    print('history',result['iterations'][-1]['mean_model_nrmse'])
    if args.evaluate_withheld:
        predicted=forecast(network,base,schedule,root/'observations.csv',groups,result['prior'],result['posterior'],
                           history_end=cutoff,options=options,workers=workers)
        write(args.output/'forecast_audit.json',{'status':predicted['status'],'rows':predicted['rows'],
              'attempts':{k:v['attempts'] for k,v in predicted['runs'].items()}})
        if predicted['status']!='success':
            return 1
        select=np.array([r['period']=='prediction' for r in predicted['rows']])
        observed=np.array([r['value'] for r in predicted['rows']])[select]
        sigma=np.array([r['sigma'] for r in predicted['rows']])[select]
        write(args.output/'forecast_metrics.json',{k:normalized_ensemble(v['responses'][:,select],observed,sigma)
                                                  for k,v in predicted['runs'].items()})
        np.savez_compressed(args.output/'forecast_responses.npz',**{k:v['responses'] for k,v in predicted['runs'].items()})
    return 0


if __name__=='__main__':
    raise SystemExit(main())
