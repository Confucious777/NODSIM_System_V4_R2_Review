"""Register a research comparison against a successful engineering job."""

import argparse
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np

from core.io import read_json, sha256
from server.scenario_view import production_series
from server.store import DEFAULT_STATE, Store, safe_relative


def register(store, model_id, job_id, history, results):
    model = store.obj(model_id,'models')
    plan = read_json(results/'forecast_comparison.json')
    if not model.get('engineering_forward') or plan['scope'] != 'research_forecast_from_engineering_prior':
        raise ValueError('Specify a field engineering model and its verified research forecast')
    with store.db() as connection:
        job = connection.execute('SELECT project_id,model_id,status FROM jobs WHERE id=?',(job_id,)).fetchone()
    if not job or tuple(job) != (model['project_id'],model_id,'succeeded'):
        raise ValueError('Base job is not published for the selected engineering model')
    published = safe_relative(store.base / 'runs',job_id + '/published')
    if read_json(history/'network.json') != read_json(published/'solver_network.json'):
        raise ValueError('Forecast network and published job network differ')
    for filename in ('parameters_input.json','schedule_input.json'):
        if read_json(history/filename) != read_json(published/filename):
            raise ValueError('Forecast history inputs differ from the published job')
    network = read_json(published/'solver_network.json')
    axes = read_json(published/'solver_axes.json')
    if axes['network_sha256'] != sha256(published/'solver_network.json') or axes['phases'] != ['water','oil','gas']:
        raise ValueError('Forecast archive does not match the published network and phase axes')
    if sha256(history/'history_restart.npz') != plan['checkpoint_sha256']:
        raise ValueError('Forecast report and archived restart differ')
    state_keys = ('pressure', 'saturation', 'component_concentration', 'cumulative_net')
    with np.load(history/'baseline_forward.npz',allow_pickle=False) as baseline, \
         np.load(published/'baseline_forward.npz',allow_pickle=False) as persisted:
        held = {field: persisted[field][-1] for field in ('day', *state_keys)}
        for field, value in held.items():
            np.testing.assert_array_equal(baseline[field][-1], value, err_msg=field)
    if held['day'] != plan['history_end_day']:
        raise ValueError('Forecast origin and published history cutoff differ')
    series = []
    for number, trial in enumerate(plan['trials'], 1):
        source = results/f'scenario_{number:02}.npz'
        with np.load(source, allow_pickle=False) as data:
            day = data['day']
            rates = data['well_rate']
            metrics = production_series(day, rates)
            if day[0] != held['day'] or rates.shape[1] != len(axes['well_names']):
                raise ValueError('Scenario time or well axis differs from the published history')
            for field in state_keys:
                np.testing.assert_array_equal(data[field][0], held[field], err_msg=field)
            pressure, weights = data['pressure'], data['pv']
            shape = (len(day), len(network['nodes']))
            if (pressure.shape != shape or weights.shape != shape or not np.isfinite(pressure).all()
                    or not np.isfinite(weights).all() or (weights < 0).any() or (weights.sum(axis=1) <= 0).any()):
                raise ValueError('Scenario pressure or pore-volume axis is invalid')
            mean = np.sum(pressure*weights, axis=1)/np.sum(weights, axis=1)
            np.testing.assert_allclose([metrics['oil_sm3'][-1], metrics['water_injected_sm3'][-1]],
                                       [trial['produced_sm3']['oil'], trial['injected_sm3']['water']], rtol=1e-12, atol=1e-12)
            series.append({'name': trial['name'], 'days': (day-day[0]).tolist(), **metrics,
                           'mean_pressure_MPa': mean.tolist(), 'source': {'file': source.name, 'sha256': sha256(source)}})
    payload = {**plan,'model_id':model_id,'job_id':job_id,'restart_job_id':job_id,'relative_days':True,
               'network_sha256':axes['network_sha256'],'series':series,
               'history_diagnostics':read_json(results/'history_diagnostics.json')}
    target = store.base / 'field-research' / model_id / 'summary.json'
    target.parent.mkdir(parents=True,exist_ok=True)
    with NamedTemporaryFile(dir=target.parent,delete=False) as file:
        file.write(json.dumps(payload,ensure_ascii=False,allow_nan=False).encode('utf-8'))
    Path(file.name).replace(target)
    return target


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('model');parser.add_argument('job');parser.add_argument('history',type=Path);parser.add_argument('results',type=Path)
    parser.add_argument('--workspace',type=Path,default=DEFAULT_STATE)
    args=parser.parse_args()
    print(register(Store(args.workspace),args.model,args.job,args.history,args.results))
