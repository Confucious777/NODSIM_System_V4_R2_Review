"""Physical-role, small-system and far-storage revisions of V2.0-A."""

import argparse
import ast
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path

import numpy as np
import yaml
from scipy.sparse.csgraph import connected_components, dijkstra
from threadpoolctl import threadpool_limits

from nodsim_core.network import UNITS, load, validate, write
from .build import adjacency, sha, table
from .stage_a_network import MEDIA, ROLE, completion_runs
from .stage_a_source import readcsv
from .stage_a_r1_vugs import pool_vugs
from .stage_a_r1_carrier import fracture_storage

ROLES = ('C','F','Mv')
MEDIA_KEYS = ('cavity','fracture','vug')


def ancestor_closure(goals, predecessors):
    marked=np.zeros(len(predecessors),dtype=bool)
    for i in goals:
        i=int(i)
        while i>=0 and not marked[i]:
            marked[i]=True
            i=int(predecessors[i])
    return marked


def medium_summary(values):
    pv=np.asarray(values,float)
    if np.any(~np.isfinite(pv)) or np.any(pv<0.) or pv.sum()<=0.:
        raise ValueError('Invalid medium volume prior')
    dominant=ROLES[int(pv.argmax())]
    mixed=np.count_nonzero(pv)>1
    return dict(dominant_role=dominant,mixed=bool(mixed),pressure_states=1,transport_control_volumes=1,
                dominant_pv_fraction=float(pv.max()/pv.sum()),
                storage_state='shared_equilibrium_hypothesis' if mixed else 'single_medium_state')


def edge_semantics(role_a, role_b, native_flow, native_exchange, exchange_valid):
    total=native_flow+native_exchange
    exchange=bool(exchange_valid and ((role_a=='Mv') != (role_b=='Mv')))
    return dict(Tflow=0. if exchange else total,Tex=total if exchange else 0.,
                law='intermedium_same_phase_potential' if exchange else 'bulk_same_phase_potential',
                shared_law_components=int(native_flow>0.)+int(native_exchange>0.),
                pressure_states=0,storage_states=0,transport_states=0)


def small_screen(sizes, claimed, body_wells, max_voxels):
    return {i for i,n in sizes.items() if n<=max_voxels and len(claimed[i])==1 and claimed[i]<=body_wells}


def partition_medium(a,b,cost,n,seeds):
    _,_,winner=dijkstra(adjacency(a,b,cost,n),indices=seeds,min_only=True,return_predecessors=True)
    lookup=np.full(n,-1,dtype=int)
    lookup[seeds]=np.arange(len(seeds))
    if np.any(winner<0) or not np.isin(winner,seeds).all():
        raise ValueError('Source geometry has no reachable representative')
    owner=lookup[winner]
    keep=owner[a]==owner[b]
    if connected_components(adjacency(a[keep],b[keep],np.ones(keep.sum()),n),directed=False,return_labels=False)!=len(seeds):
        raise ValueError('Physical-role assignment must remain internally connected')
    return owner


def geometry_input(root, cfg):
    source={name:(root/Path(path)).resolve() for name,path in cfg['inputs'].items()}
    paths={name:dict(path=str(path),sha256=sha(path)) for name,path in source.items()}
    with np.load(source['source_geometry'],allow_pickle=False) as archive:
        g={k:archive[k] for k in archive.files}
    contacts=readcsv(source['completion_geometry'])
    prior=load(source['baseline_network'])
    with np.load(source['baseline_ownership'],allow_pickle=False) as archive:
        old={k:archive[k] for k in archive.files}
    a,b=g['pairs'].T
    distance=np.maximum(4.,np.linalg.norm(g['xyz'][a]-g['xyz'][b],axis=1))
    _,comp=connected_components(adjacency(a,b,distance,len(g['role'])),directed=False)
    hosts=np.array(sorted({int(c['patch']) for c in contacts if int(c['patch'])>=0}))
    active=np.unique(comp[hosts]); body=int(np.argmax(np.bincount(comp,weights=g['voxels'])))
    np.testing.assert_array_equal(comp,old['component'])
    assert len(active)==19 and (old['owner']>=0).sum()==np.isin(comp,active).sum()
    return dict(g=g,contacts=contacts,prior=prior,old=old,paths=paths,comp=comp,body=body,
                active=active,hosts=hosts,distance=distance,routes=readcsv(source['baseline_path_audit']))


