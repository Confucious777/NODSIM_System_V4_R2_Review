"""Read and validate archived well paths without running the search algorithm."""

import argparse
import csv
import hashlib
import io
import math
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from core.io import read_json, text_json
from core.registry import ASSETS
from . import scientific_models
from .completion_trace import LEDGER_ROLE
from .store import DEFAULT_STATE, ROOT, Fault, Store, safe_relative


VERTICES = '路径三维坐标.csv'
SUMMARY = '路径统计.csv'
MODEL_LIMIT = 4 * 1024**2
MEDIA = {'洞穴': 'C', '裂缝': 'F', '孔洞': 'Mv'}
KEY = ('起点井', '终点井', '类型')
INDEX = ('Inline', 'Crossline', '样点索引')
POSITION = ('X_m', 'Y_m', '名义深度_m')


def rows(text, required):
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames or len(reader.fieldnames) != len(set(reader.fieldnames)) or not set(required) <= set(reader.fieldnames):
        raise ValueError('路径源表缺少必需列或列名重复')
    for row in reader:
        if None in row or any(row[key] is None or not row[key].strip() for key in required):
            raise ValueError(f'路径源表第 {reader.line_num} 行不完整')
        yield row


def key_for(row):
    a, b, category = (row[field] for field in KEY)
    if a == b or any('/' in well for well in (a, b)) or category not in ('primary', 'alternative'):
        raise ValueError('路径类型或井对无效')
    return a, b, category


def parse_paths(vertex_text, summary_text, owners, registered_edges):
    groups = {}
    for row in rows(vertex_text, (*KEY, '顶点序号', *INDEX, *POSITION, '地震片区', 'NODSIM节点', '介质')):
        group = groups.setdefault(key_for(row), [])
        if int(row['顶点序号']) != len(group):
            raise ValueError('路径顶点序号不连续')
        native = [int(row[k]) for k in INDEX]
        point = [float(row[k]) for k in POSITION]
        patch, node = int(row['地震片区']), int(row['NODSIM节点'])
        if not all(map(math.isfinite, point)) or native[2] < 0 or row['介质'] not in MEDIA:
            raise ValueError('路径坐标或介质无效')
        if not 0 <= patch < len(owners) or node < 0 or owners[patch] != node:
            raise ValueError('路径片区与当前版本的节点归属不一致')
        if group and sum(abs(a-b) for a, b in zip(group[-1][0], native)) != 1:
            raise ValueError('相邻路径点的原生体素不共享面')
        group.append((native, point, patch, node, MEDIA[row['介质']]))

    records = []
    fields = (*KEY, '体素顶点数', '沿体素路径长度_m', '名义最浅_m', '名义最深_m', '起井完井片段', '终井完井片段')
    for row in rows(summary_text, fields):
        key = key_for(row)
        vertices = groups.pop(key, [])
        if len(vertices) < 2 or len(vertices) != int(row['体素顶点数']):
            raise ValueError('路径统计与顶点计数不一致')
        native, xyz, patches, nodes, media = (list(values) for values in zip(*vertices))
        length = sum(math.dist(a, b) for a, b in zip(xyz, xyz[1:]))
        z = [point[2] for point in xyz]
        reference = [float(row[field]) for field in fields[4:7]]
        if not all(math.isclose(a, b, rel_tol=0, abs_tol=0.00051) for a, b in zip((length, min(z), max(z)), reference)):
            raise ValueError('路径统计与顶点坐标不一致')
        pieces = [int(row[field]) for field in fields[-2:]]
        if min(pieces) < 0:
            raise ValueError('完井片段编号无效')
        crossings = [
            {'step': step, 'source': a, 'target': b, 'edge_id': registered_edges.get(tuple(sorted((a, b))))}
            for step, (a, b) in enumerate(zip(nodes, nodes[1:]), 1) if a != b
        ]
        records.append({'id': '/'.join(key), 'well_a': key[0], 'well_b': key[1], 'kind': key[2],
                        'indices': native, 'nominal_xyz_m': xyz, 'patches': patches, 'nodes': nodes,
                        'media': media, 'completion_pieces': pieces, 'crossings': crossings,
                        'length_nominal_m': reference[0]})
    if groups or not records:
        raise ValueError('路径统计与顶点的井对、类型不一致')
    return records


def path_directory(store, model):
    return safe_relative(store.base / 'path-results', model['id'])


def read_csv_source(path):
    with path.open('rb') as handle:
        data = handle.read(MODEL_LIMIT + 1)
    if len(data) > MODEL_LIMIT:
        raise ValueError(f'路径源文件超过读取配额 {path.name}')
    return data


