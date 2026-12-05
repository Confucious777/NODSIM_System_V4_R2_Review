"""Small deterministic 2-D static graph reference; no physical simulation."""
from collections import Counter, defaultdict
import numpy as np
from scipy.ndimage import label, generate_binary_structure


def build(a):
    D,F,C,V,P = (np.asarray(a[k], dtype=np.float64) for k in ('D','F','C','V','P'))
    b = 9.999999747378752e-6
    c = np.isfinite(C) & (C > b)
    f = np.isfinite(F) & ((F >= .01) | (np.isfinite(D) & (D >= .25) & (F >= .005))) & ~c
    v = np.isfinite(V) & (V > b) & ~c & ~f
    L = np.zeros(c.shape, dtype=np.int32)
    nodes = []
    structure = generate_binary_structure(2, 1)
    for kind,mask in [('C',c),('F',f),('M',v)]:
        slices = [(slice(0,c.shape[0]), slice(0,c.shape[1]))] if kind != 'F' else [(slice(i,min(i+8,c.shape[0])),slice(j,min(j+8,c.shape[1]))) for i in range(0,c.shape[0],8) for j in range(0,c.shape[1],8)]
        for sl in slices:
            local,n = label(mask[sl], structure=structure)
            for t in range(1,n+1):
                idx=len(nodes)+1
                L[sl][local==t]=idx
                rr,cc=np.where(L==idx)
                s=P[rr,cc]; s=s[np.isfinite(s)]
                nodes.append(dict(node_id=idx,node_type=kind,subtype={'C':'cave','F':'channel','M':'vug'}[kind],n_voxels=len(rr),il_min=int(rr.min()+605),il_max=int(rr.max()+605),xl_min=int(cc.min()+610),xl_max=int(cc.max()+610),il_mean=float(rr.mean()+605),xl_mean=float(cc.mean()+610),k_mean=204,porosity_sum_raw=float(s.sum(dtype=np.float64)),fracture_mean_raw=float(F[rr,cc].mean()),fault_mean_raw=float(D[rr,cc].mean()),min_flat_index=int(np.ravel_multi_index((rr,cc),c.shape).min())))
    contact=defaultdict(lambda:[0,0]); types={n['node_id']:n['node_type'] for n in nodes}
    for axis,(left,right) in enumerate(((L[:-1,:],L[1:,:]),(L[:,:-1],L[:,1:]))):
        valid=(left>0)&(right>0)&(left!=right)
        for i,j in zip(left[valid],right[valid]):
            contact[tuple(sorted((int(i),int(j))))][axis]+=1
    edges=[]; omitted=[]
    for (i,j),counts in sorted(contact.items()):
        t='omitted_mm' if types[i]==types[j]=='M' else 'exchange' if 'M' in (types[i],types[j]) else 'flow'
        r=dict(src_id=i,dst_id=j,edge_type=t,face_count_axis_0=counts[0],face_count_axis_1=counts[1],face_count_total=sum(counts))
        (omitted if t=='omitted_mm' else edges).append(r)
    assert (L>0).sum()==sum(n['n_voxels'] for n in nodes)
    assert not (c&f).any() and not (c&v).any() and not (f&v).any()
    assert np.array_equal(L>0,c|f|v)
    summary=dict(node_counts=dict(Counter(n['node_type'] for n in nodes)),edge_counts=dict(Counter(e['edge_type'] for e in edges)),assigned_voxels=int((L>0).sum()),unassigned_voxels=int((L==0).sum()),omitted_mm_count=len(omitted),physical_status='index_only',porosity_sum_assigned=float(P[L>0].sum(dtype=np.float64)))
    return L,nodes,edges,omitted,summary
