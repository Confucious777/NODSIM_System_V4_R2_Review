"""Verify duplicate submit and restart recovery in the isolated V4 QA instance."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys
import time
from urllib.parse import urlsplit
from urllib.request import build_opener, ProxyHandler, Request


ACTIVE = {'queued','running','validating','cancel_requested'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('workspace', type=Path)
    parser.add_argument('failure_report', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--port', type=int, default=8895)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    workspace = args.workspace.resolve(strict=True)
    if not workspace.is_relative_to(root / 'evidence'):
        parser.error('Use the isolated QA work area under evidence')
    base = f'http://127.0.0.1:{args.port}'
    client = build_opener(ProxyHandler({}))

    def api(route, body=None):
        data = json.dumps(body).encode() if body is not None else None
        request = Request(base + '/api/v1' + route, data=data, headers={'Content-Type':'application/json'})
        with client.open(request,timeout=10) as response:
            return json.load(response)

    def no_active():
        assert not any(job['status'] in ACTIVE for job in api('/jobs')['items']), 'Instance has an active job'

    def snapshot(job):
        current = api(f'/jobs/{job}')
        artifacts = api(f'/jobs/{job}/artifacts')['items']
        events = api(f'/jobs/{job}/events')['items']
        return {'id': current['id'], 'status': current['status'], 'error': current['error'],
                'request_hash': current['request_hash'], 'model_id': current['model_id'],
                'artifacts': [row['sha256'] for row in artifacts], 'events': events}

    health = api('/health')
    assert Path(health['workspace']).resolve() == workspace and Path(health['project_root']).resolve() == root
    no_active()
    previous = json.loads(args.failure_report.read_text(encoding='utf8'))
    assert previous['passed'] and urlsplit(previous['base']).port == args.port
    failure = previous['checks']['failedJob']['id']
    failed_before = snapshot(failure)
    assert failed_before['status'] == 'failed' and not failed_before['artifacts']
    request = {'project_id':'yingmai','model_id':'yingmai-static','operation':'graph_inspect',
               'engine_id':'yingmai.full_graph','parameters':{}}
    with ThreadPoolExecutor(max_workers=2) as pool:
        submissions = list(pool.map(lambda _: api('/jobs', request), range(2)))
    job = submissions[0]['id']
    assert submissions[1]['id'] == job, 'Equivalent concurrent requests created different jobs'
    for _ in range(120):
        if api(f'/jobs/{job}')['status'] not in ACTIVE:
            break
        time.sleep(0.25)
    succeeded_before = snapshot(job)
    assert succeeded_before['status'] == 'succeeded' and succeeded_before['artifacts']
    no_active()
    runner = [sys.executable,'-X','utf8',str(root/'scripts/control.py')]
    subprocess.run([*runner,'stop','--workspace',str(workspace)],cwd=root,check=True,timeout=45)
    subprocess.run([*runner,'start','--workspace',str(workspace),'--port',str(args.port),'--no-open'],
                   cwd=root,check=True,timeout=45)
    after = api('/health')
    assert Path(after['workspace']).resolve() == workspace and after['pid'] != health['pid']
    for before in (failed_before,succeeded_before):
        assert snapshot(before['id']) == before, f'Task state changed after restart: {before["id"]}'
    report = {'base':base,'process_before':health['pid'],'process_after':after['pid'],
              'concurrent_submissions':[item['id'] for item in submissions],
              'records':[{'id':item['id'],'status':item['status'],'request_hash':item['request_hash'],
                          'artifacts':len(item['artifacts']),'events':len(item['events'])}
                         for item in (failed_before,succeeded_before)],'passed':True}
    args.output.parent.mkdir(exist_ok=True,parents=True)
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    print(json.dumps(report,ensure_ascii=False))


if __name__ == '__main__':
    main()
