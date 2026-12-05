"""Bounded Gaussian process optimization, with solver evaluations for every trial."""

import numpy as np
from scipy.linalg import cho_factor, cho_solve
from scipy.special import ndtr
from scipy.spatial.distance import cdist as distance
from scipy.stats import qmc


def expected_improvement(x, y, candidates, best):
    n = len(x)
    center = y.mean()
    scale = max(float(y.std()), 1e-8)
    value = (y-center)/scale

    def kernel(a,b):
        return np.exp(-.5 * (distance(a,b)/.32)**2)

    factor = cho_factor(kernel(x,x) + np.eye(n)*1e-6)
    cross = kernel(x,candidates)
    mean = cross.T @ cho_solve(factor,value)
    sigma = np.sqrt(np.maximum(1e-12, 1. - np.sum(cross*cho_solve(factor,cross),axis=0)))
    gain = mean - (best-center)/scale - .01
    ratio=gain/sigma
    return gain*ndtr(ratio) + sigma*np.exp(-.5*ratio**2)/np.sqrt(2*np.pi)


def optimize(bounds, evaluations, evaluate, seed=41):
    bounds = np.asarray(bounds,float)
    if bounds.ndim!=2 or bounds.shape[1]!=2 or not 1<=len(bounds)<=3 or np.any(bounds[:,0]>=bounds[:,1]):
        raise ValueError('Provide one to three nonempty variable bounds')
    if not 4<=evaluations<=32 or not np.isfinite(bounds).all():
        raise ValueError('The evaluation budget must be 4–32')
    sequences = qmc.LatinHypercube(len(bounds),seed=seed)
    trial_x, results = [], []
    for i in range(evaluations):
        pool = sequences.random(384)
        observed=np.asarray(trial_x)
        method='initial_sample'
        if i==0:
            x=np.full(len(bounds),.5)
        elif i < min(evaluations, max(3,len(bounds)+1)):
            x=pool[np.argmax(distance(pool,observed).min(axis=1))]
        else:
            feasible=np.array([r['feasible'] for r in results],bool)
            if np.count_nonzero(feasible)>=2:
                quality=np.array([r['objective'] for r in results],float)[feasible]
                x=pool[np.argmax(expected_improvement(observed[feasible],quality,pool,max(quality)))]
                method='gaussian_process_expected_improvement'
            else:
                x=pool[np.argmax(distance(pool,observed).min(axis=1))]
                method='feasibility_search'
        choice=(bounds[:,0]+x*(bounds[:,1]-bounds[:,0])).tolist()
        outcome=evaluate(choice)
        if not np.isfinite(outcome['objective']):
            raise ValueError('Objective value must be finite')
        trial_x.append(x)
        results.append({**outcome,'variables':choice,'search':method})
    feasible=[(i,r['objective']) for i,r in enumerate(results) if r['feasible']]
    return results, max(feasible,key=lambda item:item[1])[0] if feasible else None
