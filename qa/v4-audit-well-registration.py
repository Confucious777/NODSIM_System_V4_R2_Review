"""Verify the published well, track, completion and source-piece records for Yingmai."""

import argparse
import csv
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
from math import isclose, isfinite
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from urllib.request import build_opener, ProxyHandler

import numpy as np

from core.registry import ASSETS

MODEL = 'yingmai-s04-prior-4ca3eaa0f98c'
LEDGER = 'seismic_examples_yingmai_builder_inputs_open_completion_geometry_csv'


def csv_table(binary):
    return list(csv.DictReader(io.StringIO(binary.decode('utf-8-sig'), newline='')))


def near(actual, expected):
    return isclose(float(actual), float(expected), rel_tol=1e-10, abs_tol=1e-7)


def layer_rows(layer, width):
    ids, values = layer['ids'], layer['xyz']
    assert len(ids) == len(set(ids)) and len(values) == width*len(ids)
    return {key: values[i*width:(i+1)*width] for i, key in enumerate(ids)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--base', default='http://127.0.0.1:8894')
    args = parser.parse_args()
    endpoint = urlsplit(args.base)
    if endpoint.scheme != 'http' or endpoint.hostname != '127.0.0.1' or endpoint.path not in ('', '/'):
        parser.error('Use the local NODSIM instance')
    api_root = args.base.rstrip('/') + '/api/v1'
    model_route = '/models/' + MODEL

    def read(resource, **params):
        query = urlencode({'project_id': 'yingmai', **params})
        client = build_opener(ProxyHandler({}))
        with client.open(api_root+resource+'?'+query, timeout=30) as response:
            return response.read()

    host = json.loads(read('/health'))
    root = Path(__file__).resolve().parents[1]
    assert Path(host['project_root']).resolve() == root
    view = json.loads(read(model_route+'/scientific'))
    model = view['model']
    assert model['id'] == MODEL and model['project_id'] == 'yingmai' and view['scene']['model'] == MODEL
    bindings = {}
    raw = {}
    for role in ('network', 'well_trajectory', 'well_registration', 'completion_trace', 'source_mapping'):
        raw[role] = read(model_route+'/field-files/'+role)
        pin = model['artifact_bindings'][role]
        observed = hashlib.sha256(raw[role]).hexdigest()
        assert observed == pin['sha256'] and len(raw[role]) == pin['size_bytes']
        bindings[role] = {'file': pin['relative_path'], 'sha256': observed}
    network = json.loads(raw['network'])
    wells = network['wells']
    assert len(wells) == len(set(wells))
    assert network['coordinate_status'] == model['coordinate_status']
    points = csv_table(raw['well_trajectory'])
    registration = {row['well']: row for row in csv_table(raw['well_registration'])}
    trace = {row['completion_id']: row for row in csv_table(raw['completion_trace'])}
    assert set(registration) == set(wells) == {row['well'] for row in points}
    assert set(trace) == {item['id'] for item in network['completions']}
    well_segments = defaultdict(list)
    for item in network['completions']:
        well_segments[item['well']].append(item)
    tracks = defaultdict(list)
    for row in points:
        xyz = [float(row[f'{key}_deck']) for key in 'xyz']
        md = float(row['md_deck'])
        plan = [float(row[key]) for key in ('inline_fractional', 'crossline_fractional')]
        assert all(isfinite(value) for value in [md, *xyz, *plan]) and md >= 0
        tracks[row['well']].append((md, xyz, row['vertical_status']))

    layers = {row['name']: row for row in view['scene']['layers']}
    engineering_tracks = layer_rows(layers['track'], 6)
    engineering_completions = layer_rows(layers['completion'], 6)
    markers = layer_rows(layers['W · 井'], 3)
    assert set(markers) == set(wells)
    assert set(engineering_completions) == set(trace)
    top = min(row['xyz'][2] for row in network['nodes']) - 250
    base = max(row['xyz'][2] for row in network['nodes']) + 250
    expected_lines = {}
    well_checks = []
    for well in wells:
        rows = sorted(tracks[well])
        assert len(rows) == len({row[0] for row in rows}) and len(rows) > 1
        segments = well_segments[well]
        assert len(segments) == int(registration[well]['network_completion_count']) > 0
        assert near(sum(item['md_out']-item['md_in'] for item in segments), registration[well]['network_supported_md_m'])
        assert markers[well] == segments[0]['xyz_in']
        lines = 0
        for index, (a, b) in enumerate(zip(rows, rows[1:])):
            if min(a[1][2], b[1][2]) <= base and max(a[1][2], b[1][2]) >= top:
                expected_lines[f'轨迹:{well}:{index}'] = [*a[1], *b[1]]
                lines += 1
        well_checks.append({'well': well, 'trajectory_stations': len(rows), 'visible_segments': lines,
                            'completions': len(segments), 'vertical_status': registration[well]['vertical_status']})
    assert engineering_tracks == expected_lines

    asset = ASSETS[LEDGER]
    source = (root/asset['path']).resolve(strict=True)
    assert source.is_relative_to(root)
    original = source.read_bytes()
    ledger_hash = hashlib.sha256(original).hexdigest()
    assert ledger_hash == asset['sha256'] and len(original) == asset['size_bytes']
    ledger = {int(row['piece']): row for row in csv_table(original)}
    with np.load(io.BytesIO(raw['source_mapping']), allow_pickle=False) as arrays:
        owners = arrays['owner']
        patches = arrays['geometry_patch']
        assert len(patches) == len(owners)
        assert len(np.unique(patches)) == len(patches)
    assignment = dict(zip(patches.tolist(), owners.tolist()))
    assert set(assignment.values()) - {-1} <= {item['id'] for item in network['nodes']}

    def verify_segment(item):
        key = item['id']
        item_csv = trace[key]
        if 'WI' in item:
            assert near(item_csv['WI_ref'], item['WI'])
        assert engineering_completions[key] == [*item['xyz_in'], *item['xyz_out']]
        assert item_csv['well'] == item['well'] and int(item_csv['node']) == item['node']
        assert str(item['schedule_line']) == item_csv['source_schedule_line']
        assert near(item_csv['md_in'], item['md_in']) and near(item_csv['md_out'], item['md_out'])
        assert near(item_csv['supported_md_m'], item['md_out']-item['md_in'])
        info = json.loads(read(model_route+'/scientific', id=key, detail='completion_source'))
        assert info['model_id'] == MODEL and info['completion_id'] == key and info['node'] == item['node']
        assert info['well'] == item['well'] and info['coordinate_status'] == item['coordinate_status']
        assert info['ledger_sha256'] == ledger_hash
        assert info['mapping_sha256'] == bindings['source_mapping']['sha256']
        assert [row['piece'] for row in info['pieces']] == item['pieces']
        assert int(item_csv['geometric_pieces']) == len(info['pieces'])
        cursor = item['md_in']
        for piece in info['pieces']:
            row = ledger[piece['piece']]
            assert row['well'] == item['well'] and row['schedule_line'] == str(item['schedule_line'])
            assert piece['indices'] == [int(row[axis]) for axis in ('inline','crossline','k')]
            assert piece['patch'] == int(row['patch']) and assignment[piece['patch']] == item['node']
            assert piece['coordinate_status'] == row['status']
            assert near(cursor, piece['md_in']) and near(row['md_in'], piece['md_in'])
            assert near(row['md_out'], piece['md_out']) and piece['md_out'] > piece['md_in']
            cursor = piece['md_out']
        assert near(cursor, item['md_out'])
        return len(info['pieces'])

    with ThreadPoolExecutor(max_workers=4) as worker:
        pieces = sum(worker.map(verify_segment, network['completions']))
    result = {'base': args.base, 'model': MODEL, 'coordinate_domain': view['scene']['domain'],
              'coordinate_status': model['coordinate_status'], 'bindings': bindings,
              'ledger': {'file': source.name, 'sha256': ledger_hash}, 'wells': len(wells),
              'trajectory_stations': len(points), 'visible_track_segments': len(engineering_tracks),
              'completion_records': len(trace), 'source_pieces': pieces, 'well_checks': well_checks, 'passed': True}
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    print(json.dumps({key: value for key, value in result.items() if key not in ('bindings','well_checks')}, ensure_ascii=False))


if __name__ == '__main__':
    main()
