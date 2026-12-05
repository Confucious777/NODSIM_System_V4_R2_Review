"""Public forward, restart and independent ensemble interface."""
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import perf_counter

import numpy as np
from threadpoolctl import threadpool_limits

from nodsim_core.network import validate
from .engine import Engine, Nonconvergence
from .tracer import advance

OPTIONS = dict(dt=.5, min_dt=1e-5, tol=2e-10, max_newton=22,
               backend='auto', checkpoint=None, checkpoint_final_only=False, restart=None, stop_day=None, n2_tracer=False)
MODE = np.array(['shut','bhp','rate','bhp_limit','rate_zero'])
FLOW_FIELDS = ('edge_phase_rate','edge_reservoir_rate','edge_component_rate','completion_rate',
               'completion_phase_rate','completion_reservoir_rate','well_rate','well_bhp','well_mode')


def contents(value):
    if isinstance(value,(str,Path)):
        return json.loads(Path(value).read_text(encoding='utf-8-sig'))
    return value



def parameter_inputs(source):
    """Resolve embedded dictionaries or per-section JSON references."""
    data = contents(source)
    if not isinstance(data,dict):
        raise ValueError('parameters must be an object')
    base = Path(source).parent if isinstance(source,(str,Path)) else Path.cwd()
    result = dict(data)
    for key in ('physics','initial'):
        value = result.get(key)
        if isinstance(value,(str,Path)):
            result[key] = contents(base/value)
    return result


def _json_default(obj):
    if isinstance(obj,np.ndarray):
        return obj.tolist()
    if isinstance(obj,np.generic):
        return obj.item()
    raise TypeError(type(obj).__name__)


def _save(path, **values):
    path = Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    with NamedTemporaryFile(dir=path.parent,suffix='.npz',delete=False) as handle:
        name = Path(handle.name)
        np.savez_compressed(handle,**values)
    try:
        name.replace(path)
    finally:
        name.unlink(missing_ok=True)


