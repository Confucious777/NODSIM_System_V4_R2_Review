"""Error metrics retaining physical and normalized units."""
import numpy as np


def scores(predicted,observed,sigma):
    error=np.asarray(predicted)-np.asarray(observed)
    normalized=error/np.asarray(sigma)
    return dict(rmse=float(np.sqrt(np.mean(error**2))),mae=float(np.mean(abs(error))),
                normalized_rmse=float(np.sqrt(np.mean(normalized**2))),
                normalized_mae=float(np.mean(abs(normalized))),mean_bias=float(error.mean()))


def normalized_ensemble(predicted,observed,sigma):
    normalized=(predicted-observed)/sigma
    return dict(mean_model_nrmse=float(np.sqrt(np.mean(normalized.mean(axis=0)**2))),
                member_mean_nrmse=float(np.mean(np.sqrt(np.mean(normalized**2,axis=1)))),
                member_median_nrmse=float(np.median(np.sqrt(np.mean(normalized**2,axis=1)))))


def per_series(rows,prior,posterior):
    keys=sorted({(r['period'],r['location'],r['kind']) for r in rows})
    result=[]
    for key in keys:
        mask=np.array([(r['period'],r['location'],r['kind'])==key for r in rows])
        obs=np.array([r['value'] for r,include in zip(rows,mask) if include]); sigma=np.array([r['sigma'] for r,include in zip(rows,mask) if include])
        for stage,values in [('prior',prior),('posterior',posterior)]:
            result.append(dict(zip(('period','location','kind'),key),stage=stage,count=len(obs),
                               **scores(values[mask],obs,sigma)))
    return result
