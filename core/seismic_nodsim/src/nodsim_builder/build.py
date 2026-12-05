"""Build connected geometric reservoir clusters and export a solver-neutral network."""

import argparse
import csv
import hashlib
import json
from pathlib import Path

import numpy as np
import scipy.sparse as sp
from scipy.sparse.csgraph import connected_components, dijkstra
from threadpoolctl import threadpool_limits

from nodsim_core.network import UNITS, validate, write

NAMES = {1: 'cavity', 2: 'fracture', 3: 'vug', 4: 'matrix'}
ROLE = {1: 'C', 2: 'F', 3: 'M', 4: 'M'}


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def table(path, rows):
    with path.open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def adjacency(a, b, values, n):
    return sp.csr_matrix((np.r_[values, values], (np.r_[a,b], np.r_[b,a])), shape=(n,n))


def representative_samples(path, xyz):
    catalog = read(path/'索引.json')['cubes']
    results = []
    il, xl, k = np.rint(xyz).astype(int).T
    for name, meta in catalog.items():
        grid = np.load(path/meta['array'], mmap_mode='r', allow_pickle=False)
        shift = (4740-meta['delay_unique'][0])//4
        i, j, z = il-meta['inline_min'], xl-meta['crossline_min'], k+shift
        valid = (i>=0)&(i<grid.shape[0])&(j>=0)&(j<grid.shape[1])&(z>=0)&(z<grid.shape[2])
        samples = np.full(len(xyz), np.nan)
        idx = np.flatnonzero(valid)
        idx = idx[np.lexsort((z[idx],j[idx],i[idx]))]
        samples[idx] = grid[i[idx],j[idx],z[idx]]
        results.append(samples)
    return catalog, np.stack(results,axis=1)


def skeleton(graph, pairs, component):
    edges, paths = set(), []
    for group in np.unique(component[pairs]):
        anchors = np.unique(pairs[component[pairs]==group])
        _, previous = dijkstra(graph, indices=int(anchors[0]), return_predecessors=True)
        for host in anchors[1:]:
            cursor, route = int(host), [int(host)]
            while cursor != anchors[0]:
                parent = int(previous[cursor])
                if parent < 0:
                    raise ValueError('Broken well path in source graph')
                edges.add(tuple(sorted((cursor,parent))))
                route.append(parent)
                cursor = parent
            paths.append(route)
    mask = np.zeros(len(component), bool)
    mask[pairs] = True
    if edges:
        mask[np.array(sorted(edges)).ravel()] = True
    return mask, paths


def partition(xyz, kind, voxels, near, trunk, hosts, component, graph, budget):
    n = len(xyz)
    groups = [np.flatnonzero(component==k) for k in np.unique(component)]
    weight = (1.+np.log1p(voxels)) * (1.+.5*near+.7*trunk) * np.where(kind==1,1.3,1.)
    mandatory = [int(g[np.argmax(weight[g])]) for g in groups]
    if len(mandatory) > budget:
        raise ValueError('Reservoir budget is below the original component count')
    nearest = np.full(n,np.inf)
    selected = []

    def add(node):
        selected.append(node)
        ids = groups[component[node]]
        delta = xyz[ids]-xyz[node]
        nearest[ids] = np.minimum(nearest[ids],np.einsum('ij,ij->i',delta,delta))
        nearest[node] = -1.

    for node in mandatory:
        add(node)
    for medium in (1,2,3,4):
        for group in groups:
            if len(selected) == budget:
                break
            present = group[kind[group]==medium]
            if len(present) and not any(kind[x]==medium and component[x]==component[group[0]] for x in selected):
                add(int(present[np.argmax(weight[present])]))
    preferential = weight * np.where(np.isin(np.arange(n),hosts),2.,1.)
    while len(selected)<budget:
        add(int(np.argmax(preferential*(nearest+1.))))
    seeds = np.asarray(selected,dtype=int)
    _, _, origin = dijkstra(graph,indices=seeds,min_only=True,return_predecessors=True)
    owner_index = np.full(n,-1,dtype=int)
    owner_index[seeds] = np.arange(budget)
    if np.any(origin<0) or not np.isin(origin,seeds).all():
        raise ValueError('Unassigned original cell')
    return seeds, owner_index[origin]
