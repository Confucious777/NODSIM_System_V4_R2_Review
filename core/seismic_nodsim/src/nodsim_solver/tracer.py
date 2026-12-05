"""Conservative passive N2 marker carried by the free-gas phase."""
import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.linalg import spsolve
from .engine import Nonconvergence


def advance(engine,previous,props,flow,step,injection_fraction):
    n = len(previous)
    q = flow[1][:,2]   # free-gas surface flux, oriented a -> b
    up = np.where(q>=0.,engine.a,engine.b)
    down = np.where(q>=0.,engine.b,engine.a)
    q = abs(q)
    completion_gas = flow[5][:,2]
    inj = np.maximum(0.,completion_gas)*injection_fraction
    prod = np.maximum(0.,-completion_gas)
    source = np.bincount(engine.hosts,weights=inj,minlength=n)
    drain = np.bincount(engine.hosts,weights=prod,minlength=n)
    capacity = engine.volume(engine.x)*props[:,2]*props[:,8]
    diag = capacity+step*(np.bincount(up,weights=q,minlength=n)+drain)
    rhs = previous+step*source
    inactive = diag==0.
    if np.any(rhs[inactive]>1e-12):
        raise Nonconvergence('N2 has nonzero inventory in a vanished free-gas carrier')
    ids = np.arange(n)
    matrix = coo_matrix((np.r_[np.where(inactive,1.,diag),-step*q],
                        (np.r_[ids,down],np.r_[ids,up])),shape=(n,n)).tocsc()
    concentration = spsolve(matrix,rhs)
    if (not np.isfinite(concentration).all() or concentration.min() < -1e-11
            or concentration.max()>1.+1e-9):
        raise Nonconvergence('N2 fraction outside passive free-gas carrier capacity')
    return capacity*concentration,concentration,float(step*(source.sum()-drain@concentration))
