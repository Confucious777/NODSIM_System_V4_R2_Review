"""Extract common-host vug storage from geometrically connected reservoir assignments."""

from collections import Counter, defaultdict

import numpy as np
from scipy.sparse.csgraph import connected_components

from .build import adjacency


def pool_vugs(g, owner, chosen, tags, well_hosts, maximum_pools, radius, *, nested=False):
    n=len(owner)
    a,b=g['pairs'].T
    assigned=owner>=0
    vug=assigned&(g['role']==3)
    inside=vug[a]&vug[b]
    _,islands=connected_components(adjacency(a[inside],b[inside],np.ones(inside.sum()),n),directed=False)
    cross=vug[a]^vug[b]
    raw_vug=np.where(vug[a],a,b)[cross]
    outer=np.where(vug[a],b,a)[cross]
    neighbors=defaultdict(set)
    for i,j in zip(islands[raw_vug],outer):
        neighbors[int(i)].add(int(j))
    members=defaultdict(list)
    for i in np.flatnonzero(vug):
        members[int(islands[i])].append(int(i))
    protected=set(islands[np.r_[well_hosts,chosen]])
    proposals=defaultdict(list)
    for identity, patches in members.items():
        if identity in protected or identity not in neighbors:
            continue
        external=neighbors[identity]
        hosts=set(owner[list(external)])
        if len(hosts)!=1:
            continue
        host=next(iter(hosts))
        allowed=('main','pooled_storage') if nested else ('main',)
        if host<0 or tags[host] not in allowed or np.any(owner[patches]!=host):
            continue
        near=np.min(g['distance_m'][patches])<=radius
        proposals[(host,near)].append(identity)
    ranked=sorted(proposals,key=lambda key: (-sum(g['voxels'][members[i]].sum() for i in proposals[key]), key))
    accepted=[]
    for host,near in ranked:
        if len(accepted)>=maximum_pools:
            break
        trial=proposals[(host,near)]
        restored=set()
        original=np.flatnonzero(owner==host)
        owned=np.zeros(n,bool); owned[original]=True
        previous=np.full(n,-1,int); previous[original]=np.arange(len(original))
        current_edge=owned[a]&owned[b]
        expected,old_regions=connected_components(adjacency(previous[a[current_edge]],previous[b[current_edge]],np.ones(current_edge.sum()),len(original)),directed=False)
        starts=np.full(expected,len(original),int)
        np.minimum.at(starts,old_regions,np.arange(len(original)))
        anchors=original[starts]
        while True:
            detached=[i for i in trial if i not in restored]
            if not detached:
                break
            remaining=np.array(owned,copy=True)
            remaining[np.concatenate([members[i] for i in detached])]=False
            active=np.flatnonzero(remaining)
            lookup=np.full(n,-1,int); lookup[active]=np.arange(len(active))
            e=remaining[a]&remaining[b]
            count,regions=connected_components(adjacency(lookup[a[e]],lookup[b[e]],np.ones(e.sum()),len(active)),directed=False)
            if count==expected:
                break
            for i,anchor in enumerate(anchors):
                if not remaining[anchor]:
                    # A different surviving patch of the very same lobe can anchor its connectedness proof.
                    local=active[old_regions[previous[active]]==i]
                    if len(local):
                        anchors[i]=local[0]
            home=regions[lookup[anchors]]
            unreachable=set(active[regions!=home[old_regions[previous[active]]]].tolist())
            restore={i for i in detached if neighbors[i]&unreachable}
            if not restore:
                detached=[]
                break
            restored.update(restore)
        if not detached:
            continue
        all_patches=np.concatenate([members[i] for i in detached])
        new_node=len(chosen)
        owner[all_patches]=new_node
        chosen.append(int(all_patches[np.argmax(g['voxels'][all_patches])]))
        tags.append('pooled_vug')
        accepted.append(dict(node=new_node,host=host,raw_vug_islands=len(detached),
                             voxels=int(g['voxels'][all_patches].sum()),patches=len(all_patches),near_band=bool(near),
                             sharing='parallel terminal vugs with a common sole exposed reservoir host'))
    return accepted
