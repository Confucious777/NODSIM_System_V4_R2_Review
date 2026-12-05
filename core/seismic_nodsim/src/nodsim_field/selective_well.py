"""Conservative phase-selective well inflow for the optional Yingmai calibration case."""
import numpy as np
from numba import njit
from nodsim_solver.flux import fluxes,well
from nodsim_field.field_numerics import FieldEngine


@njit(cache=True)
def selected_flux(pr,a,b,t,z,offsets,hosts,wi,controls,gravity,water_factors):
    n=len(z)
    empty=np.empty(0,np.int64)
    residual,ephase,eres,ecomp,_,_,_,_,_,_=fluxes(pr,a,b,t,z,np.zeros(1,np.int64),empty,np.empty(0),
                                              np.empty(0),np.empty((0,5)),gravity)
    byperf=np.zeros((len(hosts),3)); phase_all=np.zeros_like(byperf); reservoir_all=np.zeros_like(byperf)
    bywell=np.zeros((len(controls),3)); bhp=np.zeros(len(controls)); code=np.zeros(len(controls),np.int64)
    for w in range(len(controls)):
        start,end=offsets[w],offsets[w+1]
        ids=hosts[start:end]
        if 0.<controls[w,0]<4. and water_factors[w]!=1.:
            # Use local rows because different wells can share a reservoir node.
            local=pr[ids].copy()
            local[:,3]*=water_factors[w]
            phase,reservoir,rates,bhp[w],code[w]=well(local,np.arange(len(ids)),wi[start:end],z[ids],controls[w],gravity)
        else:
            phase,reservoir,rates,bhp[w],code[w]=well(pr,ids,wi[start:end],z[ids],controls[w],gravity)
        byperf[start:end]=rates
        phase_all[start:end]=phase
        reservoir_all[start:end]=reservoir
        for i,j in enumerate(ids):
            residual[j]-=rates[i]
            bywell[w]+=rates[i]
    return residual,ephase,eres,ecomp,byperf,phase_all,reservoir_all,bywell,bhp,code


class SelectiveEngine(FieldEngine):
    def __init__(self,network,params,backend):
        super().__init__(network,params,backend)
        metadata=params['provenance']
        factors=metadata.get('production_water_factors',{}) if isinstance(metadata,dict) else {}
        if set(factors)-set(network['wells']):
            raise ValueError('unknown phase-selective well')
        self.water_factors=np.array([float(factors.get(w,1.)) for w in network['wells']])
        if not np.isfinite(self.water_factors).all() or np.any(self.water_factors<=0.):
            raise ValueError('phase-selective well factors must be finite and positive')

    def flux(self,pr,controls):
        return selected_flux(pr,self.a,self.b,self.t,self.z,self.offsets,self.hosts,self.wi,controls,
                             self.gravity,self.water_factors)
