"""Verify every displayed path profile against the registered full native caches."""

import argparse
import json
from pathlib import Path
from statistics import median
from time import perf_counter
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import ProxyHandler, build_opener

import numpy as np

from datahub.store import current


ATTRIBUTES = 'DFCVPMIR'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--base', default='http://127.0.0.1:8894')
    parser.add_argument('--model', default='yingmai-s04-prior-4ca3eaa0f98c')
    args = parser.parse_args()
    root = urlsplit(args.base)
    if root.scheme != 'http' or root.hostname != '127.0.0.1' or root.path not in ('', '/'):
        parser.error('Pass a local validation instance')
    endpoint = args.base.rstrip('/') + '/api/v1/models/' + args.model
    opener = build_opener(ProxyHandler({}))

    def get(resource, **params):
        start = perf_counter()
        query = urlencode({'project_id': 'yingmai', **params})
        with opener.open(endpoint + resource + '?' + query, timeout=30) as response:
            raw = response.read()
        return json.loads(raw), len(raw), (perf_counter()-start)*1000

    dataset, _, _ = get('/paths')
    db = current()
    checks = {}
    for key in ATTRIBUTES:
        meta = db.attrs[key]
        native = np.load(db.disk(f'cache/{key}'), mmap_mode='r', allow_pickle=False)
        origin = np.asarray(meta['origin'])
        offset = np.asarray([0, 0, 4] if key == 'D' else [0, 0, 0])
        real_rows = 0
        states = {}
        timings = []
        sizes = []
        for path in dataset['paths']:
            trace, size, latency = get('/path-attribute', path_id=path['id'], attr=key)
            assert trace['source'] == f'cache/{key}' and trace['path_id'] == path['id']
            assert trace['model_id'] == args.model and trace['native_grid']['native_sha256'] == meta['native_sha256']
            assert trace['native_offset'] == offset.tolist()
            positions = np.asarray(path['indices'])
            target = positions + offset
            ix = target - origin
            inside = np.all((ix >= 0) & (ix < native.shape), axis=1)
            values = np.full(len(ix), np.nan)
            values[inside] = native[tuple(ix[inside].T)]
            assert len(trace['samples']) == len(ix)
            for i, sample in enumerate(trace['samples']):
                assert sample['step'] == i and sample['indices'] == positions[i].tolist()
                assert sample['native_indices'] == (target[i].tolist() if inside[i] else None)
                raw = values[i]
                assert sample['value'] == (float(raw) if np.isfinite(raw) else None)
                expected = ('outside_native_grid' if not inside[i] else 'missing' if not np.isfinite(raw) else
                            'suspect_negative' if key == 'M' and raw < 0 else 'valid')
                assert sample['qc'] == expected
                states[expected] = states.get(expected, 0) + 1
            real_rows += len(ix)
            timings.append(latency)
            sizes.append(size)
        checks[key] = {'profiles': len(dataset['paths']), 'rows': real_rows,
                       'native_offset': offset.tolist(), 'status_counts': states,
                       'median_ms': round(median(timings), 1), 'max_bytes': max(sizes)}
    rejected = []
    for query in ({'path_id': 'unknown', 'attr': 'C'}, {'path_id': dataset['paths'][0]['id'], 'attr': 'unknown'}):
        try:
            get('/path-attribute', **query)
        except HTTPError as error:
            assert error.code == 422
            rejected.append(error.code)
        else:
            raise AssertionError(f'Illegal query accepted: {query}')
    report = {'model_id': args.model, 'tests': checks, 'rejected': rejected,
              'total_values': sum(result['rows'] for result in checks.values()), 'passed': True}
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n', encoding='utf8')
    print(json.dumps(report, ensure_ascii=False))


if __name__ == '__main__':
    main()
