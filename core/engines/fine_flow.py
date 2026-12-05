"""Finite-volume index experiments on actual seismic geometry with prescribed dimensionless coefficients."""
from dataclasses import dataclass
import numpy as np
from scipy.sparse import coo_matrix, diags
from scipy.sparse.linalg import cg
from scipy.sparse.csgraph import connected_components


@dataclass
class Grid:
    src: np.ndarray
    dst: np.ndarray
    unit_g: np.ndarray
    capacity: np.ndarray
    inlet: np.ndarray
    outlet: np.ndarray


def make_grid(src,dst,g,volume,left,right):
    n=len(volume)
    lap=coo_matrix((np.r_[g,g,-g,-g],(np.r_[src,dst,src,dst],np.r_[src,dst,dst,src])),shape=(n,n)).tocsr()
    return Grid(src,dst,g,volume,left,right),lap


def ports(ids,centers,axis,half_distance):
    n=len(centers); values=[]
    for side in [0,-1]:
        plane=np.take(ids,side,axis=axis).ravel();row=plane[plane>=0]
        wall=-.5 if side==0 else ids.shape[axis]-.5
        half=np.maximum(.5,abs(centers[row,axis]-wall)) if half_distance else np.full(len(row),.5)
        values.append(np.bincount(row,weights=1/half,minlength=n))
    return values


def fine_grid(labels,types,axis,exchange):
    mask=labels>0;ids=np.full(mask.shape,-1,'i4');ids[mask]=np.arange(mask.sum(),dtype='i4')
    owners=labels[mask]-1;coords=np.column_stack(np.where(mask)); starts=[];ends=[];conduct=[]
    for ax in range(3):
        sa=[slice(None)]*3;sb=sa.copy();sa[ax]=slice(None,-1);sb[ax]=slice(1,None)
        u,v=ids[tuple(sa)],ids[tuple(sb)]; valid=(u>=0)&(v>=0)
        u=u[valid];v=v[valid];n1,n2=owners[u],owners[v]
        mm=(types[n1]>=3)&(types[n2]>=3)&(n1!=n2)
        u=u[~mm];v=v[~mm]; n1=owners[u];n2=owners[v]
        g=np.where((types[n1]>=3)^(types[n2]>=3),exchange,1.)
        starts.append(u);ends.append(v);conduct.append(g)
    left,right=ports(ids,coords,axis,True)
    return make_grid(np.concatenate(starts),np.concatenate(ends),np.concatenate(conduct),np.ones(len(owners)),left,right),owners


def solve(grid,matrix,mode='steady',times=(1.,4.,16.,64.,256.,1024.)):
    inlet,outlet=grid.inlet,grid.outlet
    # Components that touch one wall have a unique steady constant solution. Components
    # without any boundary keep the initial state, and require no gauge or artificial source.
    cc,component=connected_components(matrix,directed=False)
    has_in=np.bincount(component,weights=inlet,minlength=cc)>0
    has_out=np.bincount(component,weights=outlet,minlength=cc)>0
    active=(has_in[component]&has_out[component]) if mode=='steady' else has_in[component]
    p=np.zeros(len(component));idx=np.flatnonzero(active)
    if mode=='steady':p[has_in[component]&~has_out[component]]=1.
    sub=matrix[idx,:][:,idx]+diags((inlet+outlet)[idx]);rows=[];states=[];previous_time=0.
    for t in ((0.,) if mode=='steady' else times):
        dt=t-previous_time;previous_time=t;previous=p.copy()
        storage=np.zeros(len(idx)) if mode=='steady' else grid.capacity[idx]/dt
        if len(idx):
            system=sub+diags(storage);rhs=inlet[idx]+storage*previous[idx]
            # Scaling rtol against the load guards insulated small components from a singular solve.
            sol,reason=cg(system,rhs,x0=previous[idx],M=diags(1/system.diagonal()),rtol=2e-11,atol=1e-13,maxiter=18000)
            if reason:raise ArithmeticError(f'CG convergence flag {reason}')
            p[idx]=sol
        residual=matrix@p + (inlet+outlet)*p-inlet
        if mode!='steady':residual+=grid.capacity*(p-previous)/dt
        qi=float(inlet@(1-p));qo=float(outlet@p);acc=0. if mode=='steady' else float(grid.capacity@(p-previous)/dt)
        assert np.min(p)>=-2e-7 and np.max(p)<=1+2e-7
        assert np.max(abs(residual),initial=0.)<2e-6 and abs(qi-qo-acc)<3e-6*max(1.,abs(qi),abs(qo))
        rows.append(dict(mode=mode,time_star=t,q_in_star=qi,q_out_star=qo,storage_rate_star=acc,max_cell_residual=float(abs(residual).max(initial=0)),balance_abs=abs(qi-qo-acc),spanning_components=int((has_in&has_out).sum()),inlet_faces_weight=float(inlet.sum()),outlet_faces_weight=float(outlet.sum())))
        states.append(p.copy())
    return rows,states