def _run(model, parameters, schedule, options):
    start_clock = perf_counter()
    summary = validate(model)
    settings = OPTIONS | (options or {})
    if set(settings)-set(OPTIONS):
        raise ValueError('unknown options field')
    dt, minimum, tol = (float(settings[k]) for k in ('dt','min_dt','tol'))
    if (not np.isfinite([dt,minimum,tol]).all() or not (0 < minimum <= dt and 0 < tol < 1)
            or type(settings['max_newton']) is not int or settings['max_newton'] < 1):
        raise ValueError('invalid timestep or Newton options')
    if set(schedule) - {'events','end_day','provenance'}:
        raise ValueError('unknown schedule field')
    end = float(schedule['end_day'])
    events = schedule['events']
    starts = np.array([event['day'] for event in events],float)
    if not len(starts) or starts[0] != 0. or not np.isfinite(np.r_[starts,end]).all() or np.any(np.diff(starts)<=0) or end<=starts[-1]:
        raise ValueError('schedule requires ordered event days starting at 0 and a later end_day')
    backend = settings['backend']
    if backend=='auto':
        backend = 'cpu_dense' if summary['nodes']<=120 else 'cpu_sparse'
    tracer_on = settings['n2_tracer']
    final_only = settings['checkpoint_final_only']
    if type(final_only) is not bool:
        raise ValueError('checkpoint_final_only must be a boolean')
    if type(tracer_on) is not bool:
        raise ValueError('n2_tracer must be a boolean')
    controls_signature = [dt, minimum, tol, settings['max_newton'], backend, tracer_on]

    def fingerprint(plan):
        identity = [model, parameters, plan, *controls_signature]
        return sha256(json.dumps(identity, default=_json_default, sort_keys=True, allow_nan=False).encode()).hexdigest()

    def prefix_fingerprint(cutoff):
        return fingerprint({'end_day': cutoff, 'events': [e for e in events if float(e['day']) < cutoff]})

    engine = Engine(model,parameters,backend)
    controls, tracer_inputs = [], []
    for event in events:
        requested = {name:dict(control) for name,control in event['wells'].items()}
        fractions = {name:float(control.pop('n2_fraction',0.)) for name,control in requested.items()}
        if any(not 0.<=f<=1. or (f and (not tracer_on or not requested[w]['mode'].startswith('inject_gas')))
               for w,f in fractions.items()):
            raise ValueError('n2_fraction requires enabled tracer and gas injection')
        tracer_inputs.append(np.array([fractions[perf['well']] for perf in engine.perfs]))
        controls.append(engine.controls({'wells':requested}))
    if not engine.admissible(engine.x):
        raise ValueError('inadmissible initial state')
    initial = engine.stock(engine.x).sum(0)
    day = 0.
    supplied = np.zeros(3)
    throughput = np.zeros(3)
    transfer_peak = np.zeros(3)
    peak_sat = 0.
    step_size = dt
    marker = np.zeros(len(engine.x))
    fraction = marker.copy()
    tracer_net = tracer_peak = 0.
    if settings['restart'] is not None:
        with np.load(settings['restart'],allow_pickle=False) as state:
            saved_day = float(state['day'])
            mode = int(state['signature_version']) if 'signature_version' in state else 1
            if mode not in (1, 2):
                raise ValueError('Unknown checkpoint signature version')
            signature = prefix_fingerprint(saved_day) if mode == 2 else fingerprint(schedule)
            if str(state['signature']) != signature:
                raise ValueError('checkpoint fingerprint mismatch')
            engine.x = state['x']
            day,step_size,peak_sat = (float(state[k]) for k in ('day','step_size','peak_sat'))
            supplied,throughput,transfer_peak = (state[k] for k in ('supplied','throughput','transfer_peak'))
            marker,fraction = state['n2_inventory'],state['n2_fraction']
            tracer_net,tracer_peak = float(state['n2_net']),float(state['n2_peak'])
        if not engine.admissible(engine.x):
            raise ValueError('invalid checkpoint state')
    stop = end if settings['stop_day'] is None else float(settings['stop_day'])
    if not day < stop <= end:
        raise ValueError('stop_day must be after the initial or restart day and no later than end_day')
    if stop < end and abs(stop/dt-round(stop/dt))>1e-9 and not np.any(abs(starts-stop)<1e-10):
        raise ValueError('stop_day must coincide with the reporting grid or a schedule event')
    rows, attempts = [],[]
    status, reason = 'success', None

    def save():
        if settings['checkpoint'] is not None and (not final_only or day >= stop-1e-11):
            _save(settings['checkpoint'],signature=prefix_fingerprint(day),signature_version=2,
                  x=engine.x,day=day,step_size=step_size,
                  supplied=supplied,throughput=throughput,transfer_peak=transfer_peak,peak_sat=peak_sat,
                  n2_inventory=marker,n2_fraction=fraction,n2_net=tracer_net,n2_peak=tracer_peak)

    def row(pr, flow, h, iterations, residual, event_index, initial_row=False):
        nonlocal transfer_peak, peak_sat
        stock = engine.stock(engine.x).sum(0)
        balance = stock-initial-supplied
        denom = np.maximum(1.,np.maximum(abs(initial),throughput))
        relative = abs(balance)/denom
        transfer_peak = np.maximum(transfer_peak,relative)
        saturation_closure = float(np.max(abs(pr[:,:3].sum(1)-1.)))
        phase_rebuilt = np.column_stack((pr[:,0]*pr[:,6],pr[:,1]*pr[:,7]+pr[:,13]*pr[:,2]*pr[:,8],
                                        pr[:,2]*pr[:,8]+pr[:,12]*pr[:,1]*pr[:,7]))
        flash_error = float(np.max(abs(phase_rebuilt-engine.x[:,1:])) )
        peak_sat = max(peak_sat,saturation_closure)
        tex_fraction = np.divide(engine.tex,engine.t,out=np.zeros_like(engine.t),where=engine.t>0.)
        rows.append(dict(zip(FLOW_FIELDS,(*flow[1:9],MODE[flow[9]]))) |
                    dict(day=day,dt=h,iterations=iterations,local_residual=residual,
                         event_index=event_index,initial_snapshot=initial_row,pressure=engine.x[:,0].copy(),
                         saturation=pr[:,:3].copy(),rs=pr[:,12].copy(),rv=pr[:,13].copy(),
                         component_concentration=engine.x[:,1:].copy(), inventory=stock,pv=engine.volume(engine.x),
                         cumulative_net=supplied.copy(),cumulative_throughput=throughput.copy(),
                         absolute_balance=balance,relative_balance=relative,saturation_closure=saturation_closure,
                         flash_reconstruction_error=flash_error,
                         exchange_phase_rate=flow[1]*tex_fraction[:,None],
                         exchange_component_rate=flow[3]*tex_fraction[:,None]))
        if tracer_on:
            rows[-1].update(n2_inventory=marker.copy(), n2_fraction=fraction.copy(),
                            n2_cumulative_net=tracer_net,n2_absolute_balance=float(marker.sum()-tracer_net))

    index = int(np.searchsorted(starts,day,side='right')-1)
    pr = engine.props(engine.x)
    row(pr,engine.flux(pr,controls[index]),0.,0,0.,index,True)
    while day < stop-1e-11:
        index = int(np.searchsorted(starts,day+2e-12,side='right')-1)
        next_event = starts[index+1] if index+1<len(starts) else end
        report_day = min(stop,next_event,(int(np.floor(day/dt+1e-10))+1)*dt)
        h = min(step_size,report_day-day)
        history = []
        try:
            previous_x = engine.x
            iterations,pr,flow,norm = engine.step(h,controls[index],settings,history)
            if tracer_on:
                marker,fraction,net_delta = advance(engine,marker,pr,flow,h,tracer_inputs[index])
                tracer_net += net_delta
                tracer_peak = max(tracer_peak,abs(marker.sum()-tracer_net)/max(1.,abs(tracer_net)))
        except Nonconvergence as error:
            engine.x = previous_x
            attempts.append(dict(start_day=day,dt=h,accepted=False,reason=str(error),newton=history))
            if .5*h < minimum:
                status,reason = 'failed',f'day {day:.9g}: {error}'
                break
            step_size = .5*h
            continue
        attempts.append(dict(start_day=day,dt=h,accepted=True,newton=history))
        day = report_day if abs(day+h-report_day)<1e-11 else day+h
        supplied += h*flow[7].sum(0)
        throughput += h*np.abs(flow[4]).sum(0)
        row(pr,flow,h,iterations,norm,index)
        step_size = min(dt, h*(1.7 if iterations<=6 else 1.)) if day < report_day-1e-11 else min(dt,max(h,step_size)*(1.7 if iterations<=6 else 1.))
        save()
    output = {key:np.asarray([r[key] for r in rows]) for key in rows[0]}
    output.update(status=status,reason=reason,backend=backend,well_names=model['wells'],
                  completion_ids=[p['id'] for p in engine.perfs], completion_wells=[p['well'] for p in engine.perfs],
                  completion_nodes=engine.hosts, edge_index=np.column_stack((engine.a,engine.b)),
                  initial_inventory=initial,attempts=attempts,
                  metrics=dict(max_component_balance=float(transfer_peak.max()),
                    component_balance_peak=transfer_peak.tolist(),max_saturation_closure=peak_sat,
                    max_flash_reconstruction_error=float(output['flash_reconstruction_error'].max()),
                    minimum_saturation=float(output['saturation'].min()),maximum_saturation=float(output['saturation'].max()),
                    accepted_steps=len(rows)-1,rejected_steps=sum(not a['accepted'] for a in attempts),
                    elapsed_seconds=perf_counter()-start_clock,final_day=day))
    if tracer_on:
        output['metrics']['n2_balance_peak'] = float(tracer_peak)
    return output


