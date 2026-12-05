"""Ensemble intervals and diagnostics for predictive uncertainty."""
import numpy as np


def bands(values):
    if np.ndim(values)!=2 or not np.isfinite(values).all():
        raise ValueError('predictive bands require the full successful ensemble')
    q=np.quantile(values,[.05,.5,.95],axis=0)
    return {'p05':q[0],'p50':q[1],'p95':q[2],'mean':np.mean(values,axis=0)}


def coverage(values,reference):
    q=bands(values)
    observed=np.asarray(reference,float)
    return ((observed>=q['p05'])&(observed<=q['p95'])).mean().item()
