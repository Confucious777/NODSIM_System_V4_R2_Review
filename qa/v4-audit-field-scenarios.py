"""Compare field comparison responses with the original engineering-run archives."""

import argparse
import hashlib
import json
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import build_opener, ProxyHandler

import numpy as np

MODEL = 'yingmai-s04-prior-4ca3eaa0f98c'
ARCHIVE = Path('F:/英买/NODSIM_System_V2.0/evidence/s04-final')


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--base', default='http://127.0.0.1:8894')
    parser.add_argument('--archive', type=Path, default=ARCHIVE)
    args = parser.parse_args()
    endpoint = urlsplit(args.base)
    if endpoint.scheme != 'http' or endpoint.hostname != '127.0.0.1' or endpoint.path not in ('', '/'):
        parser.error('Pass a local validation instance')
    root = args.base.rstrip('/') + '/api/v1'
    client = build_opener(ProxyHandler({}))

    def get(resource):
        with client.open(root + resource, timeout=30) as response:
            return json.load(response)

    health = get('/health')
    assert Path(health['project_root']).resolve() == Path(__file__).resolve().parents[1]
    actual = get(f'/models/{MODEL}/research?project_id=yingmai')
    assert actual['available'] and actual['scope'] == 'research_forecast_from_engineering_prior'
    original = args.archive / 'yingmai-research-forecast'
    previous = args.archive / 'yingmai-history-verified'
    original_manifest = json.loads((original/'forecast_comparison.json').read_text(encoding='utf-8-sig'))
    assert actual['trials'] == original_manifest['trials'] and actual['selected_plan'] == original_manifest['selected_plan']
    assert actual['checkpoint_sha256'] == original_manifest['checkpoint_sha256'] == digest(previous/'history_restart.npz')
    assert actual['history_end_day'] == original_manifest['history_end_day'] and actual['relative_days'] is True
    network = get(f'/models/{MODEL}/scientific?project_id=yingmai')
    assert actual['network_sha256'] == network['model']['artifact_bindings']['network']['sha256']
    source_job = get('/jobs/'+actual['job_id'])
    assert actual['job_id'] == actual['restart_job_id'] and source_job['model_id'] == MODEL and source_job['status'] == 'succeeded'
    checks = []
    for i, record in enumerate(actual['series'], 1):
        source = original/f'scenario_{i:02}.npz'
        assert record['source'] == {'file':source.name,'sha256':digest(source)}
        with np.load(source, allow_pickle=False) as arrays:
            times, rates, pressure, pv = (arrays[key] for key in ('day','well_rate','pressure','pv'))
        assert times[0] == actual['history_end_day'] and np.all(np.diff(times) > 0)
        np.testing.assert_array_equal(record['days'], times - times[0])
        measured = []
        oil_total = injection_total = 0.
        for step, time in enumerate(times):
            produced_oil = sum(-well[1] for well in rates[step] if well[1] < 0)
            produced_water = sum(-well[0] for well in rates[step] if well[0] < 0)
            water_rate = sum(well[0] for well in rates[step] if well[0] > 0)
            dt = time - times[step-1] if step else 0.
            oil_total += produced_oil * dt
            injection_total += water_rate * dt
            liquid = produced_oil + produced_water
            measured.append({'oil_sm3':oil_total, 'water_injected_sm3':injection_total,
                             'water_cut_pct':100*produced_water/liquid if liquid > 0 else None,
                             'oil_per_water':oil_total/injection_total if injection_total > 0 else None,
                             'mean_pressure_MPa':np.average(pressure[step], weights=pv[step])})
        for step, sample in enumerate(measured):
            for field, value in sample.items():
                reported = record[field][step]
                if value is None:
                    assert reported is None, (record['name'], field, step)
                else:
                    np.testing.assert_allclose(reported, value, rtol=1e-12, atol=1e-10)
        checks.append(dict(plan=record['name'], source=record['source'], steps=len(times),
                           last_day=float(times[-1]-times[0]), terminal_injection=float(injection_total)))
    report = dict(passed=True, model=MODEL, job=actual['job_id'], scope=actual['scope'],
                  cutoff=actual['history_end_day'], manifest_sha256=digest(original/'forecast_comparison.json'), plans=checks)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    print(f'{len(checks)} field forecasts, {sum(row["steps"] for row in checks)} time points, oil/water/pressure check passed')


if __name__ == '__main__':
    main()