def support_scope(data,cfg):
    g=data['g']; a,b=g['pairs'].T
    comp=data['comp']; body=data['body']; hosts=data['hosts']
    biggest=comp==body
    near=g['distance_m']<=cfg['nominal_radius_m']
    core_goals=(near&biggest)
    core_goals[hosts[biggest[hosts]]]=True
    for row in data['routes']:
        core_goals[ast.literal_eval(row['primary_patch_ids'])]=True
        if row['raw_alternative_length_m'] and float(row['raw_alternative_length_m']) <=1.5*float(row['raw_primary_length_m']):
            core_goals[ast.literal_eval(row['alternative_patch_ids'])]=True
    # Keep the five traceable C anchors of the previous branch candidate.
    cave=[row['geometry_patch'] for row in data['prior']['nodes'] if row['role']=='C' and biggest[row['geometry_patch']]]
    core_goals[cave]=True
    mask=biggest[a]&biggest[b]
    weights=data['distance'][mask]*np.where(near[a[mask]]&near[b[mask]],1.,4.)
    _,parents=dijkstra(adjacency(a[mask],b[mask],weights,len(comp)),indices=int(hosts[biggest[hosts]][0]),return_predecessors=True)
    core=ancestor_closure(np.flatnonzero(core_goals),parents)
    if np.any(core&~biggest):
        raise ValueError('Well corridors are confined to original components')
    far=biggest&~core
    mask=far[a]&far[b]
    _,remote_ids=connected_components(adjacency(a[mask],b[mask],data['distance'][mask],len(comp)),directed=False)
    counts=np.bincount(remote_ids,weights=g['voxels']*far)
    groups=np.flatnonzero(counts>0.)
    best=sorted(groups,key=lambda i:(-counts[i],int(i)))[:cfg['remote_reservoir_limit']]
    reservoirs=[np.flatnonzero(far&(remote_ids==k)) for k in best]
    return biggest,near,core,reservoirs,cave


def anchored_seeds(data, indices, cave, near, cfg):
    g=data['g']; xyz=g['xyz']; key=g['role']; voxels=g['voxels']; hosts=data['hosts']; out=[]
    coordinates=xyz[indices]
    well_weights=np.zeros(len(xyz))
    for row in data['contacts']:
        i=int(row['patch'])
        if i>=0:
            well_weights[i]+=float(row['md_length'])
    for k,role in enumerate(ROLES,1):
        choices=indices[key[indices]==k]
        if len(choices)<cfg['primary_role_counts'][role]:
            raise ValueError(f'Insufficient physical anchors for {role}')
        initial=[int(i) for i in cave if i in set(choices)] if role=='C' else []
        if not initial:
            weight=np.log1p(voxels[choices])*(1.+np.log1p(well_weights[choices]))*(1.+.7*near[choices])
            initial=[int(choices[weight.argmax()])]
        chosen=initial.copy()
        for _ in range(len(chosen),cfg['primary_role_counts'][role]):
            distances=np.min(np.linalg.norm(xyz[choices,None,:]-xyz[np.array(chosen)][None,:,:],axis=2),axis=1)
            if role=='Mv':
                # Prefer significant attached storage near the wells over isolated far support.
                weight=(1.+np.log1p(voxels[choices]))**2*(1.+2.*near[choices])
            else:
                weight=(1.+np.log1p(voxels[choices]))*(1.+.5*near[choices]+.25*np.log1p(well_weights[choices]))
            value=weight*distances
            value[np.isin(choices,chosen)]=-1.
            chosen.append(int(choices[value.argmax()]))
        out.extend(chosen)
    lut=np.full(len(xyz),-1,int); lut[indices]=np.arange(len(indices))
    return np.asarray(out),lut[np.asarray(out)],lut


