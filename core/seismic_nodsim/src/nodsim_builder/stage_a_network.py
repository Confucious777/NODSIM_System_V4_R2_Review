"""Directly construct functional reservoirs from raw-label geometry and actual well anchors."""

import argparse
from collections import Counter
from pathlib import Path
from time import perf_counter

import numpy as np
import psutil
import yaml
from scipy.sparse.csgraph import connected_components, dijkstra
from threadpoolctl import threadpool_limits

from nodsim_core.network import UNITS, validate, write
from .build import adjacency, sha, skeleton, table
from .stage_a_source import readcsv

MEDIA = {1:'cavity',2:'fracture',3:'vug',4:'matrix'}
ROLE = {1:'C',2:'F',3:'Mv',4:'Mm'}


def representatives(xyz, kind, voxels, near, trunk, hosts, comps, budget, cave_anchors, branch_anchors=()):
    groups=[np.flatnonzero(comps==i) for i in np.unique(comps)]
    distances=np.full(len(xyz),np.inf)
    selected=[]
    fixed=np.isin(np.arange(len(xyz)),hosts)
    mass=np.log1p(voxels)
    utility=(1.+mass)*(1.+near*.45+trunk*.6+fixed*.9)

    def add(node):
        selected.append(node)
        idx=groups[comps[node]]
        delta=xyz[idx]-xyz[node]
        distances[idx]=np.minimum(distances[idx],np.einsum('ij,ij->i',delta,delta))
        distances[node]=-1.

    if budget<len(groups) or budget>len(xyz):
        return None
    for group in groups:
        direct=group[fixed[group]]
        add(int(direct[np.argmax(utility[direct])]))
    for anchor in cave_anchors:
        if len(selected)>=budget:
            break
        if anchor not in selected:
            add(int(anchor))
    for medium in (1,2,3):
        for group in groups:
            if len(selected)>=budget:
                break
            mask=group[kind[group]==medium]
            if len(mask) and not any(comps[s]==comps[group[0]] and kind[s]==medium for s in selected):
                add(int(mask[np.argmax(utility[mask])]))
    for anchor in branch_anchors:
        if len(selected)>=budget:
            break
        if anchor not in selected:
            add(int(anchor))
    while len(selected)<budget:
        add(int(np.argmax(utility*(distances+1))))
    return np.array(selected,dtype=int)


def completion_runs(pieces, owner):
    runs=[]
    for piece in pieces:
        if int(piece['patch'])<0:
            continue
        node=int(owner[int(piece['patch'])])
        if node<0:
            raise ValueError('A directly intersected patch must remain owned online')
        well=piece['well']
        before,after=float(piece['md_in']),float(piece['md_out'])
        ends=([float(piece[f'{axis}_{side}']) for axis in 'xyz'] for side in ['in','out'])
        start,end=ends
        last=runs[-1] if runs else None
        if last and last['well']==well and last['schedule_line']==piece['schedule_line'] and last['node']==node and abs(last['md_out']-before)<1e-7:
            last['md_out']=after
            last['xyz_out']=end
            last['pieces'].append(int(piece['piece']))
        else:
            runs.append(dict(id=f'{well}:{len(runs)+1}',well=well,node=node,md_in=before,md_out=after,xyz_in=start,xyz_out=end,
                             schedule_line=piece['schedule_line'],pieces=[int(piece['piece'])],coordinate_status='conditional_nominal'))
    return runs


