"""Compare published well series and dynamic frames against the immutable solver arrays."""

import argparse
import hashlib
import json
from pathlib import Path
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import build_opener, ProxyHandler

import numpy as np

PHASES = ('water', 'oil', 'gas')
ABSOLUTE_TOLERANCE = 1e-10
RELATIVE_TOLERANCE = 1e-12


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--base', default='http://127.0.0.1:8894')
    parser.add_argument('--project', default='yingmai')
    parser.add_argument('--job', default='job-78825d56e3b749ce')
    args = parser.parse_args()
    endpoint = urlsplit(args.base)
    if endpoint.scheme != 'http' or endpoint.hostname != '127.0.0.1' or endpoint.path not in ('', '/'):
        parser.error('Use the local NODSIM instance')
    base = args.base.rstrip('/') + '/api/v1'
    run = '/jobs/' + quote(args.job, safe='')
    client = build_opener(ProxyHandler({}))

    def get(resource, **params):
        query = urlencode({'project_id': args.project, **params})
        with client.open(base + resource + '?' + query, timeout=40) as response:
            return json.load(response)

    health = get('/health')
    root = Path(__file__).resolve().parents[1]
    workspace = Path(health['workspace']).resolve(strict=True)
    assert Path(health['project_root']).resolve(strict=True) == root
    job = get(run)
    assert job['id'] == args.job and job['project_id'] == args.project and job['status'] == 'succeeded'
    artifacts = {row['role']: row for row in get(run + '/artifacts')['items']}
    published = (workspace / 'runs' / args.job / 'published').resolve(strict=True)
    assert published.is_relative_to(workspace)
    recorded = {}
    for key in ('solver_arrays', 'solver_axes', 'solver_network'):
        row = artifacts[key]
        assert row['job_id'] == job['id'] and row['model_id'] == job['model_id'] and row['project_id'] == args.project
        file = (published / row['relative_path']).resolve(strict=True)
        assert file.is_relative_to(published) and file.is_file()
        assert file.stat().st_size == row['size_bytes']
        with file.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        assert digest == row['sha256']
        recorded[key] = (file, digest)

    axes = json.loads(recorded['solver_axes'][0].read_text(encoding='utf-8-sig'))
    network_hash = recorded['solver_network'][1]
    assert axes['network_sha256'] == network_hash
    assert tuple(axes['phases']) == PHASES
    wells = axes['well_names']
    completion_wells = np.asarray(axes['completion_wells'])
    assert len(set(wells)) == len(wells) and set(completion_wells) <= set(wells)
    well_checks = []
    frame_checks = []
    with np.load(recorded['solver_arrays'][0], allow_pickle=False) as arrays:
        days = arrays['day']
        dt = arrays['dt']
        modes = arrays['well_mode']
        bottom = arrays['well_bhp']
        phase = arrays['completion_phase_rate']
        pressure = arrays['pressure']
        saturation = arrays['saturation']
        assert days.ndim == 1 and len(days) and np.isfinite(days).all() and (np.diff(days) > 0).all()
        assert dt.shape == days.shape and np.isfinite(dt).all() and (dt >= 0).all()
        assert modes.shape == bottom.shape == (len(days), len(wells))
        assert phase.shape == (len(days), len(completion_wells), len(PHASES))
        assert np.isfinite(phase).all()
        for column, well in enumerate(wells):
            target = get(run + '/view', scientific='forward', well=well)
            assert (target['job_id'], target['model_id'], target['well']) == (job['id'], job['model_id'], well)
            assert target['axes']['network_sha256'] == network_hash
            assert target['step_count'] == len(days)
            rows = target['rows']
            assert len(rows) == len(days)
            np.testing.assert_array_equal([row['day'] for row in rows], days, err_msg=well+' time axis')
            np.testing.assert_array_equal([row['mode'] for row in rows], modes[:, column], err_msg=well+' well mode')
            expected_bhp = bottom[:, column]
            pressure_values = np.asarray([row['bhp'] for row in rows], dtype=float)
            np.testing.assert_allclose(pressure_values, expected_bhp, rtol=0, atol=0, equal_nan=True, err_msg=well+' BHP')
            assert all((row['bhp'] is None) == bool(np.isnan(value)) for row, value in zip(rows, expected_bhp))
            expected = np.sum(phase[:, completion_wells == well, :], axis=1)
            received = np.array([[row[key] for key in PHASES] for row in rows], dtype=float)
            np.testing.assert_allclose(received, expected, rtol=RELATIVE_TOLERANCE, atol=ABSOLUTE_TOLERANCE,
                                       err_msg=well+' completion phase sums')
            produced = np.cumsum(np.clip(-expected, 0, None) * dt.reshape(-1, 1), axis=0)
            injected = np.cumsum(np.clip(expected, 0, None) * dt.reshape(-1, 1), axis=0)
            for label, reference in (('produced', produced), ('injected', injected)):
                observed = [[row[f'{key}_{label}'] for key in PHASES] for row in rows]
                np.testing.assert_allclose(observed, reference, rtol=RELATIVE_TOLERANCE, atol=ABSOLUTE_TOLERANCE,
                                           err_msg=well+' phase totals')
            well_checks.append({'well': well, 'rows': len(rows), 'completions': int((completion_wells == well).sum()),
                                'rate_max_abs_error': float(np.abs(received - expected).max()),
                                'missing_bhp': int(np.isnan(expected_bhp).sum())})

        nodes = axes['node_ids']
        assert pressure.shape == (len(days), len(nodes))
        assert saturation.shape == (len(days), len(nodes), 3)
        pressures = pressure[np.isfinite(pressure)]
        pressure_range = [float(pressures.min()), float(pressures.max())]
        for step in (0, len(days)//2, len(days)-1):
            for field, values, unit, limits in [('pressure', pressure, 'MPa', pressure_range)] + [
                    (phase_name, saturation[:, :, index], '1', [0, 1]) for index, phase_name in enumerate(PHASES)]:
                frame = get(run + '/view', scientific='dynamic', field=field, step=step)
                assert frame['job_id'] == job['id'] and frame['model_id'] == job['model_id']
                assert frame['network_sha256'] == network_hash and frame['unit'] == unit and frame['range'] == limits
                assert frame['field'] == field and frame['step'] == step
                legend = frame['scene']['legend']
                assert legend['label'] == field and legend['unit'] == unit
                assert [legend['min'], legend['max']] == limits
                np.testing.assert_array_equal(frame['times'], days)
                entries = [frame['objects'][str(node)][field] for node in nodes]
                expected = values[step]
                np.testing.assert_allclose(np.array(entries, dtype=float), expected, rtol=0, atol=0, equal_nan=True)
                missing = int(np.isnan(expected).sum())
                assert entries.count(None) == frame['missing_count'] == legend['missing_count'] == missing
                frame_checks.append({'field': field, 'step': step, 'day': float(days[step]), 'unit': unit,
                                     'range': limits, 'nodes': len(nodes), 'missing': missing})
    result = {'base': args.base, 'project': args.project, 'job_id': job['id'], 'model_id': job['model_id'],
              'engine_id': job['engine_id'], 'artifacts': {key: {'filename': file.name, 'sha256': digest}
                                                        for key, (file, digest) in recorded.items()},
              'first_day': float(days[0]), 'last_day': float(days[-1]), 'steps': len(days), 'wells': len(wells),
              'well_rows': sum(row['rows'] for row in well_checks), 'completions': len(completion_wells),
              'atol': ABSOLUTE_TOLERANCE, 'rtol': RELATIVE_TOLERANCE, 'well_checks': well_checks,
              'spatial_checks': frame_checks, 'passed': True}
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    print(f"Audited {result['well_rows']} rows for {len(wells)} wells and {len(frame_checks)} spatial frames")


if __name__ == '__main__':
    main()
