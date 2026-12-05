"""Read registered path vertices in a validated, versioned seismic volume."""

import math

import numpy as np

from datahub.seismic import raw_native
from datahub.store import current
from .path_geometry import geometry_result
from .path_results import VERTICES, path_result
from .store import Fault


FAULT_OFFSETS = {'IL': 'i-1', 'XL': 'j+10', 'k': 'k+4'}


def attribute_profile(db, path, reference, key):
    audit = db.meta['mapping']
    c_grid = db.attrs[reference['attribute']]
    if (reference['attribute'] != 'C' or
            audit['reference_shape'] != reference['shape'] or
            any(c_grid[name] != reference[name] for name in ('origin', 'shape', 'native_sha256')) or
            audit['source_sha256'].get('C') != reference['native_sha256']):
        raise ValueError('通道参考网格与已登记地震源不一致')
    attribute = db.attrs[key]
    if audit['source_sha256'].get(key) != attribute['native_sha256']:
        raise ValueError('地震属性摘要与空间核验记录不一致')
    origin = np.asarray(attribute['origin'], dtype=np.int64)
    shape = np.asarray(attribute['shape'], dtype=np.int64)
    offset = np.zeros(3, dtype=np.int64)
    if key == 'D':
        offset[2] = 4
        local_offset = np.asarray(reference['origin']) - origin + offset
        if (audit['fault_indices_for_reference'] != FAULT_OFFSETS or
                audit['fault_hole']['IL'] + 1 != origin[0] or
                local_offset.tolist() != [-1, 10, 4]):
            raise ValueError('断裂属性的原生轴偏移与登记记录不一致')
    elif attribute['origin'] != reference['origin'] or attribute['shape'] != reference['shape']:
        raise ValueError('地震属性与通道参考网格的起点或大小不同')

    indices = np.asarray(path['indices'], dtype=np.int64)
    target = indices + offset
    local = target - origin
    inside = np.all((local >= 0) & (local < shape), axis=1)
    values = np.full(len(indices), np.nan)
    source = None
    if inside.any():
        samples, source = raw_native(db, attribute, tuple(local[inside].T))
        values[inside] = samples
    records = []
    for i, (p, q, within, sample) in enumerate(zip(indices, target, inside, values)):
        finite = math.isfinite(sample)
        quality = 'valid'
        if not within:
            quality = 'outside_native_grid'
        elif not finite:
            quality = 'missing'
        elif key == 'M' and sample < 0:
            quality = 'suspect_negative'
        records.append({'step': i, 'indices': p.tolist(), 'native_indices': q.tolist() if within else None,
                        'value': float(sample) if finite else None, 'qc': quality})
    return {'path_id': path['id'], 'attribute_id': key, 'name': attribute['name'],
            'native_grid': {name: attribute[name] for name in ('origin', 'shape', 'native_sha256')},
            'native_offset': offset.tolist(), 'axis_order': ['IL', 'XL', 'k'],
            'source': source, 'registration': audit['detail'], 'samples': records}


def path_attribute(store, project, model_id, query):
    if store.project(project)['dataset'] != 'yingmai':
        raise Fault(409, 'PATH_ATTRIBUTE', '当前项目没有对应的现场地震数据集')
    dataset = path_result(store, project, model_id)
    identity = {'project_id': project, 'model_id': model_id}
    if not dataset['available']:
        return {'available': False, **identity, 'message': dataset['message']}
    selected = next((path for path in dataset['paths'] if path['id'] == query.get('path_id')), None)
    if selected is None:
        raise Fault(422, 'PATH_ATTRIBUTE', '路径不属于当前模型版本')
    key = query.get('attr', 'C')
    if key not in ('D','F','C','V','P','M','I','R'):
        raise Fault(422, 'PATH_ATTRIBUTE', '未登记的地震属性')
    grid = geometry_result(store, project, model_id, {'metadata':'true'}, paths=dataset)
    if not grid['available']:
        return {'available': False, **identity, 'message': '当前路径没有登记参考网格'}
    try:
        profile = attribute_profile(current(), selected, grid['seismic_grid'], key)
    except (OSError, KeyError, ValueError, IndexError) as error:
        raise Fault(409, 'PATH_ATTRIBUTE', str(error)) from error
    return {'available': True, **identity, 'reference_grid': grid['seismic_grid'],
            'coordinate_status': dataset['coordinate_status'], 'path_source': dataset['files'][VERTICES], **profile}
