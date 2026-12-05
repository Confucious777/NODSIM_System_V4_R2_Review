"""Check which diagnostic archives can be linked to the published Yingmai model."""

import argparse
import csv
import hashlib
import json
from pathlib import Path
from urllib.parse import quote, urlsplit
from urllib.request import build_opener, ProxyHandler

MODEL = 'yingmai-s04-prior-4ca3eaa0f98c'
JOB = 'job-78825d56e3b749ce'
ROLES = ('connectivity_matrix', 'allocation_edges')


def load_json(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def csv_summary(path):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream)
        return {'file': str(path), 'sha256': digest(path), 'columns': reader.fieldnames}, list(reader)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--base', default='http://127.0.0.1:8894')
    parser.add_argument('--local-root', type=Path, default=Path('F:/英买'))
    args = parser.parse_args()
    endpoint = urlsplit(args.base)
    if endpoint.scheme != 'http' or endpoint.hostname != '127.0.0.1' or endpoint.path not in ('', '/'):
        parser.error('Use the local NODSIM instance')
    api_root = args.base.rstrip('/') + '/api/v1'
    client = build_opener(ProxyHandler({}))

    def get(resource):
        with client.open(api_root+resource, timeout=20) as response:
            return json.load(response)

    host = get('/health')
    project_root = Path(__file__).resolve().parents[1]
    assert Path(host['project_root']).resolve() == project_root
    workspace = Path(host['workspace']).resolve(strict=True)
    source_job = get('/jobs/'+quote(JOB))
    assert source_job['status'] == 'succeeded' and source_job['model_id'] == MODEL
    assert source_job['project_id'] == 'yingmai'
    results = get('/projects/yingmai/results')['items']
    registered = {role: sorted(row['id'] for row in results if row['role'] == role and row['model_id'] == MODEL)
                  for role in ROLES}
    published = (workspace/'runs'/JOB/'published').resolve(strict=True)
    assert published.is_relative_to(workspace)
    axes = load_json(published/'solver_axes.json')
    network_hash = digest(published/'solver_network.json')
    assert network_hash == axes['network_sha256']

    tracer = args.local_root/'成果图表'/'英买2-8_地震约束NODSIM_图表分类版'/'06_计算数据与校验'
    verified = load_json(tracer/'源模型校验.json')
    ((model_name, recorded_hash),) = [(name, sha) for name, sha in verified.items()
                                   if Path(name).name == 'candidate_model.json']
    model_file = Path(model_name)
    found = model_file.is_file()
    if found:
        assert digest(model_file) == recorded_hash
    assert recorded_hash != network_hash
    allocation, edges = csv_summary(tracer/'动态连通分配.csv')
    tracer_times, marker = csv_summary(tracer/'示踪逐时段.csv')
    conservation, balances = csv_summary(tracer/'示踪守恒.csv')
    assert edges and marker and balances
    assert {'source','receiver','day','directed_allocation_rm3d'} <= set(allocation['columns'])
    allocation.update(rows=len(edges), represented_days=len({row['day'] for row in edges}), unit='rm3/d')
    tracer_times['rows'] = len(marker)
    conservation['rows'] = len(balances)

    qualification = args.local_root/'Seismic_NODSIM_V1.5_规模降阶'
    matrix, pairs = csv_summary(qualification/'results'/'qualification'/'evidence'/'well_pairs.csv')
    assert pairs and {'well_i','well_j','fine_G','coarse_network_G'} <= set(matrix['columns'])
    generator = qualification/'src'/'figures.py'
    assert '16口合成井之间的等效导流能力' in generator.read_text(encoding='utf-8-sig')
    matrix.update(rows=len(pairs), well_ids=sorted({int(row[key]) for key in ('well_i','well_j') for row in pairs}),
                  unit='m3/(d·MPa)', source_script=str(generator), source_script_sha256=digest(generator))
    result = {
        'project_id': 'yingmai', 'model_id': MODEL, 'source_job_id': JOB,
        'network_sha256': network_hash, 'registered_diagnostic_artifacts': registered,
        'examined_archives': [
            {'kind':'qualification_well_pair_matrix', 'data_domain':'synthetic', 'file':matrix,
             'binding':'模型来源为 V1.5 合成井资格测试'},
            {'kind':'archived_allocation_and_marker', 'files':[allocation,tracer_times,conservation],
             'source_model':model_name, 'source_model_sha256':recorded_hash, 'source_file_verified':found,
             'binding':'模型来源为英买 2-8 局部校正成果'},
        ],
        'audit_passed': True,
    }
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({'model':MODEL,'verified_candidate_model':found,'registered':registered,
                      'synthetic_pairs':len(pairs),'archived_allocation_rows':len(edges)},ensure_ascii=False))


if __name__ == '__main__':
    main()
