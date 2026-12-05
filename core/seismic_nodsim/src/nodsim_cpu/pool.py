"""Persistent CPU workers for the NODSIM History forward_batch interface."""
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from os import getpid
from time import sleep
from threadpoolctl import threadpool_info,threadpool_limits

from nodsim_solver import simulate
from nodsim_solver.simulation import contents

_guard=None


def _limit():
    global _guard
    _guard=threadpool_limits(limits=1,user_api='blas')


def _worker(item):
    model,params,schedule,options=item
    answer=simulate(model,params,schedule,options)
    answer['cpu_worker_pid']=getpid()
    return answer


def _prime(item):
    result=_worker(item)
    if result['status']!='success':
        raise RuntimeError(f"warm-up failed: {result.get('reason')}")
    sleep(.08)
    threads=[int(x['num_threads']) for x in threadpool_info() if x['user_api']=='blas']
    if not threads or max(threads)!=1:
        raise RuntimeError(f'unexpected BLAS settings {threads}')
    return result['cpu_worker_pid'],threads


class PersistentForwardPool:
    """Keep Windows spawn workers across calls to History's forward_batch."""
    def __init__(self,workers):
        if type(workers) is not int or workers<1:
            raise ValueError('workers must be a positive integer')
        self.workers=workers
        self._pool=None
        self._closed=False

    def __enter__(self):
        if self._closed or self._pool is not None:
            raise RuntimeError('pool is already open or closed')
        self._pool=ProcessPoolExecutor(max_workers=self.workers,initializer=_limit,mp_context=get_context('spawn'))
        return self

    def __exit__(self,*exc):
        if self._pool is not None:
            self._pool.shutdown(wait=True,cancel_futures=True)
            self._pool=None
        self._closed=True

    def prewarm(self,model,params,schedule,options):
        if self._pool is None:
            raise RuntimeError('use the pool as a context manager')
        ready={}
        item=(model,params,schedule,options)
        for _ in range(18):
            for pid,threads in self._pool.map(_prime,[item]*self.workers,chunksize=1):
                ready[pid]=threads
            if len(ready)==self.workers:
                return ready
        raise RuntimeError(f'warm-up reached {len(ready)} of {self.workers} workers')

    def __call__(self,model,parameter_ensemble,schedule,options=None,*,workers=None):
        if self._pool is None:
            raise RuntimeError('use the pool as a context manager')
        if workers is not None and workers!=self.workers:
            raise ValueError('History and pool worker counts must match')
        opts=contents(options) or {}
        if any(opts.get(k) is not None for k in ('checkpoint','restart')):
            raise ValueError('batch members require independent checkpoint files')
        items=((model,p,schedule,opts) for p in parameter_ensemble)
        return list(self._pool.map(_worker,items,chunksize=1))
