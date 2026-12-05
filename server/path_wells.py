"""Read versioned well tracks for the wells in registered interwell paths."""

import csv
import io
import math

from . import scientific_models
from .path_results import path_result, read_csv_source, source_pin
from .store import Fault


REQUIRED = {'well', 'md_deck', 'x_deck', 'y_deck', 'z_deck', 'inline_fractional',
            'crossline_fractional', 'vertical_status'}


def parse_well_tracks(text, well_ids):
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames or len(reader.fieldnames) != len(set(reader.fieldnames)) or not REQUIRED <= set(reader.fieldnames):
        raise ValueError('井轨迹源表缺少必需列或列名重复')
    tracks = {well: {'id': well, 'samples': [], 'vertical_status': set()} for well in sorted(well_ids)}
    for row in reader:
        well = row.get('well')
        if well not in tracks:
            continue
        if None in row or any(row[key] is None for key in REQUIRED):
            raise ValueError(f'井轨迹第 {reader.line_num} 行不完整')
        track = tracks[well]
        md = float(row['md_deck'])
        deck = [float(row[axis]) for axis in ('x_deck', 'y_deck', 'z_deck')]
        plan_fields = [row['inline_fractional'].strip(), row['crossline_fractional'].strip()]
        plan = [float(value) for value in plan_fields] if all(plan_fields) else None
        if md < 0 or not all(math.isfinite(value) for value in [md, *deck, *(plan or [])]):
            raise ValueError(f'井 {well} 的轨迹坐标或测深无效')
        track['samples'].append({'md': md, 'plan': plan, 'deck_xyz_m': deck})
        track['vertical_status'].add(row['vertical_status'] or 'unknown')
    result = []
    for track in tracks.values():
        if not track['samples']:
            continue
        track['samples'].sort(key=lambda station: station['md'])
        measured = [station['md'] for station in track['samples']]
        if len(set(measured)) != len(measured):
            raise ValueError(f'井 {track["id"]} 有重复的测深记录')
        track['vertical_status'] = sorted(track['vertical_status'])
        result.append(track)
    return result


def path_wells(store, project, model_id, query):
    model = store.obj(model_id, 'models', project)
    dataset = path_result(store, project, model_id)
    identity = {'project_id': project, 'model_id': model_id}
    binding = model.get('artifact_bindings', {}).get('well_trajectory')
    if not dataset['available'] or binding is None:
        return {'available': False, **identity, 'message': '当前版本未登记同源井轨迹'}
    all_paths = {path['id']: path for path in dataset['paths']}
    wanted = set(query.get('selection', '').split('|')) - {''}
    if not wanted <= set(all_paths):
        raise Fault(422, 'PATH_WELLS', '路径不属于当前模型版本')
    selection = [all_paths[key] for key in sorted(wanted or set(all_paths))]
    wells = {path[key] for path in selection for key in ('well_a', 'well_b')}
    try:
        source = scientific_models.artifact_path(store, model, 'well_trajectory')
        raw = read_csv_source(source)
        pin = source_pin(source.name, raw)
        if pin['sha256'] != binding['sha256'] or pin['size_bytes'] != binding['size_bytes']:
            raise ValueError('井轨迹摘要与登记记录不一致')
        tracks = parse_well_tracks(raw.decode('utf-8-sig'), wells)
    except (OSError, KeyError, ValueError) as error:
        raise Fault(409, 'PATH_WELLS', str(error)) from error
    return {'available': True, **identity, 'source': pin, 'plan_axes': ['IL', 'XL'],
            'engineering_axes': ['X (m)', 'Y (m)', 'Z (m)'], 'paths': [path['id'] for path in selection],
            'coordinate_status': dataset['coordinate_status'], 'tracks': tracks,
            'missing_wells': sorted(wells - {track['id'] for track in tracks})}
