"""Verify the served iteration members and recompute the displayed quantiles from disk."""

import argparse
import hashlib
import json
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import build_opener, ProxyHandler

import numpy as np

RATES = ('oil_rate', 'water_rate', 'gas_rate')
WINDOW = ('location', 'day', 'start_day', 'period', 'unit')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--base', default='http://127.0.0.1:8895')
    parser.add_argument('--fixture', type=Path, default=Path('evidence/v4-r2/s03-business/browser-run.json'))
    args = parser.parse_args()
    endpoint = urlsplit(args.base)
    if endpoint.scheme != 'http' or endpoint.hostname != '127.0.0.1' or endpoint.path not in ('', '/'):
        parser.error('Use the local NODSIM instance')
    client = build_opener(ProxyHandler({}))
    fixture = json.loads(args.fixture.read_text(encoding='utf-8-sig'))
    job = fixture['jobs']['history']
    root = args.base.rstrip('/') + '/api/v1'

    def get(resource):
        with client.open(root + resource, timeout=30) as response:
            return json.load(response)

    health = get('/health')
    assert Path(health['project_root']).resolve() == Path(__file__).resolve().parents[1]
    published = Path(health['workspace']).resolve() / 'runs' / job / 'published'
    source = published / 'history_ensembles.npz'
    audit = json.loads((published/'history_audit.json').read_text(encoding='utf-8-sig'))
    training = [row for row in audit['observations'] if row['status'] == 'used']
    positions = {row['row_id']: i for i, row in enumerate(training)}
    with source.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    with np.load(source, allow_pickle=False) as archive:
        matrix = archive['history_response']
    stages, members, width = matrix.shape
    assert width == len(positions) == len(training)
    assert [row['iteration'] for row in audit['iterations']] == list(range(stages))
    manifest = get('/jobs/'+job+'/manifest')
    scope = manifest['data_kind']
    assert scope == 'synthetic', scope
    observations = [row for row in training if row['kind'] in RATES]
    counterpart = {tuple(row[key] for key in WINDOW): row for row in observations if row['kind'] == 'water_rate'}

    def read(well, ids):
        query = urlencode({'project_id': 'yingmai', 'scientific':'history_iterations', 'well':well,
                           'rows':','.join(map(str, ids))})
        return get(f'/jobs/{job}/view?{query}')

    checks = []
    for row in observations:
        candidates = [(row['kind'], [row['row_id']])]
        if row['kind'] == 'oil_rate':
            same = counterpart.get(tuple(row[key] for key in WINDOW))
            if same:
                candidates.append(('water_cut', [row['row_id'], same['row_id']]))
        for kind, ids in candidates:
            payload = read(row['location'], ids)
            assert (payload['job_id'], payload['model_id'], payload['well'], payload['array_sha256']) == (
                job, fixture['models']['edited'], row['location'], digest,
            )
            assert [obs['row_id'] for obs in payload['observations']] == ids
            assert payload['member_count'] == members
            expected = matrix[:, :, [positions[index] for index in ids]].transpose(0, 2, 1)
            served = np.asarray([stage['members'] for stage in payload['rounds']])
            assert np.array_equal(expected, served) and [r['iteration'] for r in payload['rounds']] == list(range(stages))
            data = expected[:, 0]
            observation = row['value']
            if kind == 'water_cut':
                water = expected[:, 1]
                valid = (water >= 0) & (data >= 0) & ((water + data) > 0)
                data = np.divide(100*water, water + data, out=np.full_like(water, np.nan), where=valid)
                oil_observed, water_observed = row['value'], same['value']
                observation = (100*water_observed/(oil_observed+water_observed)
                               if min(oil_observed, water_observed) >= 0 and oil_observed+water_observed > 0 else None)
            result = []
            for i, sample in enumerate(data):
                finite = sample[np.isfinite(sample)]
                q = np.quantile(finite, (.05, .5, .95)).tolist() if len(finite) else [None] * 3
                result.append(dict(iteration=i, lower=q[0], median=q[1], upper=q[2], count=len(finite), observation=observation))
            checks.append(dict(well=row['location'], variable=kind, day=row['day'], start_day=row['start_day'],
                               ids=ids, unit='%' if kind == 'water_cut' else row['unit'], rows=result))

    for ids, status in [([999999], 409), ([observations[0]['row_id']]*2, 409), (['x'], 422)]:
        try:
            read(observations[0]['location'], ids)
        except HTTPError as error:
            assert error.code == status, (ids, error.code)
        else:
            raise AssertionError(f'Invalid row selection accepted: {ids}')
    report = dict(passed=True, task=job, scope=scope, model=fixture['models']['edited'], array=source.name,
                  sha256=digest, rounds=stages, members=members, window_checks=checks)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    print(f'{len(checks)} windows; {stages} iterations; {members} members; exact API-to-archive match')


if __name__ == '__main__':
    main()
