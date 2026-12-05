"""History calibration and separate, frozen-parameter forecast evaluation."""
from time import perf_counter
import numpy as np
from threadpoolctl import threadpool_limits

from .parameterization import Parameterization
from .observations import prepare, schedule_for
from .esmda import inflation,step
from .ensemble import evaluate
from .diagnostics import normalized_ensemble
from .sensitivity import summarize


def _batch(forward):
    if forward is not None:
        return forward
    from nodsim_solver import simulate_batch
    return simulate_batch


def history_match(model, parameters, schedule, observations, groups, *, history_end, options=None,
                  members=40, alphas=(4.,4.,4.,4.), seed=2026, workers=1, forward_batch=None):
    """Use only historical observations in all analysis updates. Forecast is a separate call."""
    time=perf_counter()
    if not 0.<history_end<schedule['end_day']:
        raise ValueError('history_end must be within the requested schedule')
    inflation_factors=inflation(alphas)
    historical_input=schedule_for(schedule,history_end,[])
    if isinstance(observations,(str,bytes)) or hasattr(observations,'read_text'):
        import csv
        with open(observations,encoding='utf-8-sig',newline='') as stream:
            observations=list(csv.DictReader(stream))
    source=[row for row in observations if float(row['day'])<=history_end]
    rows,audit=prepare(source,model,historical_input,history_end)
    if not rows:
        raise ValueError('no independent history observations')
    forward=_batch(forward_batch); opts=options or {}
    history=schedule_for(historical_input,history_end,rows)
    space=Parameterization(model,groups)
    data=np.array([r['value'] for r in rows]); sigma=np.array([r['sigma'] for r in rows])
    rng=np.random.default_rng(seed)
    pending=space.draw(members,rng)
    fallback=np.zeros_like(pending)
    stages=[]; diagnostics=[]; posterior=None
    for k in range(len(inflation_factors)+1):
        verified=evaluate(model,parameters,space,pending,history,rows,opts,workers,forward,fallback=fallback)
        verified['iteration']=k
        good=not verified['failed']
        entry=dict(iteration=k,forward_seconds=verified['seconds'],failures=sum(bool(a['reason']) for a in verified['attempts']),
                   unrecovered=len(verified['failed']))
        if good:
            vals=verified['responses']
            current=verified['members']
            entry.update(normalized_ensemble(vals,data,sigma))
            entry['bounds_fraction']=float(np.mean(np.isclose(current,space.bounds[0],rtol=0.,atol=1e-12)|np.isclose(current,space.bounds[1],rtol=0.,atol=1e-12)))
        diagnostics.append(entry)
        # Preserve member ordering, responses and failure audit for each pass.
        verified.pop('results')
        stages.append(verified)
        if not good:
            break
        if k==len(inflation_factors):
            posterior=current
            break
        fallback=current
        with threadpool_limits(limits=1,user_api='blas'):
            proposal=step(current,vals,data,sigma,inflation_factors[k],rng.normal(size=vals.shape))
        pending=np.clip(proposal,*space.bounds)
    result=dict(status='success' if posterior is not None else 'failed',rows=rows,audit=audit,stages=stages,
                iterations=diagnostics,seconds=perf_counter()-time,history_end=history_end)
    if posterior is not None:
        result.update(prior=stages[0]['members'],posterior=posterior,
            sensitivity=summarize(stages[0]['members'],stages[0]['responses'],sigma))
    return result


def forecast(model,parameters,schedule,observations,groups,prior,posterior,*,history_end,options=None,workers=1,forward_batch=None):
    """Evaluate unchanged ensemble members against explicitly withheld observations."""
    rows,audit=prepare(observations,model,schedule,history_end)
    if not any(r['period']=='prediction' for r in rows):
        raise ValueError('no independent prediction observations')
    space=Parameterization(model,groups)
    plan=schedule_for(schedule,schedule['end_day'],rows)
    forward=_batch(forward_batch)
    runs={label:evaluate(model,parameters,space,member,plan,rows,options or {},workers,forward)
          for label,member in [('prior',prior),('posterior',posterior)]}
    return dict(rows=rows,audit=audit,plan=plan,runs=runs,status='failed' if any(r['failed'] for r in runs.values()) else 'success')
