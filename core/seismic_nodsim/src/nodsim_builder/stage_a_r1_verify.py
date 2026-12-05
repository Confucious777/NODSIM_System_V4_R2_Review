"""Validate built R1 candidates against configured original geometry and completion records."""

import argparse
import ast
import csv
import json
from pathlib import Path

import numpy as np
import yaml

from nodsim_core.network import load, write
from .build import sha, table
from .stage_a_r1 import geometry_input, support_scope
from .stage_a_source import readcsv
from .stage_a_verify import edge_set


def route_compare(routes, owner):
    report=[]
    for row in routes:
        raw=[np.array(ast.literal_eval(row[s]),dtype=int) for s in ('primary_patch_ids','alternative_patch_ids')]
        if not len(raw[1]):
            continue
        mapped=[owner[x] for x in raw]
        valid=all(np.all(x>=0) for x in mapped)
        first,second=[edge_set(x) if valid else set() for x in mapped]
        length_ratio=float(row['raw_alternative_length_m'])/float(row['raw_primary_length_m'])
        report.append(dict(well_a=row['well_a'],well_b=row['well_b'],raw_length_ratio=length_ratio,short_alternative=length_ratio<=1.5,
                           supported_in_active_scope=valid,distinct_on_candidate=bool(second-first),
                           fully_edge_disjoint_on_candidate=bool(first) and bool(second) and not bool(first&second)))
    return report


def run(root,configuration,batch,reproduction):
    cfg=yaml.safe_load(configuration.read_text(encoding='utf-8-sig'))
    data=geometry_input(root,cfg)
    g=data['g']; comp=data['comp']; body=data['body']; original=a,b=g['pairs'].T
    baseline=data['old']['owner']
    stages=[row['case'] for row in readcsv(batch/'candidate_comparison.csv')]
    stage_report=[]
    ref_geom=support_scope(data,cfg)
    for case in stages:
        here=batch/case
        net=load(here/'network.json')
        n=len(net['nodes'])
        if case=='A_reference':
            owner=baseline
        else:
            with np.load(here/'source_mapping.npz',allow_pickle=False) as archive:
                owner=archive['owner']; volumes=archive['source_pv_prior']; states=archive['state']
                np.testing.assert_array_equal(archive['source_voxels'],g['voxels'])
            assert len(owner)==len(g['voxels']) and len(np.unique(owner[owner>=0]))==n
            mask=owner>=0
            np.testing.assert_allclose(np.bincount(owner[mask],weights=volumes[mask]),[x['pv'] for x in net['nodes']],rtol=1e-12)
            if case!='C_micro_exclusion_test':
                assert np.all(owner[data['hosts']]>=0)
            assert int(g['voxels'].sum())==sum(int(g['voxels'][states==x].sum()) for x in np.unique(states))
            assert not any(e['Tflow']>0. and e['Tex']>0. for e in net['links'])
            assert all(e['pressure_states']==e['storage_states']==e['transport_states']==0 for e in net['links'])
            assert all(e['law']=='bulk_same_phase_potential' or {net['nodes'][e['a']]['role'],net['nodes'][e['b']]['role']} & {'Mv'} for e in net['links'])
            expected=readcsv(here/'completion_piece_ledger.csv')
            flattened=[(i,r['node'],r['well']) for r in net['completions'] for i in r['pieces']]
            assert sorted(flattened)==sorted((int(x['piece']),int(x['assigned_node']),x['well']) for x in expected if int(x['assigned_node'])>=0)
        crossing=(owner[a]>=0)&(owner[b]>=0)&(owner[a]!=owner[b])
        expected_edges=np.unique(np.minimum(owner[a[crossing]],owner[b[crossing]])*n+np.maximum(owner[a[crossing]],owner[b[crossing]]))
        np.testing.assert_array_equal(expected_edges,[x['a']*n+x['b'] for x in net['links']])
        if case!='A_reference':
            for i,node in enumerate(net['nodes']):
                assert np.array_equal(np.unique(comp[owner==i]),[node['source_component']])
            for e in net['links']:
                assert net['nodes'][e['a']]['source_component']==net['nodes'][e['b']]['source_component']
        routes=route_compare(data['routes'],owner)
        table(here/'branch_route_check.csv',routes)
        same=sha(here/'network.json')==sha(reproduction/case/'network.json')
        assert same
        shorter=[z for z in routes if z['short_alternative']]
        stage_report.append(dict(case=case,reproduced_network_sha256=sha(here/'network.json'),matched_original_geometry=True,
                                short_alternatives=len(shorter),retained_distinct_short=sum(x['distinct_on_candidate'] for x in shorter),
                                retained_disjoint_short=sum(x['fully_edge_disjoint_on_candidate'] for x in shorter),
                                hydraulic_importance_status='pending physical verification'))
    table(batch/'validation_and_routes.csv',stage_report)
    cases={row['case']:row for row in stage_report}
    chosen='B_fracture_carrier'
    assert cases[chosen]['retained_distinct_short']==cases[chosen]['short_alternatives']
    write(batch/'selected_network.json',dict(case=chosen,reason='complete original scope, preserves well evidence and all short alternatives, improves all three medium assignment shares',
            code_scope='V2.0-A-R1 static geometry',review_status='conditional',reproduced_sha256=cases[chosen]['reproduced_network_sha256']))
    print(len(stages),'verified networks',cases[chosen],flush=True)
    well={name:dict(well=name,supported_md=0.,unclassified_md=0.,outside_md=0.,missing_md=0.) for name in data['prior']['wells']}
    key={'raw_supported_nominal':'supported_md','inside_unclassified':'unclassified_md','outside_cube':'outside_md','trajectory_missing':'missing_md'}
    for row in data['contacts']:
        well[row['well']][key[row['status']]]+=float(row['md_length'])
    for row in well.values():
        row['total_md']=sum(v for k,v in row.items() if k!='well')
        row['support_fraction']=row['supported_md']/row['total_md']
    table(batch/'well_open_completion_support.csv',list(well.values()))
    with np.load(batch/chosen/'source_mapping.npz',allow_pickle=False) as archive:
        source_pv=archive['source_pv_prior']; voxels=archive['source_voxels']; assigned=archive['owner']
    micro=[]
    for i in sorted(int(v) for v in data['active'] if v!=body):
        found=[c for c in data['contacts'] if int(c['patch'])>=0 and comp[int(c['patch'])]==i]
        micro.append(dict(component=i,wells='|'.join(sorted({r['well'] for r in found})),
            voxels=int(voxels[comp==i].sum()),PV_prior=float(source_pv[comp==i].sum()),
            WI_prior=sum(float(r['md_length']) for r in found)*cfg['prior']['WI_ref_per_contact_m'],
            proposed_active_node=int(np.unique(assigned[comp==i])[0]),dynamic_importance='BLOCKED'))
    table(batch/'local_completion_components.csv',micro)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('batch',type=Path); parser.add_argument('reproduction',type=Path)
    parser.add_argument('--config',type=Path,default=Path('configs/builder_r1.yaml'))
    args=parser.parse_args()
    run(Path.cwd(),args.config,args.batch,args.reproduction)
