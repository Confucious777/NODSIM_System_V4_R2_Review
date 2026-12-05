"""Compare V4 display inputs with the original classified voxels and archived path vertices."""

import argparse
import csv
import hashlib
import json
from pathlib import Path
from statistics import median
from time import perf_counter
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import ProxyHandler, build_opener

import numpy as np


PLANES = {'IL-XL': (0, 1), 'IL-k': (0, 2), 'XL-k': (1, 2)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('labels', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--well-csv', type=Path)
    parser.add_argument('--base', default='http://127.0.0.1:8894')
    parser.add_argument('--model', default='yingmai-s04-prior-4ca3eaa0f98c')
    args = parser.parse_args()
    root = urlsplit(args.base)
    if root.scheme != 'http' or root.hostname != '127.0.0.1' or root.path not in ('', '/'):
        parser.error('Pass a local validation instance')
    endpoint = args.base.rstrip('/') + '/api/v1/models/' + args.model
    opener = build_opener(ProxyHandler({}))

    def get(resource, **parameters):
        start = perf_counter()
        with opener.open(endpoint + resource + '?' + urlencode({'project_id': 'yingmai', **parameters}), timeout=20) as response:
            raw = response.read()
        return json.loads(raw), len(raw), (perf_counter()-start)*1000

    actual, vertex_bytes, latency = get('/paths')
    assert actual['available']
    observed = {}
    with (args.source / '路径三维坐标.csv').open(encoding='utf-8-sig', newline='') as stream:
        for row in csv.DictReader(stream):
            key = '/'.join(row[field] for field in ('起点井', '终点井', '类型'))
            observed.setdefault(key, []).append(row)
    assert len(observed) == len(actual['paths'])
    volume = np.load(args.labels, mmap_mode='r', allow_pickle=False)
    metadata, _, _ = get('/path-geometry', metadata='true')
    origin = np.asarray(metadata['seismic_grid']['origin'])
    assert tuple(metadata['seismic_grid']['shape']) == volume.shape
    total = 0
    for path in actual['paths']:
        reference = observed[path['id']]
        indices = [[int(row[k]) for k in ('Inline', 'Crossline', '样点索引')] for row in reference]
        xyz = [[float(row[k]) for k in ('X_m', 'Y_m', '名义深度_m')] for row in reference]
        pixels = np.asarray(indices) - origin
        np.testing.assert_array_equal(path['indices'], indices)
        np.testing.assert_array_equal(path['nominal_xyz_m'], xyz)
        np.testing.assert_array_equal(volume[tuple(pixels.T)] - 1, path['patches'])
        np.testing.assert_array_equal([int(row['NODSIM节点']) for row in reference], path['nodes'])
        contacts = path['completion_contacts']
        assert [row['id'] for row in contacts] == path['completion_pieces']
        assert [row['indices'] for row in contacts] == [indices[0], indices[-1]]
        total += len(reference)
    report = {'model': args.model, 'vertices': total, 'paths': len(observed), 'path_response_bytes': vertex_bytes,
              'path_latency_ms': round(latency, 1), 'geometry_by_plane': {}}
    tile = 48
    location = {}
    for path in actual['paths']:
        for patch, point in zip(path['patches'], path['indices']):
            location.setdefault(patch, (np.asarray(point) - origin)//tile*tile)
    for plane, dimensions in PLANES.items():
        spans = [get('/path-geometry', plane=plane, network='true', background='true') for _ in range(3)]
        data, size, _ = spans[-1]
        assert data['available'] and data['plane'] == plane and data['points_displayed'] <= 20000
        assert len(data['network']['nodes']) == 48 and len(data['network']['edges']) == 44
        for patch in data['patches']:
            identifier = patch['patch']
            corner = location[identifier]
            extent = np.minimum(corner+tile, volume.shape)
            window = volume[tuple(slice(a,b) for a,b in zip(corner,extent))]
            all_voxels = np.argwhere(window == identifier+1) + corner + origin
            assert len(all_voxels) == patch['voxel_count']
            np.testing.assert_array_equal(np.unique(all_voxels[:,dimensions],axis=0), patch['occupancy'])
            shown = np.asarray(patch['points']) - origin
            assert np.all(volume[tuple(shown.T)] == identifier+1)
        background = data['background']
        assert background['assignment'] == 'unassigned'
        points = np.asarray(background['points']) - origin
        np.testing.assert_array_equal(volume[tuple(points.T)]-1, background['patch_ids'])
        assert not set(background['patch_ids']).intersection(location)
        report['geometry_by_plane'][plane] = {'patches': len(data['patches']), 'voxels': data['voxel_count'],
              'background_voxels': background['voxel_count'], 'background_render_points': background['render_points'],
              'render_points': data['points_displayed'], 'response_bytes': size,
              'median_latency_ms_3_calls': round(median(x[2] for x in spans), 1)}
    try:
        get('/path-geometry', plane='IL-XL', selection='other-model/unknown/path')
    except HTTPError as error:
        assert error.code == 422
    else:
        raise AssertionError('Invalid foreign path ID was accepted')
    if args.well_csv:
        tracks, size, latency = get('/path-wells')
        expected = {key: [] for path in actual['paths'] for key in (path['well_a'], path['well_b'])}
        with args.well_csv.open(encoding='utf-8-sig', newline='') as stream:
            for row in csv.DictReader(stream):
                if row['well'] not in expected:
                    continue
                xy = [row['inline_fractional'].strip(), row['crossline_fractional'].strip()]
                expected[row['well']].append({'md': float(row['md_deck']),
                    'plan': [float(value) for value in xy] if all(xy) else None,
                    'deck_xyz_m': [float(row[key]) for key in ('x_deck', 'y_deck', 'z_deck')]})
        assert tracks['source']['sha256'] == hashlib.sha256(args.well_csv.read_bytes()).hexdigest()
        assert tracks['source']['size_bytes'] == args.well_csv.stat().st_size
        assert {track['id'] for track in tracks['tracks']} == set(expected)
        for track in tracks['tracks']:
            assert track['samples'] == sorted(expected[track['id']], key=lambda point: point['md'])
        first = actual['paths'][0]
        filtered, _, _ = get('/path-wells', selection=first['id'])
        assert {track['id'] for track in filtered['tracks']} == {first['well_a'], first['well_b']}
        report['well_tracks'] = {'wells': len(expected), 'samples': sum(map(len, expected.values())),
            'source': tracks['source'], 'plan_axes': tracks['plan_axes'],
            'engineering_axes': tracks['engineering_axes'], 'coordinate_status': tracks['coordinate_status'],
            'response_bytes': size, 'latency_ms': round(latency, 1)}
    report['passed'] = True
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n', encoding='utf8')
    print(json.dumps(report, ensure_ascii=False))


if __name__ == '__main__':
    main()
