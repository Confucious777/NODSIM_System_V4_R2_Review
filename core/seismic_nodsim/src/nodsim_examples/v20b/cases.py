"""Independent physical fixtures and frozen-network synthetic schedules."""
from pathlib import Path
from os import environ
import numpy as np
from nodsim_core.network import UNITS

ROOT=Path(environ.get("NODSIM_EXAMPLE_ROOT",Path.cwd())).resolve()
FROZEN=ROOT/'examples/yingmai/network/network.json'


def network(pvs, edges=(), completions=(), media=None, depth=None):
    n=len(pvs)
    media=media or ['fracture']*n
    depth=depth or [0.]*n
    wells=list(dict.fromkeys(row[0] for row in completions))
    parent=list(range(n))
    def root(i):
        while i!=parent[i]:
            i=parent[i]
        return i
    for a,b,_,_ in edges:
        parent[root(b)]=root(a)
    return dict(schema_version='1.0', budget=n, units=UNITS, parameter_status='synthetic', coordinate_status='synthetic',
        nodes=[dict(id=i,xyz=[100.*i,0.,depth[i]],medium=media[i],pv=pv,pv_by_medium={media[i]:pv}) for i,pv in enumerate(pvs)],
        links=[dict(a=a,b=b,Tflow=t,Tex=x) for a,b,t,x in edges],wells=wells,
        completions=[dict(id=f'{w}:{i}',well=w,node=j,WI=wi,md_in=float(i),md_out=float(i+1)) for i,(w,j,wi) in enumerate(completions)],
        component_count=len({root(i) for i in range(n)}))


def schedule(end, *events):
    return dict(end_day=end,events=[dict(day=day,wells=wells) for day,wells in events],provenance='synthetic')


def c(mode, target=0., **kw):
    return dict(mode=mode,target=target,**kw)


def params(p=20., sw=1., sg=0., full=False, **kw):
    return dict(physics={'gravity':False,'disgas':full,'vapoil':full,'rock_cr':.01,
                         'p_ref':20.,'water_cr':0.,'water_B_ref':1.,'water_mu':1.,'swc':0.,
                         'krw_end':1., **kw},
                initial={'pressure':p,'sw':sw,'sg':sg}, provenance='synthetic')


def standards():
    phase_change = params(sw=.2,full=True)
    phase_change['initial']['rs_fraction'] = .98
    return {
        'B01': (network([100.],completions=[('W',0,1.),('W',0,3.)]),params(),
                schedule(2.,(0.,{'W':c('inject_water_rate',.25)})),.5),
        'B02': (network([100.,100.],[(0,1,1.,0.)],[('W',0,1.)]),params([21.,19.]),
                schedule(2.,(0.,{'W':c('shut')})),.25),
        'B03': (network([100.]*3,[(0,1,2.,0.),(1,2,2.,0.)],[('I',0,2.),('P',2,2.)], depth=[0.,10.,20.]),
                params([21.5,20.5980665,19.696133],gravity=True), schedule(3.,(0.,{
                    'I':c('inject_water_bhp',22.5,reference_depth_m=0.),
                    'P':c('produce_bhp',18.696133,reference_depth_m=20.)})),.25),
        'B04': (network([50.]*3,[(0,1,6.,0.),(1,2,6.,0.)],[('I',0,8.),('P',2,8.)]),params(sw=.22),
                schedule(16.,(0.,{'I':c('inject_water_rate',2.,bhp_limit=30.),'P':c('produce_bhp',19.)})),.5),
        'B05': (network([40.]*3,[(0,1,6.,0.),(1,2,6.,0.)],[('I',0,8.),('P',2,8.)]),params(sw=.25,sg=.08),
                schedule(10.,(0.,{'I':c('inject_gas_rate',10.,bhp_limit=27.),'P':c('produce_bhp',19.)})),.5),
        'B06': (network([100.],completions=[('W',0,8.)]),phase_change,
                schedule(14.,(0.,{'W':c('inject_gas_rate',4.,bhp_limit=35.)}),
                         (5.,{'W':c('inject_water_rate',3.,bhp_limit=55.)})),.25),
        'B07': (network([75.,55.,25.],[(0,1,2.,0.),(1,2,0.,1.5)],[('W',1,5.)],['cavity','fracture','vug']),
                params(p=[20.,20.,20.4],sw=[.18,.25,.48],regions={'vug':{'rock_cr':.015,'pcow_mpa':.13,'nw':2.2}}),
                schedule(8.,(0.,{'W':c('inject_water_bhp',22.)}),(4.,{'W':c('produce_bhp',18.)})),.25),
        'B08': (network([30.,45.],[(0,1,1.5,0.)],[('W',0,2.),('W',0,1.),('W',1,2.)]),params(sw=.45,sg=.08,full=True),
                schedule(8.,(0.,{'W':c('produce_oil_rate',.25,bhp_limit=17.)}),
                         (2.,{'W':c('produce_oil_rate',500.,bhp_limit=18.)}),
                         (4.,{'W':c('shut')}),(6.,{'W':c('inject_water_rate',1.2,bhp_limit=27.)})),.25),
        'B09': (network([140.,30.,18.,20.],[(0,1,6.,0.),(1,2,0.,.9),(1,3,0.,.5)],
                       [('G',1,5.),('P',0,3.),('P',1,2.)],['cavity','fracture','vug','matrix']),
                params(sw=.3,sg=.025,full=True,regions={'cavity':{'rock_cr':.004},'matrix':{'pcow_mpa':.08}}),
                schedule(12.,(0.,{'G':c('inject_gas_rate',9.,bhp_limit=30.),'P':c('produce_bhp',19.)}),
                         (6.,{'G':c('inject_water_rate',2.,bhp_limit=30.),'P':c('produce_bhp',19.)})),.5),
    }


def frozen_case(net, mode):
    provenance='Frozen A-R1 seismic geometry and synthetic hydraulic priors, PVT, initial state and controls.'
    phases={'water':(1.,0.,False,12.),'oil_water':(.28,0.,False,20.),'black_oil':(.28,.025,True,60.)}
    sw,sg,full,end=phases[mode]
    par=params(sw=sw,sg=sg,full=full,water_cr=.0004,water_B_ref=1.02,water_mu=.53,swc=.12,
            krw_end=.75,rock_cr=.008,regions={'cavity':{'rock_cr':.004}, 'vug':{'rock_cr':.012,'nw':2.1}})
    par['provenance']=provenance
    # Groups follow original well list to keep synthetic controls deterministic.
    names=net['wells']
    sources={names[i] for i in (0,4,8,12)}
    second={names[i] for i in (2,6,9,13)}
    events=[]
    for i,day in enumerate([0.,end*.35,end*.65]):
        controls={}
        for name in names:
            if i==1 and name in {names[2],names[11]}:
                ctl=c('shut')
            elif name in (second if i==2 else sources):
                ctl=c('inject_gas_rate',8.,bhp_limit=25.) if full and i==1 else c('inject_water_rate',.8,bhp_limit=23.)
            else:
                ctl=c('produce_oil_rate',.12,bhp_limit=18.5) if i==2 and full else c('produce_bhp',19.1+.2*i)
            controls[name]=ctl
        events.append((day,controls))
    return par,schedule(end,*events)