def baseline_metrics(data):
    net=data['prior']; body=data['body']
    return metrics(net,data['g'],data['old']['owner'],data['comp'],body,[])


def metrics(net,g,owner,component,body,rejected):
    nodes=net['nodes']; labels=np.array([node['role'] for node in nodes])
    p=np.asarray([[row['pv_by_medium'].get(key,0.) for key in MEDIA_KEYS] for row in nodes])
    held=g['voxels'][owner>=0]
    lookup={i:row for i,row in enumerate(nodes)}
    micro=[i for i,row in lookup.items() if row['source_component']!=body]
    additional=sum(row.get('transport_states',0) for row in net['links'])
    share=np.divide(np.asarray([(p[labels==r,i]).sum() for i,r in enumerate(ROLES)]),p.sum(axis=0))
    wi_total=sum(c['WI'] for c in net['completions'])
    return dict(reservoir_nodes=len(nodes),main_nodes=len(nodes)-len(micro)-sum(x.get('scope')=='remote' for x in nodes),
      pooled_vug_nodes=sum(x.get('scope')=='pooled_vug' for x in nodes),
      local_completion_nodes=len(micro),remote_nodes=sum(x.get('scope')=='remote' for x in nodes),wells=len(net['wells']),
      pressure_states=len(nodes),transport_control_volumes=len(nodes)+additional,
      physical_calculation_units=len(nodes)+additional,independent_components=net['component_count'],
      blackoil_component_state_slots=3*len(nodes),well_unknowns_status='solver formulation pending; 16 well entities',
      total_prior_pv=float(p.sum()),active_sample_voxels=int(held.sum()),source_samples=int(g['voxels'].sum()),
      local_prior_pv=float(p[micro].sum()),local_sample_voxels=int(g['voxels'][np.isin(owner,micro)].sum()),
      local_WI_fraction=sum(c['WI'] for c in net['completions'] if c['node'] in micro)/wi_total,
      c_origin_assigned_to_c=float(share[0]),f_origin_assigned_to_f=float(share[1]),mv_origin_assigned_to_mv=float(share[2]),
      cavity_origin_on_f=float(p[labels=='F',0].sum()/p[:,0].sum()),mixed_nodes=int(((p>0.).sum(axis=1)>1).sum()),
      nominal_role_pv_disagreements=int((np.array(ROLES)[p.argmax(axis=1)]!=labels).sum()),
      flow_links=sum(e['Tflow']>0. for e in net['links']),exchange_links=sum(e['Tex']>0. for e in net['links']),
      dual_t_pairs=sum(e['Tflow']>0. and e['Tex']>0. for e in net['links']),
      well_links=len(net['completions']),removed_ambiguous_micros=len(rejected),
      nominal_far_active_fraction=float(g['voxels'][(owner>=0)&(g['distance_m']>500.)].sum()/held.sum()))


