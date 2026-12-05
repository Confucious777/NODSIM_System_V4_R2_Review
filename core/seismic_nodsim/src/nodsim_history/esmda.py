"""Stochastic ES-MDA with diagonal observation covariance and ensemble-space Cholesky."""
import numpy as np
from scipy.linalg import cho_factor, cho_solve


def inflation(values):
    alpha = np.asarray(values, dtype=float)
    if (alpha.ndim != 1 or not alpha.size or not np.isfinite(alpha).all()
            or np.any(alpha <= 0.) or not np.isclose(np.sum(1./alpha), 1., atol=1e-12,rtol=0.)):
        raise ValueError('ES-MDA requires positive inflation factors with sum(1/alpha)=1')
    return alpha


def step(parameters, estimated, observed, sigma, alpha, noise):
    m,y,d,s,e = (np.asarray(x,float) for x in (parameters,estimated,observed,sigma,noise))
    if (m.ndim!=2 or len(m)<2 or y.ndim!=2 or len(y)!=len(m) or d.shape!=(y.shape[1],)
            or not len(d) or s.shape!=d.shape or e.shape!=y.shape
            or not all(np.isfinite(v).all() for v in (m,y,d,s,e)) or np.any(s<=0)
            or not np.isfinite(alpha) or alpha<=0):
        raise ValueError('invalid ensemble, response, observations or error scale')
    root = np.sqrt(len(m)-1)
    x = (m-m.mean(0))/root
    z = ((y-y.mean(0))/s)/root
    innovations = (d-y)/s + np.sqrt(alpha)*e
    system = z@z.T + alpha*np.eye(len(m))
    solution = cho_solve(cho_factor(system,check_finite=False), z@innovations.T,check_finite=False)
    return m + solution.T@x


def fit(forward, ensemble, observations, sigma, bounds, *, alphas, seed):
    """Compatibility entry point for the original single-forward callback."""
    m = np.asarray(ensemble,float).copy()
    lo,hi = np.asarray(bounds,float).T
    if m.ndim!=2 or m.shape[1]!=len(lo) or np.any(lo>=hi) or np.any((m<lo)|(m>hi)):
        raise ValueError('invalid parameter ensemble or bounds')
    rng=np.random.default_rng(seed)
    for alpha in inflation(alphas):
        response=np.stack([forward(x) for x in m])
        m=np.clip(step(m,response,observations,sigma,alpha,rng.normal(size=response.shape)),lo,hi)
    return m
