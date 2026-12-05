"""Run frozen Solver for ensembles and account for every failed member."""
from time import perf_counter
import numpy as np
from .observations import vector


def evaluate(model, base, space, members, schedule, rows, options, workers, forward_batch, *, fallback=None):
    start=perf_counter()
    accepted=np.asarray(members,float).copy()
    n=len(members)
    results=[None]*n
    values=np.full((n,len(rows)),np.nan)
    audit=[]
    pending=list(range(n))
    # Retry the same physical member on a finer time grid before reducing its update.
    adaptive=dict(options,dt=float(options.get('dt',.5))*.5,
                  min_dt=float(options.get('min_dt',1e-5))*.25,max_newton=max(32,options.get('max_newton',22)))
    for number,fraction in enumerate((1.,1.,.5,.25,0.)):
        if not pending or (fallback is None and number>=2):
            break
        batch_options=options if number==0 else adaptive
        for i in pending:
            if number>=2:
                accepted[i]=fraction*members[i]+(1.-fraction)*fallback[i]
        parameters=[space.parameters(accepted[i],base) for i in pending]
        attempts=forward_batch(model,parameters,schedule,batch_options,workers=workers)
        if len(attempts)!=len(pending):
            raise RuntimeError('invalid forward batch member count')
        failed=[]
        for i,r in zip(pending,attempts):
            reason=None
            if r.get('status')!='success':
                reason=r.get('reason') or 'simulation failed'
            else:
                metrics=r['metrics']
                if (max(metrics['max_component_balance'],metrics['max_saturation_closure'])>1e-6
                        or abs(metrics['final_day']-schedule['end_day'])>1e-9):
                    reason='forward did not meet time or physical closure requirements'
                else:
                    try:
                        values[i]=vector(r,rows)
                    except ValueError as exc:
                        reason=str(exc)
            if reason:
                failed.append(i)
            else:
                results[i]=r
            audit.append(dict(member=i,attempt=number+1,fraction=fraction,dt=batch_options.get('dt',.5),
                              reason=reason,elapsed_seconds=r.get('metrics',{}).get('elapsed_seconds')))
        pending=failed
    return dict(members=accepted,responses=values,results=results,attempts=audit,failed=pending,
                seconds=perf_counter()-start)
