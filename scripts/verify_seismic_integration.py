"""Submit and compare the five pinned Seismic-NODSIM V2 cases on loopback."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import time
from urllib.error import HTTPError
from urllib.request import build_opener, ProxyHandler, Request

import numpy as np
from nodsim_core.network import load
from nodsim_solver import simulate

ROOT = Path(__file__).resolve().parents[1]
KERNEL = ROOT / 'core/seismic_nodsim'
CASES = {
    'load48': ('graph_inspect', 'real_index'),
    'builder48': ('build_network', 'real_index'),
    'blackoil60': ('simulate', 'synthetic'),
    'history96': ('history_match', 'synthetic'),
    'predict96': ('simulate', 'synthetic'),
}
ARRAYS = ('pressure', 'saturation', 'well_rate', 'completion_rate', 'inventory',
          'cumulative_net', 'absolute_balance', 'relative_balance', 'saturation_closure')
CLIENT = build_opener(ProxyHandler({}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8831)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    base = f'http://127.0.0.1:{args.port}'

    def get(path, data=None):
        if not path.startswith('/api/v1/'):
            raise ValueError(f'Unexpected endpoint {path}')
        payload = None if data is None else json.dumps(data).encode()
        with CLIENT.open(Request(base + path, data=payload, headers={'Content-Type': 'application/json'}), timeout=30) as reply:
            return reply.read()

    def call(path, data=None):
        return json.loads(get('/api/v1/' + path, data))

    capabilities = {r['engine_id']: r for r in call('capabilities')['items']}
    ids = {}
    for key, (operation, kind) in CASES.items():
        engine_id = 'seismic_nodsim.' + key
        cap = capabilities[engine_id]
        assert cap['version'] == '2.0.0' and cap['availability'] == 'runnable_verified', cap
        ids[key] = call('jobs', dict(project_id='yingmai', operation=operation, engine_id=engine_id, data_kind=kind))['id']
        print(key, ids[key], flush=True)
    (args.output/'jobs.json').write_text(json.dumps(ids, indent=2), 'utf8')
    try:
        call('jobs', {'engine_id':'seismic_nodsim.blackoil60','operation':'simulate','data_kind':'field'})
    except HTTPError as error:
        assert error.code == 409, error.code
    else:
        raise AssertionError('Field gate bypassed')
    try:
        call('jobs', {'engine_id':'seismic_nodsim.blackoil60','operation':'simulate','data_kind':'synthetic', 'parameters':{'config_path':'foreign.json'}})
    except HTTPError as error:
        assert error.code == 422, error.code
    else:
        raise AssertionError('Unregistered configuration accepted')

    manifests = {}
    deadline = time.monotonic() + 300
    for case, jid in ids.items():
        while True:
            job = call('jobs/' + jid)
            if job['status'] in {'succeeded','failed','blocked','cancelled'}:
                break
            if time.monotonic() > deadline:
                raise TimeoutError(job)
            time.sleep(.8)
        assert job['status'] == 'succeeded', job
        manifest = call(f'jobs/{jid}/manifest')
        assert manifest['engine_version'] == '2.0.0', manifest
        events = call(f'jobs/{jid}/events')
        assert 'scientific_start' in json.dumps(events) and 'succeeded' in json.dumps(events), events
        files = args.output/case
        files.mkdir(exist_ok=True)
        (files/'events.json').write_text(json.dumps(events, ensure_ascii=False, indent=2), 'utf8')
        records = {r['relative_path']: r for r in manifest['artifacts']}
        for artifact in call(f'jobs/{jid}/artifacts')['items']:
            filename = artifact['relative_path']
            assert Path(filename).name == filename
            output = get(artifact['download_url'])
            assert hashlib.sha256(output).hexdigest() == records[filename]['sha256'], filename
            (files/filename).write_bytes(output)
        (files/'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), 'utf8')
        manifests[case] = manifest['metrics']
        print(case, 'succeeded with verified downloads', flush=True)

    frozen = (KERNEL/'examples/yingmai/network/network.json').read_bytes()
    for case in ('load48','builder48'):
        assert (args.output/case/'network.json').read_bytes() == frozen
    comparisons = {}
    for case, reference in (
        ('blackoil60', KERNEL/'reference_results/blackoil60/raw.npz'),
        ('predict96', KERNEL/'reference_results/history96/posterior_point.npz'),
    ):
        with np.load(args.output/case/'baseline_forward.npz', allow_pickle=False) as actual, np.load(reference, allow_pickle=False) as expected:
            for key in ARRAYS:
                np.testing.assert_array_equal(actual[key], expected[key], err_msg=f'{case}: {key}')
        comparisons[case] = list(ARRAYS)
    local = args.output/'history96'
    expected = json.loads((KERNEL/'reference_results/history96/forecast_summary.json').read_bytes())
    summary = json.loads((local/'forecast_summary.json').read_bytes())
    for period in ('history','prediction'):
        for label in ('prior','posterior'):
            for metric in ('mean_model_nrmse','coverage_p05_p95','count'):
                np.testing.assert_allclose(summary[period][label][metric], expected[period][label][metric], rtol=0, atol=1e-10)
    settings = json.loads((KERNEL/'configs/predict.json').read_bytes())['options']
    fresh = simulate(load(local/'posterior_network.json'), KERNEL/'examples/history96/parameters.json', local/'forecast_plan.json', settings)
    assert fresh['status'] == 'success', fresh.get('reason')
    with np.load(local/'posterior_point.npz', allow_pickle=False) as expected:
        for key in ARRAYS:
            np.testing.assert_array_equal(fresh[key], expected[key], err_msg=f'fresh posterior: {key}')
        selected = {key:fresh[key] for key in expected.files if key in fresh}
    np.savez_compressed(args.output/'fresh_posterior_reload.npz', **selected)
    comparisons['fresh_posterior_reload'] = list(ARRAYS)
    report = {'network_byte_identical': True, 'job_ids': ids, 'array_exact': comparisons,
              'history_scores_within_1e-10': True, 'field_gate_http': 409, 'custom_path_http': 422,
              'metrics': manifests, 'history96': summary}
    (args.output/'verified.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), 'utf8')
    print('All scientific and HTTP comparisons passed.', flush=True)


if __name__ == '__main__':
    main()
