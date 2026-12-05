"""Separate the main fracture carrier before assigning attached storage."""

import ast
from collections import defaultdict

import numpy as np
from scipy.sparse.csgraph import connected_components, dijkstra

from .build import adjacency
from .stage_a_branch import priorities


def connected_components_for(g, mask):
    a,b=g['pairs'].T
    edge=mask[a]&mask[b]
    return connected_components(adjacency(a[edge],b[edge],np.ones(edge.sum()),len(mask)),directed=False)[1]


def focus_anchors(data, connected_fracture, qty, pin_paths):
    g=data['g']; xyz=g['xyz']
    archive=np.flatnonzero(connected_fracture)
    importance=np.zeros(len(xyz))
    for row in data['routes']:
        for key in ('primary_patch_ids','alternative_patch_ids'):
            importance[ast.literal_eval(row[key])]+=1.
    score=(1.+np.log1p(g['voxels'][archive]))*(1.+.45*np.log1p(importance[archive]))*(1.+.5*(g['distance_m'][archive]<=500))
    path_candidates=priorities(data['routes'],xyz,g['role'],g['voxels']) if pin_paths else []
    chosen=[i for i in path_candidates if connected_fracture[i]][:qty]
    if len(chosen)==qty:
        return chosen
    if not chosen:
        chosen=[int(archive[score.argmax()])]
    nearest=np.full(len(archive),np.inf)
    for _ in range(len(chosen),qty):
        d=xyz[archive]-xyz[chosen[-1]]
        nearest=np.minimum(nearest,np.einsum('ij,ij->i',d,d))
        weight=nearest*score
        weight[np.isin(archive,chosen)]=-1.
        chosen.append(int(archive[weight.argmax()]))
    return chosen


def fracture_storage(data, cfg, biggest, cave, near):
    g=data['g']; a,b=g['pairs'].T
    media=g['role']; size=g['voxels']; length=data['distance']
    pure=biggest&(media==2)
    labels=connected_components_for(g,pure)
    home=np.bincount(labels,weights=pure*size).argmax()
    carrier=pure&(labels==home)
    core_seeds=focus_anchors(data,carrier,cfg['carrier_experiment']['flow_states'],cfg['carrier_experiment'].get('pin_paths',False))
    keep=carrier[a]&carrier[b]
    _,_,origin=dijkstra(adjacency(a[keep],b[keep],length[keep],len(size)),indices=core_seeds,min_only=True,return_predecessors=True)
    owner=np.full(len(size),-1,int)
    lookup={i:j for j,i in enumerate(core_seeds)}
    owner[carrier]=[lookup[i] for i in origin[carrier]]
    chosen=list(core_seeds)
    tags=['main']*len(chosen)
    outside=biggest&~carrier
    lobe=connected_components_for(g,outside)
    parts=defaultdict(list)
    for i in np.flatnonzero(outside):
        parts[int(lobe[i])].append(int(i))
    edge=(outside[a]&carrier[b])|(outside[b]&carrier[a])
    outside_edge=np.where(outside[a],a,b)[edge]
    carrier_edge=np.where(carrier[a],a,b)[edge]
    boundary=defaultdict(lambda:defaultdict(float))
    for unit,anchor,area in zip(lobe[outside_edge],owner[carrier_edge],g['face_area'][edge]):
        boundary[int(unit)][int(anchor)]+=float(area)
    if set(parts)!=set(boundary):
        raise ValueError('Every residual component inside the contacted body must have actual fracture-carrier attachment')
    mandatory=set(lobe[cave])
    wells=set(lobe[data['hosts'][outside[data['hosts']]]])
    phi=np.array([0.] + [cfg['prior']['porosity_fraction'][r] for r in ('C','F','Mv')])
    pv=900.*size*phi[media]
    coherent=[]
    terminal=defaultdict(list)
    for k,j in parts.items():
        ext=boundary[k]
        strongest=max(ext,key=ext.get)
        owner[j]=strongest
        if k in mandatory or (k in wells and size[j].sum()>=cfg['carrier_experiment']['well_lobe_min_voxels']):
            coherent.append(k)
        elif len(ext)==1 and k not in wells:
            volumes=np.bincount(media[j],weights=pv[j],minlength=4)
            primary=int(volumes.argmax())
            if primary not in (1,3):
                continue
            # Compare plausible response classes at the same host and distance band.
            terminal[(strongest,primary,bool(np.any(near[j])))].append(k)
    for k in sorted(coherent,key=lambda x:(x not in mandatory,-pv[parts[x]].sum(),x)):
        group=parts[k]
        owner[group]=len(chosen)
        chosen.append(int(max(group,key=lambda i:pv[i])))
        tags.append('main')
    found=[]
    limit=cfg['carrier_experiment']['maximum_primary_units']-len(chosen)
    rank=sorted(terminal,key=lambda k:(-sum(pv[parts[l]].sum() for l in terminal[k]) *
                                       (cfg['carrier_experiment']['vug_rank_weight'] if k[1]==3 else 1.),k))
    for host,mode,band in rank[:max(limit,0)]:
        pool=terminal[host,mode,band]
        patch=np.concatenate([parts[i] for i in pool])
        node=len(chosen)
        owner[patch]=node
        chosen.append(int(patch[pv[patch].argmax()]))
        tags.append('pooled_storage')
        found.append(dict(node=node,host=host,raw_vug_islands=len(pool),voxels=int(size[patch].sum()),patches=len(patch),
                          near_band=bool(band),sharing='same sole carrier host, same dominant source medium and distance band'))
    return owner,chosen,tags,found
