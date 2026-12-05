"""Prior-ensemble standardized regression and parameter correlations."""
import numpy as np


def summarize(log_members,responses,sigma):
    x=np.asarray(log_members,float)
    scale=x.std(axis=0,ddof=1)
    z=np.divide(x-x.mean(0),scale,out=np.zeros_like(x),where=scale>0.)
    y=(responses-responses.mean(0))/sigma
    coeff,_,rank,_=np.linalg.lstsq(z,y,rcond=1e-8)
    rms=np.sqrt(np.mean(coeff**2,axis=1))
    singular=np.linalg.svd(coeff,compute_uv=False)
    return dict(rms=rms,coefficients=coeff,regressor_rank=int(rank),singular_values=singular)


def correlation(m):
    x=m-m.mean(0)
    denom=np.linalg.norm(x,axis=0)
    norm=np.divide(x,denom,out=np.zeros_like(x),where=denom>0.)
    return norm.T@norm
