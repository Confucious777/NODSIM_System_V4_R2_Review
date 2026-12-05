"""Independently verify solver-neutral delivery files against the frozen raw geometry."""

import argparse
import json
from collections import Counter
from pathlib import Path

import numpy as np
import yaml
from scipy.sparse.csgraph import connected_components, dijkstra
from threadpoolctl import threadpool_limits

from nodsim_core.network import load, validate, write
from .build import adjacency, sha, table
from .stage_a_source import readcsv


def route(pred, start, end):
    if start==end:
        return [int(start)]
    path=[int(end)]
    while path[-1]!=start:
        prior=int(pred[path[-1]])
        if prior<0:
            return []
        path.append(prior)
    return list(reversed(path))


def edge_set(items):
    return {tuple(sorted((int(p),int(q)))) for p,q in zip(items[:-1],items[1:]) if p!=q}


def analyze_routes(g, contacts, owner):
    # Use one dominant direct contact per well on the largest independent component.
    a,b=g['pairs'].T
    n=len(owner)
    length=np.maximum(4.,np.linalg.norm(g['xyz'][a]-g['xyz'][b],axis=1))
    geometric=adjacency(a,b,length,n)
    _,comp=connected_components(geometric,directed=False)
    main=int(np.argmax(np.bincount(comp,weights=g['voxels'])))
    direct={}
    for row in contacts:
        patch=int(row['patch'])
        if patch>=0 and comp[patch]==main:
            direct.setdefault(row['well'],Counter())[patch]+=float(row['md_length'])
    endpoints={well:max(score,key=score.get) for well,score in direct.items()}
    names=sorted(endpoints)
    root=names[0]
    s=endpoints[root]
    base,prev=dijkstra(geometric,indices=s,return_predecessors=True)
    key=a.astype(np.int64)*n+b
    rows=[]
    for well in names[1:]:
        h=endpoints[well]
        primary=route(prev,s,h)
        forbidden=[x*n+y for x,y in edge_set(primary)]
        retained=~np.isin(key,forbidden)
        alternative_graph=adjacency(a[retained],b[retained],length[retained],n)
        distances,previous=dijkstra(alternative_graph,indices=s,return_predecessors=True)
        alternative=route(previous,s,h) if forbidden else []
        alternative_edges=edge_set(owner[alternative])
        primary_edges=edge_set(owner[primary])
        rows.append(dict(well_a=root,well_b=well,raw_primary_length_m=float(base[h]),
                         raw_alternative_length_m=float(distances[h]) if alternative else '',
                         primary_patch_ids=primary,alternative_patch_ids=alternative,
                         primary_candidate_edges=len(primary_edges),alternative_candidate_edges=len(alternative_edges),
                         raw_disjoint_alternative_exists=bool(alternative),
                         alternative_stays_distinct=bool(alternative_edges-primary_edges),
                         minimum_primary_face_area_m2=float(g['face_area'][np.isin(key,forbidden)].min()) if forbidden else ''))
    return rows


def run(source, stage):
    with np.load(source/'geometric_support.npz',allow_pickle=False) as archive:
        geo={k:archive[k] for k in archive.files}
    original=readcsv(source/'open_completion_geometry.csv')
    track=readcsv(source/'well_trajectory.csv')
    well_heads={}
    for row in track:
        if row['well'] not in well_heads or float(row['md_deck'])<float(well_heads[row['well']]['md_deck']):
            well_heads[row['well']]=row
    summary=[]
    for folder in sorted(stage.iterdir()):
        if not (folder/'network.json').is_file():
            continue
        net=load(folder/'network.json')
        m=validate(net)
        n=m['nodes']
        with np.load(folder/'source_mapping.npz',allow_pickle=False) as data:
            owner, state, voxels, comp,xyz = (data[key] for key in ('owner','state','voxels','component','xyz'))
        np.testing.assert_array_equal(voxels,geo['voxels'])
        np.testing.assert_array_equal(xyz,geo['xyz'])
        assert len(owner)==len(geo['role']) and len(set(owner[owner>=0]))==n
        for i in range(n):
            assert len(np.unique(comp[owner==i]))==1
        expected_states={'retained_representative','merged_near_connected','equivalent_far_connected'}
        np.testing.assert_array_equal(np.isin(state,list(expected_states)),owner>=0)
        count=sum(int(voxels[state==key].sum()) for key in np.unique(state))
        assert count==int(voxels.sum())
        pair=geo['pairs']; oa,ob=owner[pair].T
        active=(oa>=0)&(ob>=0)
        np.testing.assert_array_equal(oa>=0,ob>=0)
        crossed=active&(oa!=ob)
        key,inv=np.unique(np.minimum(oa[crossed],ob[crossed])*n+np.maximum(oa[crossed],ob[crossed]),return_inverse=True)
        expected=np.array([row['a']*n+row['b'] for row in net['links']])
        np.testing.assert_array_equal(expected,key)
        np.testing.assert_allclose(np.bincount(inv,weights=geo['face_area'][crossed]),
             [edge['flow_face_area_m2']+edge['exchange_face_area_m2'] for edge in net['links']])
        actual_pieces=[]
        for joint in net['completions']:
            assert all(original[i]['well']==joint['well'] and owner[int(original[i]['patch'])]==joint['node'] for i in joint['pieces'])
            actual_pieces.extend(joint['pieces'])
        assert sorted(actual_pieces)==[i for i,row in enumerate(original) if int(row['patch'])>=0]
        for row in net['nodes']:
            assert row['geometry_volume_m3'] == float(voxels[owner==row['id']].sum())*900.
        table(folder/'wells.csv',[dict(id=w,role='W',x=float(well_heads[w]['x_deck']),y=float(well_heads[w]['y_deck']),
                  z=float(well_heads[w]['z_deck']),md=float(well_heads[w]['md_deck']),coordinate_status='source trajectory first survey vertex') for w in net['wells']])
        summary.append(dict(candidate=folder.name,**m,exclusive_supported_voxels=count,source_contact_pieces=len(actual_pieces),
                            all_connections_have_original_face_support=True,well_source_mapping_verified=True))
    table(stage/'independent_network_verification.csv',summary)
    selection=json.loads((stage/"selection.json").read_text(encoding="utf-8-sig"))
    folder=stage/selection.get("recommended_candidate",f'n{selection["recommended_budget"]:03d}')
    with np.load(folder/'source_mapping.npz',allow_pickle=False) as archive:
        owner=archive['owner']
    checks=analyze_routes(geo,original,owner)
    table(folder/'parallel_path_audit.csv',checks)
    route_summary=dict(sampled_well_pairs=len(checks),raw_disjoint_alternatives=sum(row['raw_disjoint_alternative_exists'] for row in checks),
                      explicit_distinct_alternatives=sum(row['alternative_stays_distinct'] for row in checks),
                      method='shortest nominal geometry path from each dominant well contact, then remove its raw edges and check alternative')
    write(folder/'parallel_path_summary.json',route_summary)
    write(stage/'final_network_checkpoint.json',dict(network_files_checked=len(summary),recommended=folder.name,
                    recommended_network_sha256=sha(folder/'network.json'),raw_geometry_sha256=sha(source/'geometric_support.npz'),
                    scope='static conditional V2.0-A evidence',route_check=route_summary))
    print(len(summary),route_summary,flush=True)


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source',type=Path); parser.add_argument('stage',type=Path)
    args=parser.parse_args()
    with threadpool_limits(1):
        run(args.source,args.stage)
