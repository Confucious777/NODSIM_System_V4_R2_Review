"""Read exact labelled seismic support for already-registered paths."""

import argparse
import io
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from core.io import read_json, sha256, text_json
from core.registry import ASSETS
from . import scientific_models
from .path_results import path_directory, path_result, source_pin
from .store import DEFAULT_STATE, ROOT, Fault, Store, safe_relative


GEOMETRY_ROLE = 'seismic_examples_yingmai_builder_inputs_geometric_support_npz'
ROLE = {1: 'C', 2: 'F', 3: 'Mv'}
GEOMETRY_DIRECTORY = 'geometry-v2'
MAX_RENDER_POINTS = 20000
MAX_BACKGROUND_POINTS = 4500
PLANES = {'IL-XL': (0, 1), 'IL-k': (0, 2), 'XL-k': (1, 2)}


def register_geometry(store, project, model_id, labels, index):
    paths = path_result(store, project, model_id)
    if not paths['available']:
        raise ValueError(paths['message'])
    model = store.obj(model_id, 'models', project)
    directory = path_directory(store, model)
    pin = ASSETS[GEOMETRY_ROLE]
    support = safe_relative(ROOT, pin['path'])
    if support.stat().st_size != pin['size_bytes'] or sha256(support) != pin['sha256']:
        raise ValueError('源几何片区文件摘要与登记记录不符')
    metadata = read_json(index)['cubes']['洞穴识别']
    origin = np.array([metadata['inline_min'], metadata['crossline_min'], 0])
    labels_sha256 = sha256(labels)
    volume = np.load(labels, mmap_mode='r', allow_pickle=False)
    if list(volume.shape) != metadata['shape'] or not np.issubdtype(volume.dtype, np.integer):
        raise ValueError('原始标签体和地震索引尺寸或类型不一致')
    patch_paths = {}
    index_arrays = []
    for path in paths['paths']:
        points = np.asarray(path['indices']) - origin
        index_arrays.append(points)
        if np.any(points < 0) or np.any(points >= volume.shape) or not np.array_equal(
            volume[tuple(points.T)] - 1, path['patches'],
        ):
            raise ValueError(f'路径 {path["id"]} 与原始标签体不一致')
        for patch in set(path['patches']):
            patch_paths.setdefault(patch, []).append(path['id'])
    records, arrays = [], {}
    with np.load(support, allow_pickle=False) as archive:
        centers, roles, sizes = archive['center'], archive['role'], archive['voxels']
        for patch, members in sorted(patch_paths.items()):
            lower = (centers[patch] // 48).astype(int) * 48
            upper = np.minimum(lower + 48, volume.shape)
            window = volume[tuple(slice(a, b) for a, b in zip(lower, upper))]
            points = np.argwhere(window == patch + 1) + lower + origin
            if len(points) != sizes[patch]:
                raise ValueError(f'片区 {patch} 的体素数与源记录不一致')
            arrays[str(patch)] = points.astype(np.int32)
            records.append({'patch': patch, 'paths': members, 'medium': ROLE[int(roles[patch])],
                            'voxel_count': len(points)})
    path_bounds = np.concatenate(index_arrays)
    lower, upper = path_bounds.min(axis=0), path_bounds.max(axis=0) + 1
    is_background = np.r_[False, roles == 1]
    is_background[np.asarray(list(patch_paths)) + 1] = False
    cavity_voxels = []
    for first in range(int(lower[0]), int(upper[0]), 8):
        section = np.asarray(volume[first:min(first+8, upper[0]), lower[1]:upper[1], lower[2]:upper[2]])
        occupied = np.argwhere(is_background[section])
        ids = section[tuple(occupied.T)] - 1
        native = occupied + [first, lower[1], lower[2]] + origin
        cavity_voxels.append(np.column_stack([ids, native]).astype(np.int32))
    background = np.concatenate(cavity_voxels)
    arrays['unassigned_cavity'] = background
    del volume
    bundle = io.BytesIO()
    np.savez_compressed(bundle, **arrays)
    raw = bundle.getvalue()
    result = {'schema_version': '4.0-r2-path-geometry.2', 'project_id': project, 'model_id': model_id,
              'mapping_sha256': paths['mapping_sha256'], 'path_files': paths['files'],
              'geometry': source_pin('labelled-support.npz', raw),
              'seismic_grid': {'attribute': 'C', 'origin': origin.tolist(), 'shape': metadata['shape'],
                               'native_sha256': metadata['source_sha256']},
              'background_bounds': [(lower+origin).tolist(), (upper+origin-1).tolist()],
              'source': {'labels_sha256': labels_sha256, 'support_sha256': pin['sha256'],
                         'index_sha256': sha256(index)}, 'patches': records}
    target = directory / GEOMETRY_DIRECTORY
    with TemporaryDirectory(prefix='geometry-', dir=directory) as tmp:
        stage = Path(tmp) / 'record'
        stage.mkdir()
        (stage / 'labelled-support.npz').write_bytes(raw)
        (stage / 'manifest.json').write_text(text_json(result), encoding='utf8')
        if target.exists():
            if read_json(target / 'manifest.json') != result:
                raise ValueError('此模型已登记不同的通道几何')
        else:
            stage.rename(target)
    return {'patches': len(records), 'voxels': sum(row['voxel_count'] for row in records)}


def geometry_registration(store, model, paths):
    directory = path_directory(store, model) / GEOMETRY_DIRECTORY
    manifest_path = directory / 'manifest.json'
    if not manifest_path.is_file():
        return None
    manifest = read_json(manifest_path)
    if (not paths['available'] or manifest['project_id'] != paths['project_id'] or
            manifest['model_id'] != model['id'] or manifest['mapping_sha256'] != paths['mapping_sha256'] or
            manifest['path_files'] != paths['files']):
        raise ValueError('源几何与路径登记的版本或摘要不一致')
    return directory, manifest


def geometry_bundle(directory, manifest):
    bundle = directory / 'labelled-support.npz'
    raw = bundle.read_bytes()
    if source_pin(bundle.name, raw) != manifest['geometry']:
        raise ValueError('通道文件摘要与登记不一致')
    return np.load(io.BytesIO(raw), allow_pickle=False)


def patch_indices(records, row):
    points = records[str(row['patch'])]
    if points.shape != (row['voxel_count'], 3) or points.dtype.kind not in 'ui':
        raise ValueError('通道片区的坐标数组不符合登记')
    return points


def geometry_result(store, project, model_id, query, *, paths=None):
    model = store.obj(model_id, 'models', project)
    directory = path_directory(store, model) / GEOMETRY_DIRECTORY
    if not (directory / 'manifest.json').is_file():
        return {'available': False, 'model_id': model_id, 'message': '当前版本未登记通道体素'}
    plane = query.get('plane', 'IL-XL')
    if plane not in PLANES:
        raise Fault(422, 'PATH_GEOMETRY', '无效投影平面')
    representation = query.get('representation', 'both')
    if representation not in ('both', 'projection', 'spatial'):
        raise Fault(422, 'PATH_GEOMETRY', '无效几何显示方式')
    include_points = representation != 'projection'
    include_occupancy = representation != 'spatial'
    if paths is None:
        paths = path_result(store, project, model_id)
    try:
        directory, manifest = geometry_registration(store, model, paths)
        if query.get('metadata') == 'true':
            return {'available': True, 'project_id': project, 'model_id': model_id,
                    'seismic_grid': manifest['seismic_grid'], 'source': manifest['source']}
        wanted = set(query.get('selection', '').split('|')) - {''}
        allowed = {row['id'] for row in paths['paths']}
        if not wanted <= allowed:
            raise Fault(422, 'PATH_GEOMETRY', '路径不属于当前模型版本')
        items = [row for row in manifest['patches'] if not wanted or wanted.intersection(row['paths'])]
        volume = sum(row['voxel_count'] for row in items)
        result = []
        background = None
        with geometry_bundle(directory, manifest) as records:
            for row in items:
                points = patch_indices(records, row)
                shown = []
                if include_points:
                    count = min(len(points), max(1, MAX_RENDER_POINTS * len(points) // max(1, volume)))
                    selected = np.linspace(0, len(points) - 1, count, dtype=int)
                    shown = points[selected].tolist()
                occupancy = np.unique(points[:, PLANES[plane]], axis=0).tolist() if include_occupancy else []
                result.append({**row, 'points': shown, 'occupancy': occupancy})
            if query.get('background') == 'true':
                field = records['unassigned_cavity']
                count = min(len(field), MAX_BACKGROUND_POINTS) if include_points else 0
                shown = field[np.linspace(0, len(field)-1, count, dtype=int)]
                occupancy = (np.unique(field[:, [i+1 for i in PLANES[plane]]], axis=0).tolist()
                             if include_occupancy else [])
                background = {'voxel_count': len(field), 'render_points': count,
                              'patch_ids': shown[:, 0].tolist(), 'points': shown[:, 1:].tolist(),
                              'occupancy': occupancy,
                              'bounds': manifest['background_bounds'], 'assignment': 'unassigned'}
    except (OSError, KeyError, ValueError) as error:
        raise Fault(409, 'PATH_GEOMETRY', str(error)) from error
    return {'available': True, 'project_id': project, 'model_id': model_id, 'plane': plane,
            'source': manifest['source'], 'seismic_grid': manifest['seismic_grid'], 'voxel_count': volume, 'points_displayed': sum(len(row['points']) for row in result),
            'coordinate_domain': 'native_index', 'patches': result, 'background': background,
            'network': network_geometry(store, model, manifest) if query.get('network') == 'true' else None}


def network_geometry(store, model, manifest):
    support = safe_relative(ROOT, ASSETS[GEOMETRY_ROLE]['path'])
    if sha256(support) != manifest['source']['support_sha256']:
        raise Fault(409, 'PATH_GEOMETRY', '节点源几何与通道登记不一致')
    net = scientific_models.load_model(store, model)
    origin = np.asarray(manifest['seismic_grid']['origin'])
    nodes = []
    with np.load(support, allow_pickle=False) as archive:
        xyz, centers, owners = archive['xyz'], archive['center'], len(archive['role'])
        for node in net['nodes']:
            patch = node.get('geometry_patch')
            if patch is None or not 0 <= patch < owners or not np.array_equal(xyz[patch], node['xyz']):
                raise Fault(409, 'PATH_GEOMETRY', '节点位置与对应源片区中心不一致')
            nodes.append({'id': node['id'], 'patch': patch, 'medium': node['role'],
                          'indices': (centers[patch] + origin).tolist()})
    edges = []
    for link in net['links']:
        a, b = link['a'], link['b']
        for kind, field in (('flow', 'Tflow'), ('exchange', 'Tex')):
            if link[field] > 0:
                edges.append({'id': f'{kind}:{a}:{b}', 'a': a, 'b': b, 'kind': kind})
    return {'nodes': nodes, 'edges': edges, 'coordinate_domain': 'native_index',
            'spatial_basis': 'registered_geometry_patch_centers'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('labels', type=Path)
    parser.add_argument('index', type=Path)
    parser.add_argument('--workspace', type=Path, default=DEFAULT_STATE)
    parser.add_argument('--project', required=True)
    parser.add_argument('--model', required=True)
    args = parser.parse_args()
    print(text_json(register_geometry(Store(args.workspace), args.project, args.model, args.labels, args.index)), end='')


if __name__ == '__main__':
    main()
