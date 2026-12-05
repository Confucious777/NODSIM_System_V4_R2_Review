"""Backward Euler integration of pressure and conserved black-oil components."""
import math
import numpy as np
from .backends import LinearBackend

from .constitutive import DEFAULT, compile_region, initial_point, point, region_points
from .flux import MODES, fluxes


class Nonconvergence(RuntimeError):
    pass


def scaled(rows, key, spec, *, allow_zero=False, id_key='id'):
    ids = [str(row[id_key]) for row in rows]
    if isinstance(spec, dict):
        spec = {str(k):v for k,v in spec.items()}
        if set(spec) - set(ids):
            raise ValueError(f'unknown {key} multiplier id {sorted(set(spec)-set(ids))}')
        factors = np.array([spec.get(i,1.) for i in ids],float)
    elif np.ndim(spec) == 0:
        factors = np.full(len(rows),float(spec))
        if not len(rows) and (not math.isfinite(float(spec)) or float(spec)<0):
            raise ValueError(f'invalid {key} multiplier')
    else:
        factors = np.asarray(spec,float)
    if (factors.shape != (len(rows),) or not np.isfinite(factors).all() or
            np.any(factors < 0 if allow_zero else factors <= 0)):
        raise ValueError(f'invalid {key} multiplier')
    return np.array([row[key.lower() if key == 'PV' else key] for row in rows])*factors