def write_ledgers(output, original, xyz, roles, comp, count, distance, owner, seeds, near, trunk, touched, volume):
    nearest=np.where(np.isfinite(distance),distance,np.nan)
    activity=np.full(len(roles),'unresolved',dtype='<U24')
    activity[~touched & ~near]='excluded_detached_far'
    activity[touched]='equivalent_far_connected'
    activity[touched & near]='merged_near_connected'
    activity[seeds]='retained_representative'
    records=dict(patch=original,owner=owner,xyz=xyz,kind=roles,component=comp,voxels=count,nominal_volume_m3=volume,
                 nearest_sampled_open_md_m=nearest,main_path=trunk,state=activity,near=near)
    np.savez_compressed(output/'source_mapping.npz',**records)
    with (output/'source_mapping.csv').open('w',encoding='utf-8-sig',newline='') as f:
        import csv
        w=csv.writer(f)
        w.writerow(['patch','owner','x','y','z','kind','component','voxels','nominal_volume_m3','sampled_distance_m','main_path','state'])
        for i in range(len(roles)):
            w.writerow([i,int(owner[i]),*xyz[i],ROLE[int(roles[i])],int(comp[i]),int(count[i]),float(volume[i]),
                       float(nearest[i]) if np.isfinite(nearest[i]) else '',int(trunk[i]),activity[i]])
    def storage(mask, reason, filename):
        rows=[dict(category=ROLE[kind], patch_count=int((mask&(roles==kind)).sum()),
                   sample_count=int(count[mask&(roles==kind)].sum()), nominal_geometric_m3=float(volume[mask&(roles==kind)].sum()),
                   physical_PV_m3='',reason=reason) for kind in (1,2,3)]
        table(output/filename,rows)
    storage(activity=='excluded_detached_far','far and detached under the conditional six-face graph','excluded_storage.csv')
    storage(activity=='unresolved','within search vicinity without a supported contact to the well network','unresolved_storage.csv')
    return activity


def cave_systems(geom, active, contacts, radius, min_size):
    n=len(active)
    a,b=geom['pairs'].T
    role,volume,dist=geom['role'],geom['voxels'],geom['distance_m']
    keep=(role[a]==1)&(role[b]==1)&active[a]&active[b]
    _, ids=connected_components(adjacency(a[keep],b[keep],np.ones(keep.sum()),n),directed=False)
    cave=np.flatnonzero(active&(role==1))
    groups={}
    for index in cave:
        groups.setdefault(int(ids[index]),[]).append(int(index))
    hit=set(contacts.tolist())
    rows=[]
    for identity,members in groups.items():
        direct=sorted(hit.intersection(members))
        champion=max(direct or members,key=lambda i:volume[i])
        rows.append(dict(group=identity,representative=champion,voxels=int(volume[members].sum()),
                    patches=len(members),near=bool(np.min(dist[members])<=radius),direct_contact=bool(direct)))
    offshore=max((r for r in rows if not r['near']),key=lambda r:r['voxels'],default=None)
    selected=[r for r in rows if r['direct_contact'] or (r['near'] and r['voxels']>=min_size) or r is offshore]
    selected.sort(key=lambda r:(not r['direct_contact'],not r['near'],-r['voxels']))
    return rows,np.asarray([r['representative'] for r in selected],dtype=int)


