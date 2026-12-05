"""Original raw node statistics on already aligned local attribute windows."""
import numpy as np

def node_stats(labels,types,bounds,arrays,slab,save_features):
    shape=labels.shape; N=len(types)
    n=np.zeros(N,np.int64); sums=np.zeros((N,3)); lo=np.full((N,3),32767,np.int16); hi=np.full((N,3),-1,np.int16)
    psum=np.zeros(N); fcounts=np.zeros((8,N),np.int64) if save_features else None
    fsum=np.zeros((8,N)) if save_features else None
    for a in range(0,shape[0],slab):
        b=min(shape[0],a+slab); region=labels[a:b]; rr=np.flatnonzero(region); ids=region.reshape(-1)[rr]
        if not len(ids):continue
        n+=np.bincount(ids,minlength=N)
        coords=np.unravel_index(rr,region.shape)
        for ax,z in enumerate(coords):
            c=z+a if ax==0 else z
            sums[:,ax]+=np.bincount(ids,weights=c,minlength=N)
            np.minimum.at(lo[:,ax],ids,c);np.maximum.at(hi[:,ax],ids,c)
        batch={key: values[a:b] for key, values in arrays.items()}
        for ind,key in enumerate('DFCVPMIR' if save_features else 'P'):
            vals=batch[key].reshape(-1)[rr];valid=np.isfinite(vals)
            # Negative microfracture samples are audited separately and excluded from averages.
            if key=='M':valid&=vals>=0
            cnt=np.bincount(ids[valid],minlength=N); weighted=np.bincount(ids[valid],weights=vals[valid],minlength=N)
            if key=='P':psum+=weighted
            if save_features: fcounts[ind]+=cnt;fsum[ind]+=weighted
    assert n.sum()==np.count_nonzero(labels)
    center=sums[1:]/n[1:,None]; base=np.array([bounds[0][0]+500,bounds[1][0]+610,bounds[2][0]])
    return n,psum,center+base,lo[1:]+base,hi[1:]+base,fsum,fcounts
