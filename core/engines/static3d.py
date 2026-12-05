"""Index-domain seismic objects and conservative geometric contact accounting."""
import numpy as np
from scipy import ndimage as ndi
from scipy import sparse

FACE = ndi.generate_binary_structure(3, 1)
BG = 9.999999747378752e-6
ENGINES = {}

def classify(arrays, config):
    fault, fracture, cave, vug = (arrays[k] for k in 'DFCV')
    c = np.isfinite(cave) & (cave > BG)
    strong = ((fracture >= config['f_high']) |
              ((fault >= config['d_high']) & (fracture >= config['f_joint']))) & ~c
    if config['mode'] == 'hysteresis':
        strong = ndi.binary_propagation(strong, FACE, mask=(fracture >= config['f_joint']) & ~c)
    result = np.zeros(fracture.shape,np.uint8)
    if arrays.get('matrix_mask') is not None:
        result[arrays['matrix_mask']] = 4
    result[np.isfinite(vug) & (vug > BG)] = 3
    result[strong] = 2
    result[c] = 1
    return result

def bricks(start, length, size):
    x = 0
    while x < length:
        y = min(length, x + size - (start + x) % size)
        yield slice(x,y)
        x=y

def root_of(parent, value):
    while parent[value] != value:
        parent[value] = parent[parent[value]]
        value = parent[value]
    return value

def merge(parent, pairs):
    for a,b in pairs:
        a=root_of(parent,a); b=root_of(parent,b)
        if a!=b:
            if a>b: a,b=b,a
            parent[b]=a

def assign_stable(labels, parent, lookup, count):
    for i in range(labels.size):
        old = labels[i]
        if old:
            r=root_of(parent,old)
            if lookup[r]==0:
                count+=1
                lookup[r]=count
            labels[i]=lookup[r]
    return count

def label_objects(classes, origin, block, slab, out=None):
    """Merge global C/vug across I/O slabs, F/matrix inside fixed global bricks."""
    if slab % block:
        raise ValueError('I/O slab must be a multiple of the independent object brick size')
    shape=classes.shape
    labels = (np.lib.format.open_memmap(out, mode='w+',dtype='int32',shape=shape)
              if out else np.zeros(shape,np.int32))
    type_parts=[np.zeros(1,np.uint8)]; joins=[]; next_id=0
    i_slices=list(bricks(origin[0],shape[0],block))
    j_slices=list(bricks(origin[1],shape[1],block))
    k_slices=list(bricks(origin[2],shape[2],block))
    i_starts=[i.start for i in i_slices]; j_starts=[j.start for j in j_slices]; k_starts=[k.start for k in k_slices]
    for pos in range(0,len(i_slices),slab//block):
        a=i_slices[pos].start; b=i_slices[min(pos+slab//block,len(i_slices))-1].stop
        values=np.asarray(classes[a:b]); loc=np.zeros(values.shape,np.int32)
        for kind in (1,3):
            part, n = ndi.label(values==kind, FACE)
            chosen = part!=0
            loc[chosen]=part[chosen]+next_id
            next_id+=n; type_parts.append(np.full(n,kind,np.uint8))
        for kind in (2,4):
            mask=values==kind
            splits=np.asarray(i_starts[pos:pos+slab//block])-a
            active=np.logical_or.reduceat(np.logical_or.reduceat(np.logical_or.reduceat(mask,splits,axis=0),j_starts,axis=1),k_starts,axis=2)
            for i,j,k in np.argwhere(active):
                islice=i_slices[pos+i]
                key=(slice(islice.start-a,islice.stop-a),j_slices[j],k_slices[k])
                part,n=ndi.label(mask[key],FACE); chosen=part!=0
                loc[key][chosen]=part[chosen]+next_id
                next_id+=n; type_parts.append(np.full(n,kind,np.uint8))
        if a:
            previous=np.asarray(classes[a-1]); both=(previous==values[0])&((previous==1)|(previous==3))
            joins.append(np.unique(np.column_stack((labels[a-1][both],loc[0][both])),axis=0))
        labels[a:b]=loc
    parent=np.arange(next_id+1,dtype=np.int32)
    for j in joins: merge(parent,j)
    lookup=np.zeros_like(parent); count=0
    for a in range(0,shape[0],slab):count=assign_stable(labels[a:a+slab].reshape(-1),parent,lookup,count)
    types=np.zeros(count+1,np.uint8); occupied=lookup>0
    types[lookup[occupied]]=np.concatenate(type_parts)[occupied]
    return labels,types

def collect_edges(labels,types,slab):
    """Count three orientations of each unlike, shared-face, unordered node pair."""
    pieces=[]; N=len(types)
    for axis in range(3):
        codes=[]; counts=[]
        limit=labels.shape[0]-(axis==0)
        for start in range(0,limit,slab):
            end=min(start+slab,limit)
            a=[slice(start,end),slice(None),slice(None)]; b=a.copy()
            if axis==0: b[0]=slice(start+1,end+1)
            else: a[axis]=slice(None,-1);b[axis]=slice(1,None)
            x,y=labels[tuple(a)],labels[tuple(b)]
            good=(x!=y)&(x>0)&(y>0); x,y=x[good],y[good]
            key=np.minimum(x,y).astype(np.int64)*N+np.maximum(x,y)
            unique,n=np.unique(key,return_counts=True); codes.append(unique);counts.append(n)
        keys=np.concatenate(codes); n=np.concatenate(counts)
        ix=np.argsort(keys);keys=keys[ix];n=n[ix]
        begin=np.r_[0,np.flatnonzero(np.diff(keys))+1] if len(keys) else np.array([],int)
        pieces.append((keys[begin],np.add.reduceat(n,begin)))
    keys=np.unique(np.concatenate([p[0] for p in pieces])); faces=np.zeros((len(keys),3),np.int32)
    for axis,(k,n) in enumerate(pieces): faces[np.searchsorted(keys,k),axis]=n
    a,b=(keys//N).astype('i4'),(keys%N).astype('i4'); aa=types[a]<=2; bb=types[b]<=2
    return {key:(a[mask],b[mask],faces[mask]) for key,mask in {'flow':aa&bb,'exchange':aa^bb,'omitted_mm':~aa&~bb}.items()}

def components(types,edges,nvox):
    a=np.concatenate([edges[k][0] for k in ('flow','exchange')])-1
    b=np.concatenate([edges[k][1] for k in ('flow','exchange')])-1
    mat=sparse.csr_matrix((np.ones(len(a),np.uint8),(a,b)),shape=(len(types)-1,)*2)
    count,comp=sparse.csgraph.connected_components(mat,directed=False)
    n=np.bincount(comp,minlength=count)
    vox=np.bincount(comp,weights=nvox[1:],minlength=count)
    return comp, n, vox

# Replacement classifiers receive raw arrays plus explicit availability and the frozen configuration.
ENGINES['threshold']=classify