def simulate(model, parameters, schedule, options=None):
    """Accept protocol dictionaries or UTF-8 JSON files. Return status and raw accepted states."""
    try:
        with threadpool_limits(limits=1,user_api='blas'):
            return _run(contents(model),parameter_inputs(parameters),contents(schedule),contents(options))
    except (ValueError,TypeError,KeyError,AttributeError,IndexError,OSError,FloatingPointError,OverflowError) as error:
        return dict(status='failed',reason=f'{type(error).__name__}: {error}')


def _run_member(item):
    return simulate(*item)


def simulate_batch(model, parameter_ensemble, schedule, options=None, *, workers=1):
    """Return one result per ensemble member in input order. Each worker uses one BLAS thread."""
    items = [(model,member,schedule,options) for member in parameter_ensemble]
    if type(workers) is not int or workers<1:
        raise ValueError('workers must be a positive integer')
    if contents(options) and any(contents(options).get(k) is not None for k in ('checkpoint','restart')):
        raise ValueError('batch members require independent checkpoint paths via individual simulate calls')
    if workers == 1:
        return [_run_member(item) for item in items]
    with ProcessPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(_run_member,items))


def well_at(result, well_name, day):
    """Read an exact saved time. Rates are backward-Euler endpoint rates, with t=0 an instantaneous snapshot."""
    indices = np.flatnonzero(np.isclose(result['day'],day,atol=1e-10,rtol=0.))
    if not len(indices):
        raise ValueError('requested day is not an accepted saved time')
    i = int(indices[0])
    w = result['well_names'].index(well_name)
    return dict(day=float(result['day'][i]),component_rate=result['well_rate'][i,w].copy(),
                bhp=float(result['well_bhp'][i,w]),mode=str(result['well_mode'][i,w]))
