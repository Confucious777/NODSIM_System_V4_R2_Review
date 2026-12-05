"""Measure repeated identical native seismic slice requests and compare their values."""

import argparse
import hashlib
import json
from pathlib import Path
from statistics import median
from time import perf_counter
from urllib.parse import urlencode, urlsplit
from urllib.request import build_opener, ProxyHandler

CASES = (('C', 'inline'), ('C', 'crossline'), ('M', 'horizontal'), ('D', 'horizontal'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--base', default='http://127.0.0.1:8894')
    parser.add_argument('--compare', type=Path)
    args = parser.parse_args()
    endpoint = urlsplit(args.base)
    if endpoint.scheme != 'http' or endpoint.hostname != '127.0.0.1' or endpoint.path not in ('', '/'):
        parser.error('Use the local NODSIM instance')
    root = args.base.rstrip('/') + '/api/v1'
    client = build_opener(ProxyHandler({}))

    def get(resource, **params):
        query = urlencode({'project_id': 'yingmai', **params})
        began = perf_counter()
        with client.open(root + resource + '?' + query, timeout=30) as response:
            raw = response.read()
        return json.loads(raw), len(raw), (perf_counter()-began)*1000

    host, _, _ = get('/health')
    assert Path(host['project_root']).resolve() == Path(__file__).resolve().parents[1]
    cases = []
    for key, axis in CASES:
        metadata, _, _ = get('/data/attribute', attr=key)
        index = metadata['fixed'][axis]+1
        times = []
        digest = None
        for _ in range(6):
            record, length, ms = get('/data/slice', attr=key, axis=axis, index=index, source='cache', rows=180, cols=220)
            assert record['attr'] == key and record['axis'] == axis and record['index'] == index
            assert record['source'] == f'cache/{key}' and record['sample_shape'] == [180,220]
            canonical = json.dumps({k:v for k,v in record.items() if k != 'request_id'}, sort_keys=True,
                                   allow_nan=False).encode()
            observed = hashlib.sha256(canonical).hexdigest()
            assert digest in (None, observed)
            digest = observed
            times.append(ms)
        cases.append({'attr':key,'axis':axis,'index':index,'shape':[180,220],'payload_sha256':digest,
                      'response_bytes':length,'first_ms':times[0],'repeat_median_ms':median(times[1:]),
                      'samples_ms':times})
    report = {'base':args.base,'cases':cases,'passed':True}
    if args.compare:
        source = json.loads(args.compare.read_text(encoding='utf-8-sig'))
        keys = ('attr','axis','index','shape','payload_sha256')
        assert len(source['cases']) == len(cases)
        for before, after in zip(source['cases'],cases):
            assert all(before[key] == after[key] for key in keys)
            after['reference_repeat_median_ms'] = before['repeat_median_ms']
        report['matching_cases'] = len(cases)
    args.output.parent.mkdir(exist_ok=True,parents=True)
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps([{key:case[key] for key in ('attr','axis','first_ms','repeat_median_ms')} for case in cases]))


if __name__ == '__main__':
    main()
