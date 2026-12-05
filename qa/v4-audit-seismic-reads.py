"""Check real seismic slice and volume preview samples against registered NPY cubes."""

import argparse
import json
from math import prod
from pathlib import Path
from statistics import median
from time import perf_counter
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import build_opener, ProxyHandler

import numpy as np

from datahub.store import current

ATTRIBUTES = 'DFCVPMIR'
AXES = {'inline': (0, 2, 1), 'crossline': (1, 2, 0), 'horizontal': (2, 0, 1)}
NAMES = ('IL', 'XL', 'k')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--base', default='http://127.0.0.1:8894')
    args = parser.parse_args()
    endpoint = urlsplit(args.base)
    if endpoint.scheme != 'http' or endpoint.hostname != '127.0.0.1' or endpoint.path not in ('', '/'):
        parser.error('Use the local NODSIM instance')
    root = args.base.rstrip('/') + '/api/v1'
    client = build_opener(ProxyHandler({}))

    def get(resource, **params):
        query = urlencode({'project_id': 'yingmai', **params})
        start = perf_counter()
        with client.open(root + resource + '?' + query, timeout=30) as response:
            raw = response.read()
        return json.loads(raw), len(raw), (perf_counter()-start)*1000

    host, _, _ = get('/health')
    assert Path(host['project_root']).resolve() == Path(__file__).resolve().parents[1]
    database = current()
    fields = []
    total_source = total_plane = total_volume = 0
    for key in ATTRIBUTES:
        attr = database.attrs[key]
        native = np.load(database.disk(f'cache/{key}'), mmap_mode='r', allow_pickle=False)
        origin = np.asarray(attr['origin'])
        shape = np.asarray(attr['shape'])
        assert tuple(shape) == native.shape
        assert prod(shape) == attr['metadata']['sample_total']
        published, _, _ = get('/data/attribute', attr=key)
        assert published['origin'] == origin.tolist() and published['shape'] == shape.tolist()
        assert published['metadata']['file_sha256'] == attr['native_sha256']
        total_source += attr['metadata']['sample_total']
        planes = []
        for axis, (dimension, row_axis, col_axis) in AXES.items():
            index = attr['fixed'][axis] + 1
            for section in ('full', 'roi'):
                request = {'attr':key, 'axis':axis, 'index':index, 'source':'cache'}
                if section == 'full':
                    request.update(rows=180, cols=220)
                    bounds = [origin[row_axis], origin[row_axis]+shape[row_axis]-1,
                              origin[col_axis], origin[col_axis]+shape[col_axis]-1]
                    counts = [180, 220]
                else:
                    r = int(origin[row_axis]+shape[row_axis]//2)
                    c = int(origin[col_axis]+shape[col_axis]//2)
                    bounds = [r-12, r+12, c-14, c+14]
                    counts = [13, 11]
                    request.update(row0=bounds[0], row1=bounds[1], col0=bounds[2], col1=bounds[3],
                                   rows=counts[0], cols=counts[1], row_pin=r+1, col_pin=c+1)
                data, size, latency = get('/data/slice', **request)
                assert data['source'] == f'cache/{key}' and data['attr'] == key and data['domain'] == 'native_index'
                assert data['index'] == index and data['axis'] == axis and data['fixed'] is False
                assert (data['row_axis'],data['col_axis']) == (NAMES[row_axis],NAMES[col_axis])
                assert data['shape'] == [shape[row_axis],shape[col_axis]] and data['sample_shape'] == counts
                rr, cc = np.asarray(data['rows']), np.asarray(data['cols'])
                assert [rr[0],rr[-1],cc[0],cc[-1]] == bounds
                if section == 'roi':
                    assert request['row_pin'] in rr and request['col_pin'] in cc
                indexers = [None] * 3
                indexers[dimension] = index - origin[dimension]
                indexers[row_axis] = rr[:,None] - origin[row_axis]
                indexers[col_axis] = cc[None,:] - origin[col_axis]
                np.testing.assert_array_equal(np.asarray(data['values']), native[tuple(indexers)])
                count = int(prod(counts))
                total_plane += count
                planes.append({'axis':axis,'section':section,'sample_count':count,'bytes':size,'ms':round(latency,1)})

        lo, hi = attr['range']
        grid, size, latency = get('/data/volume-preview',attr=key,mode='grid',min=lo,max=hi)
        assert grid['id']==key and grid['source']==f'cache/{key}' and grid['source_sha256']==attr['native_sha256']
        assert grid['domain']=='native_index'
        points=np.asarray(grid['positions'])-origin
        assert len(points)==grid['candidate_count']==36*36*20
        assert np.all(points>=0) and np.all(points<shape)
        expected_grid=native[tuple(points.T)].astype('float64')
        missing=~np.isfinite(expected_grid)
        if key=='M':
            missing |= expected_grid<0
        if key=='R':
            missing |= expected_grid==0
        assert int(missing.sum())==grid['missing_count']
        expected_grid[missing]=np.nextafter(lo,-np.inf)
        np.testing.assert_array_equal(np.asarray(grid['values']),expected_grid)
        total_volume+=len(points)
        fields.append({'id':key,'origin':origin.tolist(),'shape':shape.tolist(),'planes':planes,
                       'preview':{'sample_count':len(points),'missing_count':grid['missing_count'],
                                  'bytes':size,'ms':round(latency,1)}})
    rejected = []
    for query in ({'attr':'C','rows':257}, {'attr':'D','axis':'inline','index':500}):
        try:
            get('/data/slice',**query)
        except HTTPError as error:
            assert error.code==422
            rejected.append(error.code)
        else:
            raise AssertionError(f'Unsupported slice request accepted: {query}')
    plane_samples=[case for item in fields for case in item['planes'] if case['section']=='full']
    result={'base':args.base,'fields':fields,'source_samples':total_source,'slice_samples':total_plane,
            'volume_samples':total_volume,'full_plane_max_bytes':max(case['bytes'] for case in plane_samples),
            'full_plane_median_ms':median(case['ms'] for case in plane_samples),
            'volume_preview_max_bytes':max(item['preview']['bytes'] for item in fields),
            'rejected':rejected,'passed':True}
    args.output.parent.mkdir(exist_ok=True,parents=True)
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({key:value for key,value in result.items() if key!='fields'},ensure_ascii=False))


if __name__ == '__main__':
    main()
