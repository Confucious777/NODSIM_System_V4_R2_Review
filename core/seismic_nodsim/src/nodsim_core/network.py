"""Versioned reservoir exchange file. This module has no numerical dependencies."""

import json
from math import isclose, isfinite
from pathlib import Path

MEDIA = ('cavity', 'fracture', 'vug', 'matrix')
UNITS = dict(xyz='m', PV='m3', Tflow='m3/(day*MPa)', Tex='m3/(day*MPa)', WI='m3/(day*MPa)')


def number(value, lower=None):
    if type(value) not in (int, float) or not isfinite(value) or (lower is not None and value < lower):
        raise ValueError(f'Invalid numerical quantity {value!r}')
    return value


def validate(data):
    if data['schema_version'] != '1.0' or data['units'] != UNITS:
        raise ValueError('Network version or units incompatible')
    if not data['parameter_status'] or not data['coordinate_status']:
        raise ValueError('Parameter and coordinate provenance are required')
    nodes, links, wells, completions = (data[key] for key in ('nodes','links','wells','completions'))
    n = len(nodes)
    if type(data['budget']) is not int or not 1 <= n <= data['budget'] <= 1000:
        raise ValueError('Invalid online reservoir budget')
    for i, node in enumerate(nodes):
        if node['id'] != i or node['medium'] not in MEDIA or len(node['xyz']) != 3:
            raise ValueError(f'Invalid reservoir node {i}')
        for coordinate in node['xyz']:
            number(coordinate)
        parts = node['pv_by_medium']
        if not parts.keys() <= set(MEDIA):
            raise ValueError('Unknown storage medium')
        pv = number(node['pv'], 0.)
        if not pv or not isclose(pv, sum(number(v,0.) for v in parts.values()), rel_tol=1e-10):
            raise ValueError(f'Invalid PV ownership at node {i}')
    parent = list(range(n))

    def root(i):
        while i != parent[i]:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    pairs = set()
    for edge in links:
        a, b = edge['a'], edge['b']
        if type(a) is not int or type(b) is not int or not 0 <= a < b < n or (a,b) in pairs:
            raise ValueError('Invalid or duplicate connection')
        if number(edge['Tflow'],0.) + number(edge['Tex'],0.) <= 0.:
            raise ValueError('Connection requires positive transmissibility')
        pairs.add((a,b))
        parent[root(b)] = root(a)
    components = len({root(i) for i in range(n)})
    if components != data['component_count']:
        raise ValueError('Component count mismatch')
    if not wells or any(not isinstance(w,str) or not w for w in wells) or len(set(wells)) != len(wells):
        raise ValueError('Well names must be distinct and nonempty')
    represented, ids = set(), set()
    for row in completions:
        node, well = row['node'], row['well']
        if well not in wells or type(node) is not int or not 0 <= node < n or not row['id'] or row['id'] in ids:
            raise ValueError('Invalid well completion or duplicate identifier')
        if number(row['md_out'],0.) <= number(row['md_in'],0.) or number(row['WI'],0.) <= 0.:
            raise ValueError('Invalid completion interval or WI prior')
        represented.add(well)
        ids.add(row['id'])
    if represented != set(wells):
        raise ValueError('Every well needs a completion')
    return dict(nodes=n, connections=len(links), components=components, wells=len(wells), completions=len(completions),
                pv=sum(row['pv'] for row in nodes))


def load(path):
    data = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    validate(data)
    return data


def write(path, data):
    Path(path).write_text(json.dumps(data,ensure_ascii=False,allow_nan=False,separators=(',',':'))+'\n',encoding='utf-8')


if __name__ == '__main__':
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('network',type=Path)
    cli=parser.parse_args()
    print(json.dumps(validate(load(cli.network))))