def candidate(cfg, checkpoint, output, budget, radius, source, cave_threshold=None, *, branches=()):
    tick=perf_counter()
    geom,pieces,wellnames,tcc,cc,active,source_paths=source
    roles_all,xyz_all,count_all=geom['role'],geom['xyz'],geom['voxels']
    distance=geom['distance_m']
    live=np.flatnonzero(active)
    n=len(live)
    lut=np.full(len(active),-1,int)
    lut[live]=np.arange(n)
    comp=np.unique(cc[live],return_inverse=True)[1]
    kind=roles_all[live]
    count=count_all[live]
    point=xyz_all[live]
    supported=np.unique([int(r['patch']) for r in pieces if int(r['patch'])>=0])
    hosts=lut[supported]
    edge_ok=active[geom['pairs']].all(axis=1)
    a,b=lut[geom['pairs'][edge_ok]].T
    areas=geom['face_area'][edge_ok]
    length=np.maximum(4.,np.linalg.norm(point[a]-point[b],axis=1))
    near=distance[live]<=radius
    trunk=source_paths[0][live]
    cave_threshold=cfg['near_cavity_min_voxels'] if cave_threshold is None else cave_threshold
    caves, cave_anchors=cave_systems(geom,active,supported,radius,cave_threshold)
    seeds=representatives(point,kind,count,near,trunk,hosts,comp,budget,lut[cave_anchors],lut[list(branches)])
    if seeds is None:
        return dict(reservoir=budget,status='FAIL',reason=f'{len(tcc)} independently contacted geometry components set a lower bound',radius_m=radius)
    graph=adjacency(a,b,length*np.where(kind[a]!=kind[b],cfg['partition_cross_medium_cost'],1.),n)
    _,_,origin=dijkstra(graph,indices=seeds,min_only=True,return_predecessors=True)
    seed_owner=np.full(n,-1,int)
    seed_owner[seeds]=np.arange(budget)
    if (origin<0).any():
        raise ValueError('Orphan contact on the retained graph')
    local=seed_owner[origin]
    stays=local[a]==local[b]
    if connected_components(adjacency(a[stays],b[stays],np.ones(stays.sum()),n),directed=False,return_labels=False)!=budget:
        raise ValueError('Original connected ownership is required')
    if not np.array_equal(comp,comp[seeds[local]]):
        raise ValueError('Independent physical systems cannot share the same reservoir state')
    owner=np.full(len(active),-1,int)
    owner[live]=local
    xx,yy=local[a[~stays]],local[b[~stays]]
    kk,inv=np.unique(np.minimum(xx,yy)*budget+np.maximum(xx,yy),return_inverse=True)
    exchange=(kind[a[~stays]]>=3)|(kind[b[~stays]]>=3)
    q=cfg['provisional_parameters']
    per_cell=float(np.prod(cfg['geometry_support_m']))
    volume=count_all.astype(float)*per_cell
    prior=volume[live]*np.asarray([q['porosity_fraction'][ROLE[int(x)]] for x in kind])
    parts={name:np.bincount(local,weights=prior*(kind==key),minlength=budget) for key,name in MEDIA.items()}
    geometry_sizes=np.bincount(local,weights=volume[live],minlength=budget)
    nodes=[dict(id=i,xyz=point[seed].tolist(),medium=MEDIA[int(kind[seed])],role=ROLE[int(kind[seed])],
           pv=float(sum(v[i] for v in parts.values())),pv_by_medium={k:float(v[i]) for k,v in parts.items()},
           geometry_volume_m3=float(geometry_sizes[i]),geometry_patch=int(live[seed]),
           source_component=int(cc[live[seed]]),pv_status='synthetic assumption on nominal geometric volume') for i,seed in enumerate(seeds)]
    # Aggregate boundary areas by type, and include a nonzero macro access length for each link.
    flow_area=np.bincount(inv,weights=areas[~stays]*(~exchange))
    exchange_area=np.bincount(inv,weights=areas[~stays]*exchange)
    support_count=np.bincount(inv)
    macro_a,macro_b=kk//budget,kk%budget
    lengths=np.maximum(4.,np.linalg.norm(point[seeds[macro_a]]-point[seeds[macro_b]],axis=1))
    within=adjacency(a[stays],b[stays],length[stays],n)
    access=dijkstra(within,indices=seeds,min_only=True)
    access_length=access[a[~stays]]+length[~stays]+access[b[~stays]]
    admissible_flow=np.full(len(kk),np.inf)
    np.minimum.at(admissible_flow,inv[~exchange],access_length[~exchange])
    factor=.085273
    edges=[]
    for i,(l,r) in enumerate(zip(macro_a,macro_b)):
        edges.append(dict(a=int(l),b=int(r),Tflow=float(factor*q['permeability_mD']['flow']*flow_area[i]/lengths[i]),
                          Tex=float(factor*q['permeability_mD']['exchange']*exchange_area[i]/lengths[i]),
                          representative_separation_m=float(lengths[i]),
                          channel_length_m=float(admissible_flow[i]) if np.isfinite(admissible_flow[i]) else None, transport_volume_m3=None,transport_volume_status='await_channel_calibration',
                          independent_transport_states=0,source_interfaces=int(support_count[i]),
                          flow_face_area_m2=float(flow_area[i]),exchange_face_area_m2=float(exchange_area[i]),
                          parameter_status='synthetic permeability and nominal contact area'))
    runs=completion_runs(pieces,owner)
    for run in runs:
        run['WI']=(run['md_out']-run['md_in'])*q['WI_per_contact_m']
        run['WI_status']='synthetic per metre of positive seismic support'
    network=dict(schema_version='1.0', budget=budget, units=UNITS, parameter_status='synthetic_prior',
                 coordinate_status='nominal_same_datum_unverified', nodes=nodes, links=edges,wells=wellnames,completions=runs,component_count=len(tcc))
    audit=validate(network)
    actual_pairs=set(kk.tolist())
    image_paths=[]
    for raw_path in source_paths[1]:
        image=[int(owner[v]) for v in raw_path]
        if any((min(l,r)*budget+max(l,r)) not in actual_pairs for l,r in zip(image[:-1],image[1:]) if l!=r):
            raise ValueError('An original contact path has a disconnected image')
        image_paths.append(dict(patches=[int(v) for v in raw_path],nodes=image))
    np.testing.assert_allclose(audit['pv'],prior.sum(),rtol=1.e-12)
    output.mkdir(parents=True,exist_ok=False)
    state=write_ledgers(output,np.arange(len(active)),xyz_all,roles_all,cc,count_all,distance,owner,live[seeds],distance<=radius,source_paths[0],active,volume)
    table(output/'cavity_systems.csv',[dict(r,selected_anchor=r['representative'] in set(cave_anchors.tolist()),
          explicit_node=r['representative'] in set(live[seeds].tolist())) for r in caves])
    table(output/'nodes.csv',[{**x,'xyz':str(x['xyz']),'pv_by_medium':str(x['pv_by_medium'])} for x in nodes])
    table(output/'edges.csv',edges)
    table(output/'wells.csv',[dict(id=name,role='W',contact_status='conditional_nominal') for name in wellnames])
    table(output/'completions.csv',runs)
    bounds=q['sensitivity_multiplier']
    write(output/'network.json',network)
    write(output/'parameter_bounds.json',dict(status='engineering exploration bounds; field values unknown',
          ranges={k:bounds for k in ('PV_multiplier','Tflow_multiplier','Tex_multiplier','WI_multiplier')},
          geometry_depth_m='nominal; sea-level/KB datum unverified', independent_effective_matrix_pv_m3=None))
    write(output/'main_paths.json',dict(paths=image_paths,evidence='shortest original six-face patch paths from source well contacts'))
    (output/'builder_config.yaml').write_text(yaml.safe_dump(dict(cfg,current_budget=budget,preferred_radius_m=radius),allow_unicode=True,sort_keys=False),encoding='utf-8')
    present=len(np.unique(np.c_[comp,kind],axis=0))
    represented=len(np.unique(np.c_[comp[seeds],kind[seeds]],axis=0))
    nontrivial=sum(len(set(p['nodes']))>1 for p in image_paths)
    anchor_hits=int(np.isin(cave_anchors,live[seeds]).sum())
    status='PASS' if represented==present and anchor_hits==len(cave_anchors) and (nontrivial>0 or not image_paths) else 'FAIL'
    summary=dict(reservoir=budget,status=status,role=f'{Counter(node["role"] for node in nodes)}',radius_m=radius,
                 W=len(wellnames),C=sum(node['role']=='C' for node in nodes),F=sum(node['role']=='F' for node in nodes),
                 Mv=sum(node['role']=='Mv' for node in nodes),Mm=0,flow=sum(v['Tflow']>0 for v in edges),
                 exchange=sum(v['Tex']>0 for v in edges),well_links=len(runs),independent_components=audit['components'],
                 source_contact_pieces=sum(len(c['pieces']) for c in runs),source_components_and_media=present,
                 explicit_components_and_media=represented,main_paths=len(image_paths),nontrivial_main_paths=nontrivial,
                 active_voxels=int(count_all[active].sum()),equivalent_voxels=int(count_all[active & (state!='retained_representative')].sum()),
                 excluded_voxels=int(count_all[state=='excluded_detached_far'].sum()),unresolved_voxels=int(count_all[state=='unresolved'].sum()),
                 PV_prior=float(prior.sum()),reservoir_pressure_states=budget,expected_node_transport_control_volumes=budget,
                 candidate_cavity_systems=len(caves),candidate_major_cavities=len(cave_anchors),
                 explicit_major_cavities=anchor_hits,near_cavity_min_voxels=cave_threshold,
                 branch_anchor_count=len(branches),explicit_branch_anchors=int(np.isin(branches,live[seeds]).sum()),
                 additional_internal_states=0, elapsed_s=perf_counter()-tick,peak_working_set_bytes=getattr(mem := psutil.Process().memory_info(), "peak_wset", mem.rss))
    write(output/'model_manifest.json',dict(summary,protocol='1.0',name='NODSIM V2.0-A',source_checkpoint=str(checkpoint),
          inputs_sha256={k:sha(checkpoint/k) for k in ('geometric_support.npz','open_completion_geometry.csv')},
          status=status,assessment_scope='conditional static topology, functional coverage and ownership only',
          hydraulic_status='initial prior pending field calibration'))
    return summary