def source_pin(name, data):
    return {'filename': name, 'size_bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}


def endpoint_records(records):
    asset = ASSETS[LEDGER_ROLE]
    path = safe_relative(ROOT, asset['path'])
    raw = read_csv_source(path)
    pin = source_pin(path.name, raw)
    if pin['size_bytes'] != asset['size_bytes'] or pin['sha256'] != asset['sha256']:
        raise ValueError('完井接触点档案摘要与登记不一致')
    by_piece = {}
    registered = csv.DictReader(io.StringIO(raw.decode('utf-8-sig')))
    expected = {piece for record in records for piece in record['completion_pieces']}
    for item in registered:
        piece = int(item['piece'])
        if piece in expected:
            if piece in by_piece:
                raise ValueError('源完井片段编号重复')
            by_piece[piece] = item
    for record in records:
        anchors = []
        for index, well, piece in zip((0, -1), (record['well_a'], record['well_b']), record['completion_pieces']):
            contact = by_piece.get(piece)
            if contact is None or contact['well'] != well or int(contact['patch']) != record['patches'][index]:
                raise ValueError('路径端点与已登记完井接触片段不一致')
            indices = [int(contact[field]) for field in ('inline', 'crossline', 'k')]
            if indices != record['indices'][index]:
                raise ValueError('路径端点坐标与已登记完井接触位置不一致')
            anchors.append({'id': piece, 'well': well, 'indices': indices, 'status': contact['status']})
        record['completion_contacts'] = anchors
    return pin


def model_paths(store, model, vertices, summary):
    if model.get('scientific_type') != 's04_field_prior':
        raise ValueError('当前版本未登记兼容的工程网络与源体素归属')
    net = scientific_models.load_model(store, model)
    mapping = scientific_models.artifact_path(store, model, 'source_mapping')
    with np.load(mapping, allow_pickle=False) as archive:
        owners = archive['owner']
        if not np.array_equal(archive['geometry_patch'], np.arange(len(owners))):
            raise ValueError('当前模型归属轴与源片区编号不一致')
    edges = {}
    for row in net['links']:
        a, b = row['a'], row['b']
        kind = 'flow' if row['Tflow'] > 0 else 'exchange' if row['Tex'] > 0 else None
        if kind:
            edges[tuple(sorted((a, b)))] = f'{kind}:{a}:{b}'
    results = parse_paths(vertices.decode('utf-8-sig'), summary.decode('utf-8-sig'), owners, edges)
    return results, endpoint_records(results)


def register_paths(store, project, model_id, source):
    model = store.obj(model_id, 'models', project)
    directory = path_directory(store, model)
    data = {filename: read_csv_source(source / filename) for filename in (VERTICES, SUMMARY)}
    records, _ = model_paths(store, model, data[VERTICES], data[SUMMARY])
    manifest = {'schema_version': '4.0-r2-path.1', 'project_id': project, 'model_id': model_id,
                'source_type': 'archived_seismic_path_search',
                'mapping_sha256': model['artifact_bindings']['source_mapping']['sha256'],
                'files': {name: source_pin(name, raw) for name, raw in data.items()}}
    directory.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='register-', dir=directory.parent) as stage:
        staged = Path(stage) / 'record'
        staged.mkdir()
        for name, raw in data.items():
            (staged / name).write_bytes(raw)
        (staged / 'manifest.json').write_text(text_json(manifest), encoding='utf-8')
        if directory.exists():
            if read_json(directory / 'manifest.json') != manifest or any((directory / name).read_bytes() != raw for name, raw in data.items()):
                raise ValueError('此模型已登记不同的路径来源')
        else:
            staged.rename(directory)
    return {'project_id': project, 'model_id': model_id, 'paths': len(records),
            'vertices': sum(len(record['indices']) for record in records)}


def path_result(store, project, model_id):
    model = store.obj(model_id, 'models', project)
    directory = path_directory(store, model)
    manifest_path = directory / 'manifest.json'
    if not manifest_path.is_file():
        return {'available': False, 'project_id': project, 'model_id': model_id,
                'message': '当前项目和模型版本尚未登记路径搜索成果'}
    try:
        manifest = read_json(manifest_path)
        if (manifest['project_id'] != project or manifest['model_id'] != model_id or
                manifest['mapping_sha256'] != model['artifact_bindings']['source_mapping']['sha256']):
            raise ValueError('路径来源与当前模型版本不一致')
        data = {name: read_csv_source(directory / name) for name in (VERTICES, SUMMARY)}
        if any(source_pin(name, raw) != manifest['files'][name] for name, raw in data.items()):
            raise ValueError('路径源表的摘要与登记记录不一致')
        records, endpoint_source = model_paths(store, model, data[VERTICES], data[SUMMARY])
    except (OSError, KeyError, ValueError) as error:
        raise Fault(409, 'PATH_RESULT', str(error)) from error
    return {'available': True, **manifest, 'coordinate_domain': 'native_index',
            'coordinate_status': model['coordinate_status'], 'axes': ['IL', 'XL', 'k'], 'units': ['index'] * 3,
            'paths': records, 'completion_source': endpoint_source}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('--workspace', type=Path, default=DEFAULT_STATE)
    parser.add_argument('--project', required=True)
    parser.add_argument('--model', required=True)
    args = parser.parse_args()
    print(text_json(register_paths(Store(args.workspace), args.project, args.model, args.source)), end='')


if __name__ == '__main__':
    main()