class Engine:
    def __init__(self, network, parameters, backend):
        self.network = network
        self.backend = backend
        self.linear = LinearBackend(backend)
        if set(parameters)-{'physics','initial','multipliers','provenance'}:
            raise ValueError('unknown parameters field')
        fluid = parameters['physics']
        extra = {'gravity','disgas','vapoil','regions','pvt_tables','depth_m','depth_status', 'relperm_tables', 'node_relperm_regions'}
        if set(fluid)-set(DEFAULT)-extra:
            raise ValueError('unknown physics field')
        if not all(type(fluid.get(k)) is bool for k in ('gravity','disgas','vapoil')):
            raise ValueError('explicit boolean gravity, disgas and vapoil are required')
        self.flags = (fluid['disgas'],fluid['vapoil'])
        self.gravity = fluid['gravity']
        self.pref = float(fluid.get('p_ref',DEFAULT['p_ref']))
        if not np.isfinite(self.pref) or self.pref <= 0:
            raise ValueError('invalid PV reference pressure')
        nodes, links = network['nodes'], network['links']
        n = len(nodes)
        xyz = np.asarray([node['xyz'] for node in nodes])
        if self.gravity:
            if 'depth_m' in fluid:
                if fluid.get('depth_status') not in ('synthetic','metres_positive_down_verified'):
                    raise ValueError('depth override requires explicit depth_status')
            elif network['coordinate_status'] not in ('synthetic','metres_positive_down_verified'):
                raise ValueError('gravity requires verified or explicitly synthetic downward depths')
        self.z = np.asarray(fluid.get('depth_m',xyz[:,2]),float) if self.gravity else np.zeros(n)
        if self.z.shape != (n,) or not np.isfinite(self.z).all():
            raise ValueError('invalid node depth')
        multipliers = parameters.get('multipliers',{})
        if set(multipliers)-{'PV','Tflow','Tex','WI'}:
            raise ValueError('unknown network multiplier')
        self.pv = scaled(nodes,'PV',multipliers.get('PV',1.))
        self.a = np.array([e['a'] for e in links],dtype=np.int64)
        self.b = np.array([e['b'] for e in links],dtype=np.int64)
        edges = [dict(e,id=f'{e["a"]}:{e["b"]}') for e in links]
        self.tflow = scaled(edges,'Tflow',multipliers.get('Tflow',1.),allow_zero=True)
        self.tex = scaled(edges,'Tex',multipliers.get('Tex',1.),allow_zero=True)
        self.t = self.tflow+self.tex
        self.perfs = [c for w in network['wells'] for c in network['completions'] if c['well']==w]
        permutation = [next(i for i,c in enumerate(network['completions']) if c['id']==p['id']) for p in self.perfs]
        self.wi = scaled(network['completions'],'WI',multipliers.get('WI',1.))[permutation]
        if any(not np.isfinite(a).all() for a in (self.pv,self.t,self.wi)):
            raise ValueError('scaled network parameter overflow')
        self.hosts = np.array([c['node'] for c in self.perfs],dtype=np.int64)
        self.completion_depth = self.z[self.hosts].copy()
        for i,c in enumerate(self.perfs):
            if not self.gravity or 'depth_m' in fluid:
                continue
            if 'xyz_in' in c and 'xyz_out' in c:
                self.completion_depth[i] = .5*(c['xyz_in'][2]+c['xyz_out'][2])
        if not np.isfinite(self.completion_depth).all():
            raise ValueError('invalid completion depth')
        self.offsets = np.r_[0,np.cumsum([sum(c['well']==w for c in self.perfs) for w in network['wells']])]
        self.rock = np.empty(n)
        self.node_law = [None]*n
        self.regions = []
        zones = fluid.get('regions',{})
        media = {'cavity','fracture','vug','matrix'}
        if set(zones)-media:
            raise ValueError('unknown medium property region')
        tables = fluid.get('relperm_tables', {})
        node_regions = fluid.get('node_relperm_regions', ['']*n)
        if (len(node_regions) != n or not isinstance(tables, dict)
                or (tables and not set(node_regions) <= tables.keys())
                or (not tables and any(node_regions))):
            raise ValueError('invalid node saturation function regions')
        groups = [(node['medium'], region) for node, region in zip(nodes, node_regions)]
        for medium, region in sorted(set(groups)):
            override = zones.get(medium,{})
            if set(override)-set(DEFAULT)-{'pvt_tables'} or 'p_ref' in override:
                raise ValueError('unknown region parameter or different PV reference pressure')
            config = {**DEFAULT, **fluid, **override}
            if tables:
                config['relperm_table'] = tables[region]
            law,pvt = compile_region(config)
            ids = np.array([i for i, group in enumerate(groups) if group == (medium, region)],np.int64)
            self.regions.append((ids,law,pvt))
            self.rock[ids] = law[0]
            for i in ids:
                self.node_law[i] = law,pvt
        initial = parameters['initial']
        if set(initial)-{'pressure','sw','sg','rs_fraction'}:
            raise ValueError('unknown initial-state field')
        cols = np.broadcast_arrays(*(np.broadcast_to(initial.get(k,1.),(n,)) for k in ('pressure','sw','sg','rs_fraction')))
        if not {'pressure','sw','sg'} <= initial.keys():
            raise ValueError('initial pressure, sw and sg are required')
        p,sw,sg,rsf = [np.asarray(c,float) for c in cols]
        if (not np.isfinite(cols).all() or np.any(p<=0) or np.any(sw<0) or np.any(sg<0)
                or np.any(sw+sg>1) or np.any((rsf<0)|(rsf>1))):
            raise ValueError('inadmissible initial pressure, saturations or Rs fraction')
        self.x = np.array([initial_point(p[i],sw[i],sg[i],rsf[i],self.flags,self.node_law[i][1]) for i in range(n)])

    def controls(self,event):
        controls = event['wells']
        names = self.network['wells']
        if set(controls) != set(names):
            raise ValueError('every event must explicitly control every network well')
        rows = []
        for i,w in enumerate(names):
            c = controls[w]
            if set(c)-{'mode','target','bhp_limit','reference_depth_m'} or c.get('mode') not in MODES:
                raise ValueError(f'invalid control field or mode at {w}')
            kind,is_rate = MODES[c['mode']]
            if kind and 'target' not in c:
                raise ValueError(f'target required at {w}')
            target = float(c.get('target',0.))
            limit = float(c.get('bhp_limit',1. if kind<4 else 65.))
            datum = float(c.get('reference_depth_m',self.completion_depth[self.offsets[i]:self.offsets[i+1]].mean()))
            if not np.isfinite([target,limit,datum]).all() or target<0 or limit<=0 or (kind and not is_rate and target<=0):
                raise ValueError(f'invalid target, limit or depth at {w}')
            rows.append([kind,is_rate,target,limit,datum])
        return np.array(rows,float)

    def volume(self,x):
        return self.pv*(1.+self.rock*(x[:,0]-self.pref))

    def stock(self,x):
        return self.volume(x)[:,None]*x[:,1:]

    def props(self,x):
        pr = np.empty((len(x),23))
        for ids,law,pvt in self.regions:
            pr[ids] = region_points(x,ids,self.flags,law,pvt)
        return pr

    def flux(self,pr,controls):
        return fluxes(pr,self.a,self.b,self.t,self.z,self.offsets,self.hosts,self.wi,
                      self.z[self.hosts],controls,self.gravity)

    def admissible(self,x):
        return (np.isfinite(x).all() and np.all(x[:,0]>0.) and np.all(x[:,1:]>=0.)
                and np.all(self.volume(x)>0.))

    def residual(self,x,pr,old,h,ctl):
        flow = self.flux(pr,ctl)
        return np.column_stack((self.stock(x)-old+h*flow[0],pr[:,:3].sum(1)-1.)),flow

    def jacobian(self,x,pr,old,h,ctl,r,scale):
        y = x.copy()
        pp = pr.copy()
        size = x.size
        matrix = np.empty((size,size))
        for i,(law,pvt) in enumerate(self.node_law):
            for j in range(4):
                delta = 2e-7*max(.1,abs(x[i,j]))
                y[i,j] += delta
                pp[i] = point(y[i],self.flags,law,pvt)
                yy,_ = self.residual(y,pp,old,h,ctl)
                matrix[:,4*i+j] = ((yy-r)/scale).ravel()/delta
                y[i,j] = x[i,j]
            pp[i] = pr[i]
        return matrix

    def step(self,h,ctl,options,iteration_log):
        x = self.x.copy()
        old = self.stock(x)
        scale = np.column_stack((np.maximum(old, .05*self.pv[:,None]),np.ones(len(x))))
        tol = options['tol']
        for k in range(options['max_newton']+1):
            pr = self.props(x)
            r,flow = self.residual(x,pr,old,h,ctl)
            norm = np.max(np.abs(r/scale))
            record = [k,float(norm),0]
            iteration_log.append(record)
            if np.isfinite(norm) and norm <= tol:
                self.x = x
                return k,pr,flow,norm
            if k == options['max_newton'] or not np.isfinite(norm):
                break
            matrix = self.jacobian(x,pr,old,h,ctl,r,scale)
            rhs = -(r/scale).ravel()
            try:
                delta = self.linear.solve(matrix,rhs).reshape(x.shape)
            except (np.linalg.LinAlgError,ValueError,RuntimeError) as error:
                raise Nonconvergence(f'linear solve: {error}') from error
            # Roundoff in an inactive component's update is not a physical increment.
            inactive = (x[:,1:]==0.) & (delta[:,1:]<0.) & (delta[:,1:]>-2e-14)
            delta[:,1:][inactive] = 0.
            for ls in range(22):
                record[2] = ls
                candidate = x + (0.5**ls)*delta
                if self.admissible(candidate):
                    trial,_ = self.residual(candidate,self.props(candidate),old,h,ctl)
                    if np.max(np.abs(trial/scale)) < norm:
                        x = candidate
                        break
            else:
                break
        raise Nonconvergence(f'Newton residual={norm:.6g}, dt={h:g}')
