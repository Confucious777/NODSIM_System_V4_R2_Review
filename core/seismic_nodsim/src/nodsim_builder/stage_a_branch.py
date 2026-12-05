"""Compare geometric branch protection with unconstrained spatial seed selection."""

import argparse
import ast
from collections import Counter
from pathlib import Path

import numpy as np
import yaml
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree
from threadpoolctl import threadpool_limits

from nodsim_core.network import write
from .build import adjacency, skeleton, table
from .stage_a_network import candidate
from .stage_a_source import readcsv
from .stage_a_verify import edge_set


def score(rows, owner):
    count=retained=fully_distinct=0
    for row in rows:
        if not row['raw_alternative_length_m']:
            continue
        first,second=(edge_set(owner[ast.literal_eval(row[s])]) for s in ('primary_patch_ids','alternative_patch_ids'))
        if float(row['raw_alternative_length_m'])>1.5*float(row['raw_primary_length_m']):
            continue
        count+=1
        retained+=bool(second-first)
        fully_distinct+=bool(first) and bool(second) and not bool(first&second)
    return count,retained,fully_distinct


def priorities(rows, coordinates, roles, voxel_count):
    votes=Counter()
    for row in rows:
        if not row['raw_alternative_length_m'] or float(row['raw_alternative_length_m'])>1.5*float(row['raw_primary_length_m']):
            continue
        first,second=[np.asarray(ast.literal_eval(row[key]),int) for key in ('primary_patch_ids','alternative_patch_ids')]
        for path,comparison in ((first,second),(second,first)):
            for run in np.array_split(path,3):
                available=run[roles[run]==2]
                if len(available):
                    distance,_=cKDTree(coordinates[comparison]).query(coordinates[available])
                    priority=np.minimum(distance,600.)*(1+np.log1p(voxel_count[available]))
                    if priority.max()>0.:
                        votes[int(available[priority.argmax()])]+=float(priority.max())
    return [int(index) for index,_ in votes.most_common()]


def run(checkpoint, output, config):
    cfg=yaml.safe_load(config.read_text(encoding='utf-8-sig'))
    import json
    small=json.loads((output/'selection.json').read_text(encoding='utf-8-sig'))['recommended_budget']
    folder=output/f'n{small:03d}'
    routes=readcsv(folder/'parallel_path_audit.csv')
    contacts=readcsv(checkpoint/'open_completion_geometry.csv')
    with np.load(checkpoint/'geometric_support.npz',allow_pickle=False) as archive:
        geom={k:archive[k] for k in archive.files}
    coords=geom['xyz']
    hosts=np.unique([int(r['patch']) for r in contacts if int(r['patch'])>=0])
    a,b=geom['pairs'].T
    graph=adjacency(a,b,np.maximum(4.,np.linalg.norm(coords[a]-coords[b],axis=1)),len(coords))
    _,comp=connected_components(graph,directed=False)
    hit=np.unique(comp[hosts]); active=np.isin(comp,hit)
    paths=skeleton(graph,hosts,comp)
    common=(geom,contacts,sorted({r['well'] for r in contacts}),hit,comp,active,paths)
    anchors=priorities(routes,coords,geom['role'],geom['voxels'])
    results=[]
    for label in sorted(output.glob('n[0-9][0-9][0-9]')):
        if (label/'source_mapping.npz').exists():
            owner=np.load(label/'source_mapping.npz',allow_pickle=False)['owner']
            total,distinct,disjoint=score(routes,owner)
            results.append(dict(candidate=label.name,nodes=int(label.name[1:]),truth_short_path_count=total,
                            alternatives_preserved=distinct,fully_edge_disjoint_images=disjoint))
    for n in (40,60,80):
        target=output/f'branch_n{n:03d}'
        result=candidate(cfg,checkpoint,target,n,cfg['preferred_radius_m'],common,branches=anchors)
        owner=np.load(target/'source_mapping.npz',allow_pickle=False)['owner']
        total,distinct,disjoint=score(routes,owner)
        results.append(dict(candidate=target.name,nodes=n,truth_short_path_count=total,
                            alternatives_preserved=distinct,fully_edge_disjoint_images=disjoint))
        print(results[-1],flush=True)
    table(output/'parallel_route_budget_comparison.csv',results)
    qualified=[row for row in results if row['truth_short_path_count']>0 and
               row['alternatives_preserved']==row['truth_short_path_count'] and
               json.loads((output/row['candidate']/'model_manifest.json').read_text(encoding='utf-8-sig'))['status']=='PASS']
    if qualified:
        preferred=min(qualified,key=lambda row:(row['nodes'],-row['fully_edge_disjoint_images']))
        data=json.loads((output/'selection.json').read_text(encoding='utf-8-sig'))
        data.update(base_minimum_budget=small,recommended_budget=preferred['nodes'],recommended_candidate=preferred['candidate'],
                    geometric_branch_sensitivity=preferred)
        write(output/'selection.json',data)

    write(output/'branch_priority.json',dict(geometry_patch_priority=anchors,nominal_near_parallel_length_ratio=1.5,
          max_selected_per_path=3,scope='geometric sensitivity, inferred hydraulic importance unresolved'))


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('checkpoint',type=Path); parser.add_argument('output',type=Path)
    parser.add_argument('--config',type=Path,default=Path('configs/builder_config.yaml'))
    args=parser.parse_args()
    with threadpool_limits(1):
        run(args.checkpoint,args.output,args.config)
