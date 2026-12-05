"""Validate displayed scientific arrays against their registered axes."""

from contextlib import contextmanager
from threading import Lock
from types import MappingProxyType
from zipfile import BadZipFile, ZipFile

import numpy as np

from .store import Fault


PHASES = ['water', 'oil', 'gas']
FIELDS = {'pressure': ('pressure', None, 'MPa'),
          'oil': ('saturation', 1, '1'), 'water': ('saturation', 0, '1'), 'gas': ('saturation', 2, '1')}
SATURATION_TOLERANCE = 1e-6

_DYNAMIC_KEYS = ('day', 'pressure', 'saturation', 'edge_index', 'completion_nodes',
                 'edge_phase_rate', 'exchange_phase_rate', 'completion_phase_rate', 'well_bhp', 'well_rate')
_DYNAMIC_CACHE_LIMIT = 64 * 1024**2
_playback_lock = Lock()
_playback_snapshot = (None, None)


def _archive_signature(path):
    info = path.stat()
    return path, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _decode_playback_arrays(path):
    wanted = {key + '.npy' for key in _DYNAMIC_KEYS}
    with ZipFile(path) as archive:
        size = sum(item.file_size for item in archive.infolist() if item.filename in wanted)
    if size > _DYNAMIC_CACHE_LIMIT:
        return None
    try:
        with np.load(path, allow_pickle=False) as archive:
            arrays = {key: archive[key] for key in _DYNAMIC_KEYS if key in archive.files}
    except (ValueError, BadZipFile, EOFError):
        # Preserve per-field read errors if a member fails during eager decoding.
        return None
    for array in arrays.values():
        array.flags.writeable = False
    return MappingProxyType(arrays)


@contextmanager
def playback_arrays(path):
    """Share the latest bounded, decoded archive across requests for different fields."""
    global _playback_snapshot
    with _playback_lock:
        signature = _archive_signature(path)
        if _playback_snapshot[0] != signature:
            _playback_snapshot = (None, None)
            arrays = _decode_playback_arrays(path)
            if _archive_signature(path) != signature:
                raise Fault(409, 'SCIENTIFIC_VIEW', '动态成果文件在读取期间变化')
            _playback_snapshot = (signature, arrays)
        cached = _playback_snapshot[1]
    if cached is not None:
        yield cached
    else:
        with np.load(path, allow_pickle=False) as arrays:
            yield arrays


def require(condition, message):
    if not condition:
        raise Fault(409, 'SCIENTIFIC_VIEW', message)


def real_array(arrays, key, shape=None):
    try:
        array = np.asarray(arrays[key])
    except (KeyError, ValueError) as error:
        raise Fault(409, 'SCIENTIFIC_VIEW', f'成果数组 {key} 缺失或无法读取') from error
    require(array.dtype.kind in 'fiu', f'成果数组 {key} 须为实数')
    require(shape is None or array.shape == shape, f'成果数组 {key} 与登记轴形状不一致')
    require(not np.isinf(array).any(), f'成果数组 {key} 含无穷值')
    return array


def time_axis(arrays):
    days = real_array(arrays, 'day')
    require(days.ndim == 1 and len(days) > 0 and np.isfinite(days).all()
            and np.all(days[1:] > days[:-1]), '成果时间轴须包含严格递增的有限时刻')
    return days


def display_field(arrays, axes, field):
    key, component, unit = FIELDS[field]
    if key not in arrays:
        raise Fault(404, 'SCIENTIFIC_FIELD_MISSING', '任务未发布该变量')
    days = time_axis(arrays)
    ids = axes.get('node_ids')
    require(isinstance(ids, list) and bool(ids) and all(type(node) is int for node in ids)
            and len(ids) == len(set(ids)), '储集单元轴无效或含重复编号')
    shape = (len(days), len(ids))
    if component is None:
        values = real_array(arrays, key, shape)
        present = values[np.isfinite(values)]
        require(np.all(present > 0), '动态压力必须为正值')
        scale = [float(present.min()), float(present.max())] if present.size else None
    else:
        require(axes.get('phases') == PHASES, '已登记的饱和度相态轴不一致')
        saturation = real_array(arrays, key, (*shape, len(PHASES)))
        present = saturation[np.isfinite(saturation)]
        tol = SATURATION_TOLERANCE
        require(np.all((present >= -tol) & (present <= 1+tol)), '饱和度超出允许的数值范围')
        totals = np.nansum(saturation, axis=2)
        complete = np.isfinite(saturation).all(axis=2)
        require(np.all(totals <= 1+tol) and np.all(np.abs(totals[complete]-1) <= tol), '三相饱和度不闭合')
        values = saturation[:, :, component]
        scale = [0, 1] if np.isfinite(values).any() else None
    if scale is None:
        raise Fault(404, 'SCIENTIFIC_FIELD_MISSING', '任务没有该变量的有效样点')
    return days, values, unit, scale


def inventory_fields(arrays, axes):
    """Use published PV and oil-component concentrations over the registered time axis."""
    days, oil_saturation, _, saturation_range = display_field(arrays, axes, 'oil')
    require(axes.get('components') == PHASES, '已登记的库存组分轴不一致')
    pv = real_array(arrays, 'pv', oil_saturation.shape)
    concentration = real_array(arrays, 'component_concentration', (*pv.shape, len(PHASES)))[:, :, 1]
    require(not (pv < 0).any() and not (concentration < 0).any(), '孔隙体积和油组分浓度须为非负数')
    with np.errstate(over='ignore', invalid='ignore'):
        amounts = pv * concentration
    require(not np.isinf(amounts).any(), '油组分库存超出数值范围')
    known = amounts[np.isfinite(amounts)]
    require(known.size > 0, '任务没有已发布的有效油组分库存')
    return days, pv, amounts, oil_saturation, {'oil_component_sm3': [0, float(known.max())],
                                               'oil_saturation': saturation_range}


def displayed_flux(arrays, axes, network, steps, step):
    require([node['id'] for node in network['nodes']] == axes.get('node_ids'), '计算网络与储集单元轴不一致')
    edges = [[edge['a'], edge['b']] for edge in network['links']]
    require(edges == axes.get('edge_endpoints'), '计算网络与边轴不一致')
    edge_index = real_array(arrays, 'edge_index')
    if not edges and edge_index.size == 0:
        edge_index = edge_index.reshape(0, 2)
    require(edge_index.dtype.kind in 'iu' and np.array_equal(edge_index, np.asarray(edges).reshape(-1, 2)),
            '成果边编号与登记轴不一致')
    wells = network['wells']
    completions = {record['id']: record for record in network['completions']}
    completion_ids = axes.get('completion_ids', [])
    require(len(completion_ids) == len(completions) and set(completion_ids) == set(completions)
            and wells == axes.get('well_names') and
            [completions[key]['well'] for key in completion_ids] == axes.get('completion_wells'),
            '计算网络与完井或井轴不一致')
    require(np.array_equal(real_array(arrays, 'completion_nodes', (len(completion_ids),)),
                           [completions[key]['node'] for key in completion_ids]), '完井宿主节点与登记轴不一致')
    require(axes.get('phases') == PHASES and axes.get('components') == PHASES, '相态或组分轴与发布契约不一致')
    shape = {'edge_phase_rate': (steps, len(edges), len(PHASES)),
             'exchange_phase_rate': (steps, len(edges), len(PHASES)),
             'completion_phase_rate': (steps, len(completions), len(PHASES)),
             'well_bhp': (steps, len(wells)), 'well_rate': (steps, len(wells), len(PHASES))}
    return {key: real_array(arrays, key, axes_shape)[step] for key, axes_shape in shape.items()}
