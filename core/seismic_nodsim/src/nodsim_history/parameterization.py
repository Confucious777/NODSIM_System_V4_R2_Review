"""Disjoint grouped log multipliers for the frozen network protocol."""
from copy import deepcopy
import numpy as np


class Parameterization:
    def __init__(self, network, groups):
        self.network = network
        self.groups = deepcopy(groups)
        self.owners = {key:{} for key in ('PV','Tflow','Tex','WI')}
        allowed = {'PV':{str(n['id']) for n in network['nodes']},
                   'WI':{c['id'] for c in network['completions']}}
        for k in ('Tflow','Tex'):
            allowed[k] = {f"{v['a']}:{v['b']}" for v in network['links'] if v[k]>0.}
        names=set()
        for i,g in enumerate(self.groups):
            key=g['kind']; name=g['name']; ids=[str(x) for x in g['ids']]
            lo,hi,sd=g['lower'],g['upper'],g['log_std']
            if key not in allowed or not ids or not name or name in names or len(ids)!=len(set(ids)):
                raise ValueError('invalid parameter group')
            if set(ids)-allowed[key] or set(ids)&self.owners[key].keys():
                raise ValueError(f'unknown or multiply assigned {key} ids in {name}')
            if not np.isfinite([lo,hi,sd]).all() or not (0.<lo<1.<hi and sd>0.):
                raise ValueError(f'invalid prior bounds for {name}')
            for id_ in ids:
                self.owners[key][id_]=i
            names.add(name)
        if not names:
            raise ValueError('no active parameter groups')
        self.names = [g['name'] for g in groups]
        self.bounds = np.log(np.array([[g['lower'],g['upper']] for g in groups],float)).T
        self.log_std = np.array([g['log_std'] for g in groups],float)

    def draw(self, size, rng):
        if type(size) is not int or size < 3:
            raise ValueError('ensemble size must be an integer >=3')
        values=rng.normal(size=(size,len(self.names)))*self.log_std
        invalid=(values<self.bounds[0])|(values>self.bounds[1])
        while invalid.any():
            values[invalid]=(rng.normal(size=values.shape)*self.log_std)[invalid]
            invalid=(values<self.bounds[0])|(values>self.bounds[1])
        return values

    def parameters(self, log_m, base):
        value=np.asarray(log_m,float)
        if (value.shape!=(len(self.names),) or not np.isfinite(value).all()
                or np.any(value<self.bounds[0]-1e-14) or np.any(value>self.bounds[1]+1e-14)):
            raise ValueError('invalid log parameter vector')
        base=deepcopy(base)
        if base.get('multipliers'):
            raise ValueError('apply baseline multipliers to the reference network before fitting')
        physical=np.exp(value)
        base['multipliers']={k:{i:float(physical[j]) for i,j in owners.items()}
                             for k,owners in self.owners.items() if owners}
        return base

    def posterior_network(self, log_m):
        factors=self.parameters(log_m,{})['multipliers']
        network=deepcopy(self.network)
        network['parameter_status']='posterior_calibrated_with_named_observations'
        network['history_parameter_provenance']='See paired parameter and observation case files.'
        for node in network['nodes']:
            factor=factors.get('PV',{}).get(str(node['id']),1.)
            node['pv']*=factor
            node['pv_by_medium']={k:v*factor for k,v in node['pv_by_medium'].items()}
        for e in network['links']:
            for kind in ('Tflow','Tex'):
                e[kind] *= factors.get(kind,{}).get(f"{e['a']}:{e['b']}",1.)
        for completion in network['completions']:
            completion['WI'] *= factors.get('WI',{}).get(completion['id'],1.)
        return network