def run(checkpoint, output, configuration):
    cfg=yaml.safe_load(configuration.read_text(encoding='utf-8-sig'))
    with np.load(checkpoint/'geometric_support.npz',allow_pickle=False) as archive:
        geom={k:archive[k] for k in archive.files}
    pieces=readcsv(checkpoint/'open_completion_geometry.csv')
    wellnames=sorted({x['well'] for x in pieces})
    patches=np.unique([int(r['patch']) for r in pieces if int(r['patch'])>=0])
    if set(wellnames)!={r['well'] for r in pieces if int(r['patch'])>=0}:
        raise ValueError('One or more actual wells have no supported nominal contact, see source evidence')
    geox=geom['xyz']
    ap,bp=geom['pairs'].T
    g=adjacency(ap,bp,np.maximum(4.,np.linalg.norm(geox[ap]-geox[bp],axis=1)),len(geox))
    total,cc=connected_components(g,directed=False)
    tcc=np.unique(cc[patches])
    active=np.isin(cc,tcc)
    print('geometric components',total,'contacted',len(tcc),'original contact patches',len(patches),flush=True)
    src_paths=skeleton(g,patches,cc)
    output.mkdir(parents=True,exist_ok=False)
    comp_rows=[]
    for i in tcc:
        mask=cc==i
        state=geom['role'][mask]
        wells=sorted({r['well'] for r in pieces if int(r['patch'])>=0 and cc[int(r['patch'])]==i})
        comp_rows.append(dict(component=int(i),patches=int(mask.sum()),voxels=int(geom['voxels'][mask].sum()),
                              wells='|'.join(wells),present_media='|'.join(ROLE[j] for j in np.unique(state))))
    table(output/'contacted_components.csv',comp_rows)
    common=(geom,pieces,wellnames,tcc,cc,active,src_paths)
    results=[]
    radius=cfg['preferred_radius_m']
    for budget in cfg['candidate_budgets']:
        result=candidate(cfg,checkpoint,output/f'n{budget:03}',budget,radius,common)
        results.append(result)
        print(result,flush=True)
    smallest=min([x['reservoir'] for x in results if x['status']=='PASS'],default=None)
    import csv
    with (output/'candidate_summary.csv').open('w',encoding='utf-8-sig',newline='') as stream:
        cols=list(dict.fromkeys(k for r in results for k in r))
        w=csv.DictWriter(stream,fieldnames=cols)
        w.writeheader(); w.writerows(results)
    if smallest is not None:
        alternatives=[]
        for alt in (300,800):
            alternatives.append(candidate(cfg,checkpoint,output/f'r{alt}_n{smallest:03}',smallest,alt,common))
        for voxels in (500,2000):
            alternatives.append(candidate(cfg,checkpoint,output/f'c{voxels}_n{smallest:03}',smallest,radius,common,voxels))
        table(output/'clustering_sensitivity.csv',alternatives)
    report=[]
    for r in cfg['radius_candidates_m']:
        near=geom['distance_m']<=r
        report.append(dict(radius_m=r,near_patches=int(near.sum()),near_voxels=int(geom['voxels'][near].sum()),
                           near_contacted=int(geom['voxels'][near&active].sum()),
                           near_detached=int(geom['voxels'][near&~active].sum()),
                           far_connected=int(geom['voxels'][~near&active].sum())))
    table(output/'distance_sensitivity.csv',report)
    write(output/'selection.json',dict(recommended_budget=smallest,original_contacted_components=len(tcc),
          full_raw_components=int(total),old_reference_components=19,original_contact_patches=len(patches),
          original_open_pieces=len(pieces),raw_supported_pieces=int(sum(int(r['patch'])>=0 for r in pieces)),
          geometry_patch_count=len(geox),status='conditional static candidate selection'))


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('checkpoint',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('--config',type=Path,default=Path('configs/builder_config.yaml'))
    args=parser.parse_args()
    with threadpool_limits(1):
        run(args.checkpoint,args.output,args.config)
