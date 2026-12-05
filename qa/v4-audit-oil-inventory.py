"""Verify the inventory endpoint and global scale against published stock inputs."""

import argparse
import csv
import hashlib
import json
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from urllib.request import build_opener, ProxyHandler

import numpy as np


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--base', default='http://127.0.0.1:8894')
    parser.add_argument('--job', default='job-78825d56e3b749ce')
    parser.add_argument('--initial-state-csv', type=Path)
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
    assert Path(health['project_root']).resolve() == Path(__file__).resolve().parents[1]
    workspace = Path(health['workspace']).resolve(strict=True)
    run = '/jobs/' + args.job
    job = get(run)
    assert job['project_id'] == 'yingmai' and job['status'] == 'succeeded' and job['engine_id'] == 'seismic_nodsim.tn_forward'
    registered = {row['role']: row for row in get(run + '/artifacts')['items']}
    published = (workspace / 'runs' / job['id'] / 'published').resolve(strict=True)
    assert published.is_relative_to(workspace)
    sources, paths = {}, {}
    for key in ('solver_arrays', 'solver_network', 'solver_axes'):
        record = registered[key]
        assert (record['project_id'], record['model_id'], record['job_id']) == ('yingmai', job['model_id'],job['id'])
        path = (published / record['relative_path']).resolve(strict=True)
        assert path.is_relative_to(published) and path.stat().st_size == record['size_bytes']
        with path.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        assert digest == record['sha256']
        sources[key] = dict(file=path.name, sha256=digest)
        paths[key] = path

    axes = json.loads(paths['solver_axes'].read_text(encoding='utf-8-sig'))
    network = json.loads(paths['solver_network'].read_text(encoding='utf-8-sig'))
    assert axes['network_sha256'] == sources['solver_network']['sha256']
    assert axes['node_ids'] == [node['id'] for node in network['nodes']]
    oil_slot = axes['components'].index('oil')
    saturation_slot = axes['phases'].index('oil')
    with np.load(paths['solver_arrays'], allow_pickle=False) as archive:
        days = archive['day']
        pv = archive['pv']
        stock = pv * archive['component_concentration'][:, :, oil_slot]
        saturation = archive['saturation'][:, :, saturation_slot]
        if args.initial_state_csv:
            phase_state = archive['saturation'][0].copy()
            pressure_state = archive['pressure'][0].copy()
    assert pv.shape == stock.shape == saturation.shape == (len(days), len(axes['node_ids']))
    assert np.isfinite(stock).all() and (stock >= 0).all()
    expected_ranges = dict(oil_component_sm3=[0, float(stock.max())], oil_saturation=[0, 1])
    expected_geometry = {node['id']: node['xyz'] for node in network['nodes']}
    frames = []
    for step in (0, len(days)//2, len(days)-1):
        output = get(run + '/view', scientific='oil_inventory', step=step)
        assert (output['job_id'], output['model_id'], output['network_sha256']) == (
            job['id'], job['model_id'], axes['network_sha256'])
        assert output['array_source'] == paths['solver_arrays'].name and output['volume_reference'] == 'surface'
        assert output['step'] == step and output['day'] == days[step]
        np.testing.assert_array_equal(output['times'], days)
        assert output['ranges'] == expected_ranges
        rows = output['rows']
        assert [row['id'] for row in rows] == axes['node_ids']
        assert [row['medium'] for row in rows] == [node['medium'] for node in network['nodes']]
        for field, measured in (('pv_m3', pv), ('oil_component_sm3', stock), ('oil_saturation', saturation)):
            np.testing.assert_array_equal([row[field] for row in rows], measured[step])
        np.testing.assert_allclose(output['total_oil_component_sm3'], stock[step].sum(), rtol=1e-12, atol=1e-8)
        geometry = {key: layer['xyz'][3*i:3*i+3] for layer in output['scene']['layers'] if layer['primitive'] == 'points'
                    for i,key in enumerate(layer['ids']) if isinstance(key, int)}
        assert geometry == expected_geometry
        frames.append(dict(step=step, day=float(days[step]), matched_nodes=len(rows), total=float(stock[step].sum())))
    report = dict(passed=True, task=job['id'], model=job['model_id'], sources=sources, frames=frames,
                  time_steps=len(days), global_scale_samples=stock.size, global_ranges=expected_ranges)
    if args.initial_state_csv:
        with args.initial_state_csv.open(newline='', encoding='utf-8-sig') as stream:
            rows = list(csv.DictReader(stream))
        assert [int(row['node_id']) for row in rows] == axes['node_ids']
        for row in rows:
            assert (row['project_id'],row['model_id'],row['job_id'],row['network_sha256'],row['array_source']) == (
                'yingmai',job['model_id'],job['id'],axes['network_sha256'],paths['solver_arrays'].name)
            assert (int(row['step']),float(row['day'])) == (0,days[0])
        expected = np.column_stack((pressure_state,pv[0],phase_state))
        exported = [[float(row[key]) for key in ('pressure_MPa','pv_m3','sw','so','sg')] for row in rows]
        np.testing.assert_array_equal(exported,expected)
        report['initial_state_csv'] = {'rows':len(rows),'matches_published_arrays':True,'day':float(days[0])}
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    print(f'{stock.size} stock samples for the task scale; {sum(frame["matched_nodes"] for frame in frames)} independently checked node frames')


if __name__ == '__main__':
    main()
