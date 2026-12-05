"""Shared-face samples from the 2026-12-02 interface audit, on aligned local arrays."""
import numpy as np

KEYS="DFCVPMIR"

def aggregate_edges(index, vals_a, vals_b, flip, meansum, count, suspect, reject_negative):
    for i in range(len(index)):
        edge=index[i]
        for side in range(2):
            v=vals_a[i] if ((side==0) != flip[i]) else vals_b[i]
            if np.isfinite(v):
                if reject_negative and v<0:
                    suspect[edge,side]+=1
                else:
                    count[edge,side]+=1
                    meansum[edge,side]+=v


def face_scan(labels, centers, edges, slab=16, arrays=None):
    """Gather each unlike occupied +axis face exactly once. Centers use local array indices."""
    N=len(centers)+1
    code=edges[:,0].astype('i8')*N+edges[:,1]
    order=np.argsort(code); sorted_code=code[order]
    if np.any(np.diff(sorted_code)<=0):raise ValueError('Edges must be unique')
    counts=np.zeros((len(edges),3),'i4'); shape_sum=np.zeros(len(edges))
    sums=np.zeros((8,len(edges),2)) if arrays is not None else None
    visits=np.zeros((8,len(edges),2),'i4') if arrays is not None else None
    suspect=np.zeros((8,len(edges),2),'i4') if arrays is not None else None
    for start in range(0,labels.shape[0],slab):
        end=min(start+slab,labels.shape[0]); halo=min(end+1,labels.shape[0]); view=labels[start:halo]
        if arrays is not None:
            attr={key: values[start:halo] for key, values in arrays.items()}
        for axis in range(3):
            lo=[slice(0,end-start),slice(None),slice(None)];hi=lo.copy()
            if axis==0:lo[0]=slice(0,halo-start-1);hi[0]=slice(1,halo-start)
            else:lo[axis]=slice(None,-1);hi[axis]=slice(1,None)
            left=view[tuple(lo)];right=view[tuple(hi)]
            x=np.nonzero((left>0)&(right>0)&(left!=right));
            if not len(x[0]):continue
            a=left[x];b=right[x];flip=a>b
            keys=np.minimum(a,b).astype('i8')*N+np.maximum(a,b)
            pos=np.searchsorted(sorted_code,keys)
            if (pos>=len(code)).any() or not np.array_equal(sorted_code[pos],keys):raise ValueError('Unknown face pair')
            edge=order[pos];np.add.at(counts[:,axis],edge,1)
            plane=x[axis]+.5+(start if axis==0 else 0)
            da=np.maximum(.5,abs(centers[a-1,axis]-plane));db=np.maximum(.5,abs(centers[b-1,axis]-plane))
            np.add.at(shape_sum,edge,1/(da+db))
            if arrays is not None:
                for j,k in enumerate(KEYS):
                    aggregate_edges(edge,attr[k][tuple(lo)][x],attr[k][tuple(hi)][x],flip,sums[j],visits[j],suspect[j],k=='M')
    if not np.array_equal(counts,edges[:,2:]):raise AssertionError('Direction counts differ from stored graph')
    if np.any(shape_sum<=0):raise AssertionError('Empty geometric contact')
    result={'faces':counts,'g_facecount_unit':counts.sum(axis=1),'g_halfdistance_unit':shape_sum}
    if sums is not None:result.update(raw_sum=sums,valid_count=visits,suspect_count=suspect)
    return result
