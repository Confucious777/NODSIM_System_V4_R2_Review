"""Conservative connection and individual completion fluxes."""
import numpy as np
from numba import njit

# Schedule modes. 0 shuts the whole well. 1/2/3 are phase oil/gas/liquid
# production controls, and 4/5 inject pure water/gas.
MODES = {'shut':(0,False), 'produce_bhp':(3,False), 'produce_oil_rate':(1,True),
         'produce_gas_rate':(2,True), 'produce_liquid_rate':(3,True),
         'inject_water_bhp':(4,False), 'inject_water_rate':(4,True),
         'inject_gas_bhp':(5,False), 'inject_gas_rate':(5,True)}
GRAVITY = 9.80665e-6


@njit(cache=True)
def magnitude(bhp, head, slope, direction):
    rate = 0.
    for i in range(len(head)):
        for k in range(3):
            rate += slope[i,k] * max(0., direction*(bhp-head[i,k]))
    return rate


@njit(cache=True)
def well(props, nodes, wi, depths, control, gravity):
    kind, is_rate, target, limit, datum = control
    phase = np.zeros((len(nodes), 3))
    reservoir = np.zeros_like(phase)
    component = np.zeros_like(phase)
    if kind == 0:
        return phase, reservoir, component, props[nodes,17].mean(), 0
    head = np.zeros_like(phase)
    coefficients = np.zeros_like(phase)
    weighting = np.zeros_like(phase)
    direction = -1. if kind < 4 else 1.
    for i, node in enumerate(nodes):
        dz = (depths[i]-datum)*GRAVITY if gravity else 0.
        pr = props[node]
        if kind < 4:
            for k in range(3):
                head[i,k] = pr[16+k] - dz*pr[9+k]
                coefficients[i,k] = wi[i]*pr[3+k]*pr[6+k]
            if kind == 1:
                weighting[i,1], weighting[i,2] = 1.,pr[13]
            elif kind == 2:
                weighting[i,1], weighting[i,2] = pr[12],1.
            else:
                weighting[i,0], weighting[i,1], weighting[i,2] = 1.,1.,pr[13]
        else:
            k, gas = (0,0) if kind == 4 else (2,1)
            head[i,:] = pr[16+k] - dz*pr[19+gas]
            coefficients[i,k] = wi[i]*pr[14+gas]
            weighting[i,k] = 1.
    bhp, mode = target, 1
    if is_rate:
        slope = coefficients*weighting
        if target == 0.:
            return phase, reservoir, component, head.min() if kind < 4 else head.max(), 4
        if magnitude(limit, head, slope, direction) <= target:
            bhp, mode = limit, 3
        else:
            mode = 2
            low, high = (limit, head.max()) if kind < 4 else (head.min(), limit)
            for _ in range(52):
                mid = .5*(low+high)
                if direction*(magnitude(mid, head, slope, direction)-target) > 0.:
                    high = mid
                else:
                    low = mid
            bhp = .5*(low+high)
    for i, node in enumerate(nodes):
        pr = props[node]
        for k in range(3):
            phase[i,k] = direction*coefficients[i,k]*max(0., direction*(bhp-head[i,k]))
            inv_b = pr[6+k]
            if kind == 4 and k == 0:
                inv_b = pr[21]
            if kind == 5 and k == 2:
                inv_b = pr[22]
            reservoir[i,k] = phase[i,k]/inv_b
        component[i] = phase[i]
        if kind < 4:
            component[i,1] += pr[13]*phase[i,2]
            component[i,2] += pr[12]*phase[i,1]
    return phase, reservoir, component, bhp, mode


@njit(cache=True)
def fluxes(pr, a, b, t, z, offsets, hosts, wi, completion_depth, controls, gravity):
    n = len(pr)
    result = np.zeros((n, 3))
    ephase = np.zeros((len(a), 3))
    eres = np.zeros_like(ephase)
    ecomp = np.zeros_like(ephase)
    for e in range(len(a)):
        i,j = a[e],b[e]
        for k in range(3):
            dp = pr[i,16+k]-pr[j,16+k] - .5*(pr[i,9+k]+pr[j,9+k])*GRAVITY*(z[i]-z[j])
            up = i if dp >= 0. else j
            eres[e,k] = t[e]*pr[up,3+k]*dp
            q = eres[e,k]*pr[up,6+k]
            ephase[e,k] = q
            ecomp[e,k] += q
            if k == 1:
                ecomp[e,2] += q*pr[up,12]
            elif k == 2:
                ecomp[e,1] += q*pr[up,13]
        result[i] += ecomp[e]
        result[j] -= ecomp[e]
    byperf = np.zeros((len(hosts),3))
    completion_phase = np.zeros_like(byperf)
    completion_reservoir = np.zeros_like(byperf)
    bywell = np.zeros((len(controls),3))
    bhp = np.zeros(len(controls))
    mode = np.zeros(len(controls),dtype=np.int64)
    for w in range(len(controls)):
        start,end = offsets[w],offsets[w+1]
        ids = hosts[start:end]
        phase, reservoir, rates, bhp[w], mode[w] = well(
            pr, ids, wi[start:end], completion_depth[start:end], controls[w], gravity)
        for j, i in enumerate(ids):
            result[i] -= rates[j]
            bywell[w] += rates[j]
        byperf[start:end] = rates
        completion_phase[start:end] = phase
        completion_reservoir[start:end] = reservoir
    return (result, ephase, eres, ecomp, byperf, completion_phase,
            completion_reservoir, bywell, bhp, mode)
