"""Implicit local interior elimination on a voxel network partitioned into NODSIM controls.

The Schur operator is numerical, not a set of new reservoir links. All reported fluxes
are recovered on original positive-direction cell faces and counted on original contacts.
"""
import numpy as np
from scipy.sparse import diags
from scipy.sparse.csgraph import connected_components
from scipy.sparse.linalg import cg, splu, LinearOperator

CACHE_TIMES=(1.,4.,16.,64.,256.,1024.)


def eliminate(system,rhs,previous,trace):
    n=len(rhs);out=np.empty(n)
    t=np.flatnonzero(trace); i=np.flatnonzero(~trace)
    if n==0:return out,0
    if not len(t):raise ValueError('An unknown-pressure driven subdomain needs an interface')
    tt=system[t,:][:,t].tocsr(); loads=rhs[t].copy()
    if len(i):
        it=system[i,:][:,t].tocsr();ti=it.T.tocsr();factor=splu(system[i,:][:,i].tocsc())
        loads-=ti @ factor.solve(rhs[i]);op=LinearOperator((len(t),len(t)),lambda x:tt@x-ti@factor.solve(it@x),dtype='f8')
    else:op=tt
    count=0
    def tick(_x):
        nonlocal count
        count+=1
    out[t],flag=cg(op,loads,x0=previous[t],atol=2e-13,rtol=1e-11,M=diags(1/tt.diagonal()),callback=tick,maxiter=18000)
    if flag:raise ArithmeticError(f'Schur CG failed: {flag}')
    if len(i):out[i]=factor.solve(rhs[i]-it@out[t]);
    return out,count


def trace_solve(grid,matrix,owners,edges,mode,times=CACHE_TIMES):
    _,comp=connected_components(matrix,directed=False)
    in_touch=np.bincount(comp,weights=grid.inlet)>0; out_touch=np.bincount(comp,weights=grid.outlet)>0
    active=in_touch[comp] & (out_touch[comp] if mode=='steady' else True)
    ids=np.flatnonzero(active); p=np.zeros(len(active));
    if mode=='steady':p[in_touch[comp]&~out_touch[comp]]=1.
    u,v=grid.src,grid.dst;cross=owners[u]!=owners[v]
    trace=(grid.inlet+grid.outlet)>0;trace[u[cross]]=True;trace[v[cross]]=True
    sub=matrix[ids,:][:,ids]+diags((grid.inlet+grid.outlet)[ids]);n=owners.max()+1
    ca,cb=edges[:,:2].T-1;codes=ca.astype('i8')*n+cb;order=np.argsort(codes)
    a,b=owners[u[cross]],owners[v[cross]];codes_v=np.minimum(a,b).astype('i8')*n+np.maximum(a,b); ix=order[np.searchsorted(codes[order],codes_v)]
    assert np.array_equal(codes[ix],codes_v)
    sign=np.where(a<b,1.,-1.); rows=[];states=[];packed=[];prev_t=0.
    capacity=np.bincount(owners,weights=grid.capacity,minlength=n)
    for tstar in ((0.,) if mode=='steady' else times):
        previous=p.copy();dt=tstar-prev_t;prev_t=tstar
        storage=np.zeros(len(ids)) if mode=='steady' else grid.capacity[ids]/dt
        if len(ids):
            system=sub+diags(storage);rhs=grid.inlet[ids]+storage*p[ids]
            p[ids],nit=eliminate(system,rhs,previous[ids],trace[ids])
        else:nit=0
        fin=grid.inlet*(1-p);fout=grid.outlet*p
        acc=np.zeros_like(p) if mode=='steady' else grid.capacity*(p-previous)/dt
        flux=np.bincount(ix,weights=grid.unit_g[cross]*(p[u[cross]]-p[v[cross]])*sign,minlength=len(edges))
        div=np.bincount(ca,weights=flux,minlength=n)-np.bincount(cb,weights=flux,minlength=n)
        nres=np.bincount(owners,weights=acc-fin+fout,minlength=n)+div
        voxel_residual=matrix@p+acc-fin+fout
        assert np.max(abs(voxel_residual),initial=0)<2e-6 and np.max(abs(nres),initial=0)<2e-6
        assert np.all((p>=-2e-7)&(p<=1+2e-7))
        rows.append(dict(mode=mode,time_star=tstar,n_active=len(ids),n_interface=int(trace[ids].sum()),internal_eliminated=int((~trace[ids]).sum()),iterations=nit,q_in_star=fin.sum(),q_out_star=fout.sum(),storage_rate_star=acc.sum(),max_voxel_residual=np.max(abs(voxel_residual),initial=0),max_node_residual=np.max(abs(nres),initial=0),balance_abs=abs(fin.sum()-fout.sum()-acc.sum())))
        states.append(p.copy());packed.append((np.bincount(owners,weights=p*grid.capacity,minlength=n)/capacity,flux))
    return rows,states,packed
