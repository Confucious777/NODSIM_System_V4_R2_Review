"""Conservative time-varying effective producer inflow for all-history matching."""
from copy import deepcopy
import numpy as np
from numba import njit

from nodsim_field.selective_well import SelectiveEngine
from nodsim_solver.flux import fluxes,well
from nodsim_solver import simulation


@njit(cache=True)
def flux_with_profiles(pr,a,b,t,z,offsets,hosts,wi,controls,gravity):
    empty=np.empty(0,np.int64)
    balance,ephase,eres,ecomp,_,_,_,_,_,_=fluxes(pr,a,b,t,z,np.zeros(1,np.int64),empty,np.empty(0),
                                              np.empty(0),np.empty((0,5)),gravity)
    byperf=np.zeros((len(hosts),3))
    phase_all=np.zeros_like(byperf)
    reservoir_all=np.zeros_like(byperf)
    bywell=np.zeros((len(controls),3))
    bhp=np.zeros(len(controls))
    mode=np.zeros(len(controls),np.int64)
    for w in range(len(controls)):
        start,end=offsets[w],offsets[w+1]
        ids=hosts[start:end]
        control=controls[w,:5]
        if 0.<control[0]<4.:
            local=pr[ids].copy()
            local[:,3]*=controls[w,5]
            completion_wi=wi[start:end]*controls[w,6]
            phase,reservoir,rates,bhp[w],mode[w]=well(local,np.arange(len(ids)),completion_wi,z[ids],control,gravity)
        else:
            phase,reservoir,rates,bhp[w],mode[w]=well(pr,ids,wi[start:end],z[ids],control,gravity)
        byperf[start:end]=rates
        phase_all[start:end]=phase
        reservoir_all[start:end]=reservoir
        for i,j in enumerate(ids):
            balance[j]-=rates[i]
            bywell[w]+=rates[i]
    return balance,ephase,eres,ecomp,byperf,phase_all,reservoir_all,bywell,bhp,mode


class ProfileEngine(SelectiveEngine):
    def __init__(self,network,params,backend):
        super().__init__(network,params,backend)
        metadata=params['provenance']
        profile=metadata['production_profiles']
        event_days=np.asarray(metadata['event_days'],float)
        self.profile_by_event=np.ones((len(event_days),len(network['wells']),2))
        self.profile_by_event[:,:,0]=self.water_factors
        for i,name in enumerate(network['wells']):
            if name not in profile:
                continue
            item=profile[name]
            days=np.asarray(item['days'],float)
            if len(days)<1 or np.any(np.diff(days)<=0.):
                raise ValueError(f'invalid effective coefficient dates: {name}')
            for k,field in enumerate(('water','wi')):
                v=np.asarray(item[field],float)
                if v.shape!=days.shape or not np.isfinite(v).all() or np.any(v<=0.):
                    raise ValueError(f'invalid {field} effective coefficients: {name}')
                self.profile_by_event[:,i,k]*=np.exp(np.interp(event_days,days,np.log(v)))
        self.event_index=0

    def controls(self,event):
        standard=super().controls(event)
        factors=self.profile_by_event[self.event_index]
        self.event_index+=1
        return np.column_stack((standard,factors))

    def flux(self,pr,controls):
        return flux_with_profiles(pr,self.a,self.b,self.t,self.z,self.offsets,self.hosts,self.wi,controls,self.gravity)


def simulate_profiles(network,params,schedule,options,**settings):
    params=deepcopy(params)
    params['provenance']['event_days']=[e['day'] for e in schedule['events']]
    before=simulation.Engine
    simulation.Engine=ProfileEngine
    try:
        return simulation.simulate(network,params,schedule,options,**settings)
    finally:
        simulation.Engine=before
