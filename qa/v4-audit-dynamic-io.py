"""Measure four-field dynamic requests and verify their published response content."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
from statistics import median
from time import perf_counter
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import build_opener, ProxyHandler

FIELDS = ('pressure', 'water', 'oil', 'gas')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--base', default='http://127.0.0.1:8894')
    parser.add_argument('--project', default='yingmai')
    parser.add_argument('--job', default='job-78825d56e3b749ce')
    parser.add_argument('--compare', type=Path)
    args = parser.parse_args()
    endpoint = urlsplit(args.base)
    if endpoint.scheme != 'http' or endpoint.hostname != '127.0.0.1' or endpoint.path not in ('', '/'):
        parser.error('Use the local NODSIM instance')
    base = args.base.rstrip('/') + '/api/v1'
    run = '/jobs/' + quote(args.job, safe='')

    def get(resource):
        client = build_opener(ProxyHandler({}))
        with client.open(base + resource, timeout=40) as response:
            return json.load(response)

    state = get('/health')
    assert Path(state['project_root']).resolve() == Path(__file__).resolve().parents[1]
    job = get(run)
    assert job['status'] == 'succeeded' and job['project_id'] == args.project

    def read(field, step):
        query = urlencode({'project_id': args.project, 'scientific': 'dynamic', 'field': field, 'step': step})
        payload = get(run + '/view?' + query)
        assert payload['field'] == field and payload['step'] == step and payload['model_id'] == job['model_id']
        assert payload['job_id'] == args.job and payload['scene']['layers']
        canonical = json.dumps({k: v for k, v in payload.items() if k != 'request_id'},
                               sort_keys=True, allow_nan=False).encode()
        return {'field': field, 'body_sha256': hashlib.sha256(canonical).hexdigest(),
                'day': payload['times'][step], 'nodes': payload['scene']['counts']['nodes']}

    samples = []
    with ThreadPoolExecutor(max_workers=4) as worker:
        for step in range(13):
            begin = perf_counter()
            handles = [worker.submit(read, field, step) for field in FIELDS]
            records = [handle.result() for handle in handles]
            samples.append({'step': step, 'four_fields_ms': 1000*(perf_counter()-begin), 'records': records})
    output = {'job': args.job, 'model': job['model_id'], 'samples': samples,
              'first_step_ms': samples[0]['four_fields_ms'],
              'later_steps_median_ms': median(row['four_fields_ms'] for row in samples[1:]), 'passed': True}
    if args.compare:
        reference = json.loads(args.compare.read_text(encoding='utf-8-sig'))
        assert reference['job'] == output['job'] and reference['model'] == output['model']
        assert len(reference['samples']) == len(samples)
        for before, after in zip(reference['samples'], samples):
            assert before['step'] == after['step'] and before['records'] == after['records']
        output['verified_equal_payloads'] = len(samples) * len(FIELDS)
        output['reference_later_steps_median_ms'] = reference['later_steps_median_ms']
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(json.dumps(output, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    print(json.dumps({key: value for key, value in output.items() if key != 'samples'}, ensure_ascii=False))


if __name__ == '__main__':
    main()
