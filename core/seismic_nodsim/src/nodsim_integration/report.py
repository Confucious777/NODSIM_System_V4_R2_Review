"""Write the accepted synthetic or field forecast evidence in original units."""
from pathlib import Path
import numpy as np
import pandas as pd
from nodsim_core.network import load
from nodsim_solver import simulate
from nodsim_history.uncertainty import bands
from nodsim_history.diagnostics import normalized_ensemble, per_series
from .pipeline import raw,write


def export_forecast(output,network,base,options,cutoff,forecast,history,*,scope):
    plan=forecast['plan']; rows=forecast['rows']
    for key,net in [('prior',network),('posterior',load(output/'posterior_network.json'))]:
        result=simulate(net,base,plan,options)
        write(output/f'{key}_point.json',{key_:result[key_] for key_ in ('status','reason','metrics','well_names','completion_ids','attempts') if key_ in result})
        if result['status']!='success': raise ValueError(f'{key} point simulation failed: {result["reason"]}')
        raw(output/f'{key}_point.npz',result)
    observed=np.array([r['value'] for r in rows]); sigma=np.array([r['sigma'] for r in rows]); detail={}
    audit={'scope':scope,'history_end':cutoff,'end_day':plan['end_day'],'prediction':{},'history':{}}
    write(output/'forecast_plan.json',plan)
    for label,actual in forecast['runs'].items():
        responses=actual['responses']
        detail[label]=bands(responses)
        audit[label]={'maximum_component_balance':max(r['metrics']['max_component_balance'] for r in actual['results']),
                      'maximum_saturation_closure':max(r['metrics']['max_saturation_closure'] for r in actual['results']),
                      'seconds':actual['seconds'], 'failed_attempts':sum(bool(a['reason']) for a in actual['attempts'])}
        for period in ('history','prediction'):
            mask=np.array([r['period']==period for r in rows]); result=normalized_ensemble(responses[:,mask],observed[mask],sigma[mask])
            lower=detail[label]['p05'][mask]; upper=detail[label]['p95'][mask]
            result.update(count=int(mask.sum()),coverage_p05_p95=float(np.mean((observed[mask]>=lower)&(observed[mask]<=upper))))
            audit[period][label]=result
    pd.DataFrame([r|{f'{label}_{k}':value[i] for label,statistics in detail.items() for k,value in statistics.items()}
                  for i,r in enumerate(rows)]).to_csv(output/'responses.csv',index=False,encoding='utf-8-sig')
    pd.DataFrame(per_series(rows,detail['prior']['mean'],detail['posterior']['mean'])).to_csv(output/'per_well_error.csv',index=False,encoding='utf-8-sig')
    pd.DataFrame(forecast['audit']).to_csv(output/'observations_audit.csv',index=False,encoding='utf-8-sig')
    np.savez_compressed(output/'ensemble_responses.npz',**{k:v['responses'] for k,v in forecast['runs'].items()})
    write(output/'forecast_summary.json',audit)
    if scope=='synthetic':
        if not (audit['history']['posterior']['mean_model_nrmse']<audit['history']['prior']['mean_model_nrmse'] and
                audit['prediction']['posterior']['mean_model_nrmse']<audit['prediction']['prior']['mean_model_nrmse']):
            raise ValueError('synthetic integration misfit did not improve in both periods')
