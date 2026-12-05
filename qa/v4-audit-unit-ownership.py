"""Compare archived class and owner grids with the six ROI graphs and the local API."""

import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from urllib.request import build_opener, ProxyHandler
from zipfile import ZipFile

import numpy as np


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE = ROOT / 'handoff/07_原始交接资料/Seismic_NODSIM_V1.3_英买完整图件_轻量查看包.zip'
ROIS = ('central', 'fault_track', 'cave_peak')
CLASSES = ('unassigned', 'C', 'F', 'M_v', 'M_matrix')


def load_model(archive, model, registered):
    prefix = f'04_candidates/{model}/'
    sources = {}

    def read(name):
        member = prefix + name
        raw = archive.read(member)
        sources['legacy/' + member] = {'sha256': hashlib.sha256(raw).hexdigest(), 'bytes': len(raw)}
        return np.load(io.BytesIO(raw), allow_pickle=False)

    owners = read('labels.npy')
    classes = read('classes.npy')
    with read('nodes.npz') as nodes:
        kinds = nodes['node_type']
        voxel_counts = nodes['n_voxels']
    assert owners.shape == tuple(registered['shape']) == classes.shape, model
    assert np.issubdtype(owners.dtype, np.integer) and np.issubdtype(classes.dtype, np.integer), model
    assert owners.min() >= 0 and owners.max() <= len(kinds), model
    assert len(kinds) == registered['counts']['nodes'] and ((kinds >= 1) & (kinds <= 4)).all(), model
    assert np.array_equal(classes, np.r_[0, kinds][owners]), model
    counts = np.bincount(owners.ravel(), minlength=len(kinds) + 1)
    assert np.array_equal(counts[1:], voxel_counts), model
    assert counts[1:].sum() == registered['counts']['assigned'], model
    kind_volumes = np.bincount(classes.ravel(), minlength=len(CLASSES))
    kind_nodes = np.bincount(kinds, minlength=len(CLASSES))
    for i, name in enumerate(CLASSES[1:], 1):
        assert registered['counts'][name] in (int(kind_nodes[i]), None), (model, name)
    result = {
        'origin_il_xl_k': registered['origin'], 'shape_il_xl_k': list(owners.shape),
        'grid_samples': int(owners.size), 'assigned_samples': int(counts[1:].sum()),
        'nodes': {name: int(kind_nodes[i]) for i, name in enumerate(CLASSES[1:], 1)},
        'voxel_classes': {name: int(kind_volumes[i]) for i, name in enumerate(CLASSES)},
        'matrix_registry_count': registered['counts']['M_matrix'], 'sources': sources,
    }
    return owners, classes, kinds, result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--base', default='http://127.0.0.1:8894')
    parser.add_argument('--source', type=Path, default=DEFAULT_SOURCE)
    parser.add_argument('--comparison-csv', type=Path)
    args = parser.parse_args()
    endpoint = urlsplit(args.base)
    if endpoint.scheme != 'http' or endpoint.hostname != '127.0.0.1' or endpoint.path not in ('', '/'):
        parser.error('Use the local NODSIM instance')
    api_root = args.base.rstrip('/') + '/api/v1'
    client = build_opener(ProxyHandler({}))

    def get(resource, **params):
        url = api_root + resource + '?' + urlencode({'project_id': 'yingmai', **params})
        with client.open(url, timeout=30) as response:
            return json.load(response)

    assert Path(get('/health')['project_root']).resolve() == ROOT
    catalog = get('/data/catalog')
    registered = {row['id']: row for row in catalog['models']}
    result = {'archive': args.source.name, 'catalog_generation': catalog['generation'], 'models': {}, 'mapping': {}}
    with args.source.open('rb') as stream:
        result['archive_sha256'] = hashlib.file_digest(stream, 'sha256').hexdigest()
    with ZipFile(args.source) as archive:
        for roi in ROIS:
            fine, coarse = (f'{roi}__{suffix}' for suffix in ('baseline', 'block16'))
            fa, fc, fk, result['models'][fine] = load_model(archive, fine, registered[fine])
            ca, cc, ck, result['models'][coarse] = load_model(archive, coarse, registered[coarse])
            assert fa.shape == ca.shape and registered[fine]['origin'] == registered[coarse]['origin'], roi
            assert np.array_equal(fc, cc), roi
            if args.comparison_csv:
                exported = args.comparison_csv / f'{roi}_voxel_ownership.csv'
                with exported.open(newline='', encoding='utf-8-sig') as source:
                    rows = list(csv.DictReader(source))
                assert rows and all(row['coordinate_domain'] == 'native_index' and row['roi'] == roi and
                                    row['coarse_model'] == coarse and row['fine_model'] == fine for row in rows), roi
                selected_labels = {int(row['coarse_label']) for row in rows}
                assert len(selected_labels) == 1, roi
                (owner,) = selected_labels
                indices = np.argwhere(ca == owner)
                original_labels = fa[tuple(indices.T)]
                csv_coordinates = [[int(row[key]) for key in ('il', 'xl', 'k')] for row in rows]
                np.testing.assert_array_equal(csv_coordinates, indices+registered[coarse]['origin'], err_msg=roi)
                np.testing.assert_array_equal([int(row['fine_label']) for row in rows], original_labels, err_msg=roi)
                result.setdefault('comparison_csv', {})[roi] = {'owner':owner,'rows':len(rows),'fine_model':fine,
                                                                  'coarse_model':coarse,'matches_original_labels':True}
            pair_types, pair_counts = np.unique(
                np.column_stack((ca[cc == 3], fa[fc == 3])), return_counts=True, axis=0
            )
            assert (ck[pair_types[:, 0] - 1] == 3).all() and (fk[pair_types[:, 1] - 1] == 3).all(), roi
            assert int(pair_counts.sum()) == result['models'][coarse]['voxel_classes']['M_v'], roi
            assert len(np.unique(pair_types[:, 0])) == int((ck == 3).sum()), roi
            assert len(np.unique(pair_types[:, 1])) == int((fk == 3).sum()), roi

            sample_scene = get('/data/scene', view='units', roi=roi, kind='M_v', limit=200)
            assert sample_scene['model'] == coarse and sample_scene['node'] > 0 and sample_scene['layers'], roi
            selected = sample_scene['node']
            selected_cells = np.argwhere(ca == selected) + registered[coarse]['origin']
            overlap = [{'label': int(target), 'voxels': int(count)}
                       for (owner, target), count in zip(pair_types, pair_counts, strict=True) if owner == selected]
            for offset in sorted({0, max(0, len(selected_cells) - 13)}):
                reported = get('/data/ownership', model=coarse, id=selected, other=fine, limit=13, offset=offset)
                assert reported['source'] == f'legacy/04_candidates/{coarse}/labels.npy', roi
                assert reported['total'] == len(selected_cells) and reported['overlap']['items'] == overlap, roi
                assert reported['items'] == selected_cells[offset:offset + 13].tolist(), roi
            detail = get('/data/node', model=coarse, id=selected)
            assert detail['physical_status'] == 'index_only' and detail['pv'] is None, roi
            matrix_scene = get('/data/scene', view='units', roi=roi, kind='M_matrix', limit=200)
            assert not matrix_scene['layers'] and matrix_scene['status'] == 'blocked_data', roi
            result['mapping'][roi] = {
                'same_index_domain': True, 'class_disagreements': 0, 'pore_voxels_mapped': int(pair_counts.sum()),
                'pore_owner_pairs': len(pair_types), 'coarse_model': coarse, 'fine_model': fine,
                'checked_api_node': selected, 'checked_api_voxels': len(selected_cells), 'checked_api_overlap': overlap,
                'physical_status': detail['physical_status'], 'matrix_api_state': matrix_scene['status'],
            }
    result['passed'] = True
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({
        'variants': len(result['models']), 'checked_grid_samples': sum(row['grid_samples'] for row in result['models'].values()),
        'pore_voxels_mapped': sum(row['pore_voxels_mapped'] for row in result['mapping'].values()), 'passed': True,
    }))


if __name__ == '__main__':
    main()
