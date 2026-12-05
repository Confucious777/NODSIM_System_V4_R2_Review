"""Recompute field connection throughput from the published time, rate and edge arrays."""

import argparse
import hashlib
import json
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from urllib.request import build_opener, ProxyHandler

import numpy as np

PHASES = ('water', 'oil', 'gas')
MECHANISMS = {'main': 'Tflow', 'exchange': 'Tex'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--base', default='http://127.0.0.1:8894')
    parser.add_argument('--job', default='job-78825d56e3b749ce')
    args = parser.parse_args()
    endpoint = urlsplit(args.base)
    if endpoint.scheme != 'http' or endpoint.hostname != '127.0.0.1' or endpoint.path not in ('', '/'):
        parser.error('Pass a local validation instance')
    base = args.base.rstrip('/') + '/api/v1'
    client = build_opener(ProxyHandler({}))

    def get(resource, **params):
        query = urlencode({'project_id': 'yingmai', **params})
        with client.open(base + resource + '?' + query, timeout=30) as response:
            return json.load(response)

    health = get('/health')
    root = Path(__file__).resolve().parents[1]
    assert Path(health['project_root']).resolve() == root
    workspace = Path(health['workspace']).resolve(strict=True)
    run = '/jobs/' + args.job
    job = get(run)
    assert job['project_id'] == 'yingmai' and job['status'] == 'succeeded' and job['engine_id'] == 'seismic_nodsim.tn_forward'
    records = {row['role']: row for row in get(run + '/artifacts')['items']}
    published = (workspace / 'runs' / job['id'] / 'published').resolve(strict=True)
    assert published.is_relative_to(workspace)
    sources = {}
    paths = {}
    for key in ('solver_arrays', 'solver_network', 'solver_axes'):
        recorded = records[key]
        assert recorded['job_id'] == job['id'] and recorded['model_id'] == job['model_id'] and recorded['project_id'] == 'yingmai'
        source = (published / recorded['relative_path']).resolve(strict=True)
        assert source.is_relative_to(published) and source.stat().st_size == recorded['size_bytes']
        with source.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        assert digest == recorded['sha256']
        paths[key] = source
        sources[key] = dict(file=source.name, sha256=digest)
    axes = json.loads(paths['solver_axes'].read_text(encoding='utf-8-sig'))
    network = json.loads(paths['solver_network'].read_text(encoding='utf-8-sig'))
    exported = get(run + '/view', scientific='engineering_history')
    assert exported['array_source'] == sources['solver_arrays']['file']
    assert exported['job_id'] == job['id'] and exported['model_id'] == job['model_id']
    assert exported['unit'] == 'sm³' and exported['volume_reference'] == 'surface'
    assert exported['network_sha256'] == axes['network_sha256'] == sources['solver_network']['sha256']
    assert tuple(axes['phases']) == PHASES
    graph = get('/models/' + job['model_id'] + '/scientific')
    assert graph['model']['artifact_bindings']['network']['sha256'] == axes['network_sha256']
    by_pair = {(edge['a'], edge['b']): edge for edge in network['links']}
    assert len(by_pair) == len(network['links'])
    with np.load(paths['solver_arrays'], allow_pickle=False) as archive:
        days = archive['day']
        dt = np.diff(days)
        assert len(days) > 1 and np.isfinite(days).all() and (dt > 0).all()
        assert (exported['first_day'], exported['final_day']) == (days[0], days[-1])
        np.testing.assert_array_equal(archive['edge_index'], axes['edge_endpoints'])
        ordered = [tuple(map(int, row)) for row in archive['edge_index']]
        assert len(set(ordered)) == len(ordered) and set(ordered) == set(by_pair)
        assert [(row['a'], row['b']) for row in exported['edge_throughput']] == ordered
        exchange = archive['exchange_phase_rate'][1:]
        main = archive['edge_phase_rate'][1:] - exchange
        checks = {}
        for name, rates in (('main', main), ('exchange', exchange)):
            assert rates.shape == (len(dt), len(ordered), len(PHASES)) and np.isfinite(rates).all()
            expected = np.sum(np.abs(rates) * dt.reshape(-1, 1, 1), axis=0)
            received = np.array([[row[f'{name}_total_abs_{phase}_sm3'] for phase in PHASES]
                                 for row in exported['edge_throughput']])
            np.testing.assert_allclose(received, expected, rtol=1e-12, atol=1e-9)
            key = MECHANISMS[name]
            kind = 'flow' if name == 'main' else 'exchange'
            checked = 0
            for a, b in ordered:
                value = by_pair[a, b][key]
                if value > 0:
                    obj = graph['objects'][f'{kind}:{a}:{b}']
                    assert obj[key] == value and obj['units'] == 'm3/(day*MPa)' and obj['type'] == kind
                    checked += 1
            checks[name] = dict(statistics=int(expected.size), parameter=key, graph_edges=checked,
                                max_absolute_difference=float(np.abs(expected-received).max()))
    output = dict(passed=True, model=job['model_id'], task=job['id'], sources=sources,
                  first_day=exported['first_day'], final_day=exported['final_day'], increments=len(dt),
                  edge_axis=len(ordered), volume_reference=exported['volume_reference'], checks=checks)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(json.dumps(output, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    print(f'{len(ordered)} edge IDs, {len(dt)} time increments, {sum(row["statistics"] for row in checks.values())} independent phase totals')


if __name__ == '__main__':
    main()