def candidate(data,cfg,directory,scope='all',micro_screen=False,penalty=None, *, carrier=False):
    g=data['g']; comp=data['comp']; body=data['body']; a,b=g['pairs'].T; contacts=data['contacts']; prior=cfg['prior']
    biggest,near,core,reservoirs,cave=support_scope(data,cfg)
    online=biggest if scope=='all' else core
    index=np.flatnonzero(online)
    source_i,seeds,lut=anchored_seeds(data,index,cave,near,cfg)
    edges=online[a]&online[b]; p,q=lut[a[edges]],lut[b[edges]]
    value=cfg['medium_interface_penalty'] if penalty is None else penalty
    wall=data['distance'][edges]*np.where(g['role'][a[edges]]==g['role'][b[edges]],1.,value)
    assignments=partition_medium(p,q,wall,len(index),seeds)
    owner=np.full(len(comp),-1,int)
    owner[index]=assignments
    chosen=source_i.tolist()
    tags=['main']*len(chosen)
    if scope=='remote':
        for list_of_patches in reservoirs:
            owner[list_of_patches]=len(chosen)
            chosen.append(int(list_of_patches[np.argmax(g['voxels'][list_of_patches])]))
            tags.append('remote')
    if carrier:
        owner,chosen,tags,pools=fracture_storage(data,cfg,biggest,cave,near)
        pools.extend(pool_vugs(g,owner,chosen,tags,data['hosts'],cfg['carrier_experiment']['additional_vug_pool_limit'],cfg['nominal_radius_m'],nested=True))
    else:
        pools=pool_vugs(g,owner,chosen,tags,data['hosts'],cfg['vug_pool_limit'],cfg['nominal_radius_m'])
    minor=[i for i in data['active'] if i!=body]
    active_host_sets=defaultdict(set)
    for c in contacts:
        j=int(c['patch'])
        if j>=0:
            active_host_sets[int(comp[j])].add(c['well'])
    sizes={i:int(g['voxels'][comp==i].sum()) for i in minor}
    screened=small_screen(sizes,active_host_sets,active_host_sets[body],cfg['micro_test_max_voxels']) if micro_screen else set()
    for i in minor:
        if i in screened:
            continue
        j=np.flatnonzero(comp==i)
        owner[j]=len(chosen)
        chosen.append(int(j[np.argmax(g['voxels'][j])]))
        tags.append('local_completion')
    if not np.all(owner[chosen]==np.arange(len(chosen))):
        raise ValueError('Invalid representative index')
    phi=np.array([0.]+[prior['porosity_fraction'][r] for r in ROLES])
    source_pv=900.*g['voxels']*phi[g['role']]
    active=owner>=0
    n=len(chosen)
    # Audit same-component connected source ownership before generating hydraulic priors.
    internal=active[a]&active[b]&(owner[a]==owner[b])
    active_idx=np.flatnonzero(active)
    lut_active=np.full(len(comp),-1,int); lut_active[active_idx]=np.arange(len(active_idx))
    _,raw_parts=connected_components(adjacency(lut_active[a[internal]],lut_active[b[internal]],np.ones(internal.sum()),len(active_idx)),directed=False)
    per_node=np.unique(np.column_stack((owner[active_idx],raw_parts)),axis=0)
    part_counts=np.bincount(per_node[:,0],minlength=n)
    for j in range(n):
        if tags[j] not in ('pooled_vug','pooled_storage') and part_counts[j]!=1:
            raise ValueError(f'Original component disconnected inside node {j}')
    portions=np.stack([np.bincount(owner[active],weights=source_pv[active]*(g['role'][active]==i),minlength=n) for i in (1,2,3)]).T
    nodes=[]
    xyz=g['xyz']
    for j,(seed,tag) in enumerate(zip(chosen,tags)):
        info=medium_summary(portions[j])
        r=info['dominant_role']
        member=np.flatnonzero(owner==j)
        assert len(np.unique(comp[member]))==1
        medium=MEDIA[ROLES.index(r)+1]
        case='compact_connected_storage_assumed_equilibrated' if info['mixed'] else 'single_medium'
        if tag=='local_completion':
            case='one_shared_state_per_original_local_component'
        elif tag=='remote':
            case='connected_remote_storage_with_finite_boundary_support'
        elif tag in ('pooled_vug','pooled_storage'):
            case='parallel_terminal_storage_sharing_pressure_pending_test'
        function=('fracture_carrier' if carrier and j<cfg['carrier_experiment']['flow_states'] else
                  'primary_cave_or_local_storage' if tag=='main' and r in ('C','Mv') else tag)
        nodes.append(dict(id=j,xyz=xyz[seed].tolist(),physical_function=function,role=r,medium=medium,anchor_medium=ROLE[int(g['role'][seed])],
                          scope=tag,source_component=int(comp[seed]),geometry_patch=int(seed),
                          pv=float(portions[j].sum()),pv_by_medium={k:float(x) for k,x in zip(MEDIA_KEYS,portions[j])},
                          geometric_volume_m3=float(900.*g['voxels'][member].sum()),classification=case,
                          sharing_requires_solver_test=bool(info['mixed'] or tag in ('local_completion','pooled_vug','pooled_storage')),**info))
    active_faces=active[a]&active[b]&(owner[a]!=owner[b])
    la,lb=owner[a[active_faces]],owner[b[active_faces]]
    key,inv=np.unique(np.minimum(la,lb)*n+np.maximum(la,lb),return_inverse=True)
    native=(g['role'][a[active_faces]]==3)|(g['role'][b[active_faces]]==3)
    areas=g['face_area'][active_faces]
    fa,ea=(np.bincount(inv,weights=areas*condition) for condition in (~native,native))
    edge_n=np.bincount(inv)
    length_ref=data['distance'][active_faces]
    edge_length=np.bincount(inv,weights=length_ref*areas)/np.bincount(inv,weights=areas)
    kappa=prior['viscosity_scaled_darcy_conversion']/prior['reference_viscosity_cP']
    links=[]
    for j,(l,r) in enumerate(zip(key//n,key%n)):
        assert nodes[l]['source_component']==nodes[r]['source_component']
        original_f=kappa*prior['permeability_mD']['flow']*fa[j]/edge_length[j]
        original_e=kappa*prior['permeability_mD']['exchange']*ea[j]/edge_length[j]
        rule=edge_semantics(nodes[l]['role'],nodes[r]['role'],original_f,original_e,ea[j]>0.)
        links.append(dict(a=int(l),b=int(r),source_interfaces=int(edge_n[j]),source_flow_area_m2=float(fa[j]),
                          source_exchange_area_m2=float(ea[j]),original_layer_Tflow_ref=float(original_f),
                          original_layer_Tex_ref=float(original_e),nominal_access_length_m=float(edge_length[j]),
                          transport_volume_m3=None,units=UNITS['Tflow'],**{k:float(v) if isinstance(v,np.floating) else v for k,v in rule.items()}))
    for x in pools:
        neighbors=[edge['a'] if edge['b']==x['node'] else edge['b'] for edge in links
                   if x['node'] in (edge['a'],edge['b'])]
        permitted={x['host']}|{y['node'] for y in pools if y['host']==x['node']}
        if set(neighbors)!=permitted:
            raise ValueError('A pooled storage node requires its documented parent and any terminal children')
    kept=[r for r in contacts if int(r['patch'])<0 or active[int(r['patch'])]]
    runs=completion_runs(kept,owner)
    for run in runs:
        run['WI']=(run['md_out']-run['md_in'])*prior['WI_ref_per_contact_m']
        run['WI_parameter_status']='synthetic_at_reference_viscosity'
    network=dict(schema_version='1.0', budget=n,units=UNITS,parameter_status='synthetic_prior',
                 coordinate_status='nominal_same_datum_unverified',nodes=nodes,links=links,wells=data['prior']['wells'],
                 completions=runs,component_count=int(len(np.unique(comp[active]))),
                 solver_contract=dict(reference_viscosity_cP=prior['reference_viscosity_cP'],
                                      mobility_convention='divide viscosity by reference viscosity once',
                                      geometry_scope=scope,independent_edge_storage_states=0))
    validate(network)
    status=np.full(len(comp),'unresolved_detached_near',dtype='U38')
    status[(~near)&~np.isin(comp,data['active'])]='excluded_detached_far'
    status[biggest&~active]='connected_far_dynamic_unknown'
    status[np.isin(comp,list(screened))]='micro_quarantined_dynamic_unknown'
    status[active&biggest]='active_main_near_or_corridor' if scope!='all' else 'active_main_full'
    status[np.isin(owner,[j for j,t in enumerate(tags) if t=='remote'])]='active_remote_equivalent'
    status[np.isin(owner,[j for j,t in enumerate(tags) if t=='local_completion'])]='active_local_completion'
    directory.mkdir()
    write(directory/'network.json',network)
    completion_ledger=[]
    for row in contacts:
        patch=int(row['patch'])
        mapped=int(owner[patch]) if patch>=0 else -1
        status_out='supported_held' if mapped>=0 else (str(status[patch]) if patch>=0 else row['status'])
        completion_ledger.append(dict(piece=int(row['piece']),well=row['well'],original_patch=patch,assigned_node=mapped,
            md_in=float(row['md_in']),md_out=float(row['md_out']),md_length=float(row['md_length']), status=status_out,
            WI_source_prior=float(row['md_length'])*prior['WI_ref_per_contact_m'] if patch>=0 else ''))
    table(directory/'completion_piece_ledger.csv',completion_ledger)
    table(directory/'nodes.csv',nodes)
    if pools:
        table(directory/'parallel_vug_pools.csv',pools)
    table(directory/'wells.csv',[dict(id=name) for name in network['wells']])
    table(directory/'completions.csv',runs)
    table(directory/'edges.csv',links)
    np.savez_compressed(directory/'source_mapping.npz',owner=owner,component=comp,source_voxels=g['voxels'],
                          source_role=g['role'],source_pv_prior=source_pv,state=status,geometry_patch=np.arange(len(owner)))
    records=[]
    for k in sorted(set(status)):
        for j,r in enumerate(ROLES,1):
            m=(status==k)&(g['role']==j)
            records.append(dict(state=k,source_medium=r,patches=int(m.sum()),voxels=int(g['voxels'][m].sum()),
                                nominal_volume_m3=int(g['voxels'][m].sum())*900,synthetic_nominal_pv=float(source_pv[m].sum()),field_PV_m3=''))
    table(directory/'storage_accounting.csv',records)
    metrics_result=metrics(network,g,owner,comp,body,screened)
    metrics_result.update(omitted_connected_PV=float(source_pv[biggest&~active].sum()),
                 omitted_micro_PV=float(source_pv[np.isin(comp,list(screened))].sum()),
                 supported_pieces_model=sum(len(x['pieces']) for x in runs), medium_interface_penalty=value)
    np.testing.assert_allclose(metrics_result['total_prior_pv'],source_pv[active].sum(),rtol=1.e-12)
    write(directory/'model_manifest.json',dict(metrics_result,scope=scope,release_stage='V2.0-A-R1',
          functional_constraint=('independent fracture carrier and exact common-host storage grouping' if carrier else
                               'role-specific anchors and original graph penalized across medium boundaries'),
          remote_membership='largest connected sources after near-corridor selection', solver_status='static_hypothesis'))
    return metrics_result


def run(root,configuration,output):
    cfg=yaml.safe_load(configuration.read_text(encoding='utf-8-sig'))
    data=geometry_input(root,cfg)
    output.mkdir(parents=True,exist_ok=False)
    (output/'builder_config.yaml').write_bytes(configuration.read_bytes())
    write(output/'input_manifest.json',dict(inputs=data['paths'],config_sha256=sha(configuration),stage='V2.0-A-R1'))
    table(output/'original_open_completion_pieces.csv',data['contacts'])
    p=output/'A_reference'; p.mkdir()
    write(p/'network.json',data['prior'])
    result=baseline_metrics(data)
    write(p/'audit.json',result)
    rows=[dict(case='A_reference',**result)]
    for case,scope,prune,penalty in [('B_full','all',False,None),('B_near_corridors','near',False,None),
             ('B_near_remote','remote',False,None),('C_micro_exclusion_test','all',True,None),('sensitivity_low_penalty','all',False,4.)]:
        diag=candidate(data,cfg,output/case,scope,prune,penalty)
        rows.append(dict(case=case,**diag))
        print(case,diag['reservoir_nodes'],diag['c_origin_assigned_to_c'],diag['mv_origin_assigned_to_mv'],diag['mixed_nodes'],diag['total_prior_pv'],flush=True)
    diag=candidate(data,cfg,output/'B_fracture_carrier',carrier=True)
    rows.append(dict(case='B_fracture_carrier',**diag))
    print('B_fracture_carrier',diag['reservoir_nodes'],diag['f_origin_assigned_to_f'],diag['c_origin_assigned_to_c'],diag['mv_origin_assigned_to_mv'],flush=True)
    cols=list(dict.fromkeys(k for row in rows for k in row))
    with (output/'candidate_comparison.csv').open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=cols); writer.writeheader(); writer.writerows(rows)


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output',type=Path)
    parser.add_argument('--config',type=Path,default=Path('configs/builder_r1.yaml'))
    args=parser.parse_args()
    with threadpool_limits(1):
        run(Path.cwd(),args.config,args.output)
