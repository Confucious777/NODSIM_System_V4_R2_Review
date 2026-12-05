"""Predeclared synthetic cases for V2.0-C acceptance."""
from pathlib import Path
from os import environ
import numpy as np
from nodsim_core.network import load
from nodsim_examples.v20b.cases import network, params, c, schedule

ROOT=Path(environ.get("NODSIM_EXAMPLE_ROOT",Path.cwd())).resolve()
FROZEN=ROOT/'examples/yingmai/network/network.json'


def make_groups(model, key, *, by_well=True, local=False):
    groups=[]
    def add(kind,label,items,sd=.36):
        if items:
            groups.append(dict(name=label,kind=kind,ids=items,lower=.40,upper=2.5,log_std=sd))
    for medium,lab in [('cavity','C'),('fracture','F'),('vug','Mv'),('matrix','Mm')]:
        add('PV','PV_'+lab,[n['id'] for n in model['nodes'] if n['medium']==medium and (not local or n['id']<30)])
    if local:
        add('PV','PV_local',[n['id'] for n in model['nodes'] if n['id']>=30])
    for kind in ('Tflow','Tex'):
        edges=[e for e in model['links'] if e[kind]>0]
        if key=='C03' and kind=='Tflow':
            add(kind,'Tflow_west',[f"{e['a']}:{e['b']}" for e in edges if e['a'] in {0,1,2,3,6,9,10,11,12,13,14,16,19,21}])
            add(kind,'Tflow_east',[f"{e['a']}:{e['b']}" for e in edges if e['a'] not in {0,1,2,3,6,9,10,11,12,13,14,16,19,21}])
        else:
            add(kind,kind,[f"{e['a']}:{e['b']}" for e in edges])
    if by_well:
        for w in model['wells']:
            add('WI','WI_'+w,[x['id'] for x in model['completions'] if x['well']==w],.34)
    else:
        add('WI','WI_all',[x['id'] for x in model['completions']])
    return groups


def fixture(key):
    if key=='C01':
        net=network([72.,24.,18.,120.],[(0,1,4.,0.),(1,2,0.,1.4),(1,3,2.4,0.)],
                    [('I',0,4.),('P',3,4.)],['cavity','fracture','vug','cavity'])
        p=params(sw=[.32,.42,.52,.36],sg=0.,full=False, rock_cr=.018, water_cr=.0004)
        plan=schedule(24.,(0.,{'I':c('inject_water_rate',2.,bhp_limit=30.),'P':c('produce_bhp',18.5)}),
                      (6.,{'I':c('inject_water_bhp',22.),'P':c('produce_oil_rate',.45,bhp_limit=16.)}),
                      (12.,{'I':c('produce_bhp',17.5),'P':c('inject_water_rate',1.8,bhp_limit=28.)}),
                      (18.,{'I':c('inject_water_rate',3.,bhp_limit=31.),'P':c('produce_bhp',18.)}))
        groups=make_groups(net,key,by_well=False)
        truth=[1.53,.67,1.58,1.45,.65,1.38]
        return net,p,plan,groups,truth,18.,24,[0,1,2,3]
    if key=='C02':
        media=['cavity','fracture','fracture','cavity','fracture','cavity','fracture','cavity']+['vug','matrix']*3
        pv=[200.,40.,55.,150.,36.,100.,48.,130.,42.,68.,30.,39.,49.,65.]
        edges=[(i,i+1,3.8+(i%3),0.) for i in range(7)]+[(0,4,1.6,0.),(3,7,1.4,0.)]
        edges += [(i,j,0.,.75+.17*(j%3)) for i,j in [(1,8),(2,9),(3,10),(4,11),(5,12),(6,13)]]
        net=network(pv,edges,[('I-W',0,4.),('I-G',4,4.),('P-A',3,4.),('P-B',6,2.3),('P-B',7,3.6),('P-C',5,4.)],media)
        p=params(sw=[.27+.035*(i%4) for i in range(14)],sg=.035,full=True,rock_cr=.012,water_mu=.7,
                 water_cr=.0004,regions={'vug':{'rock_cr':.019,'pcow_mpa':.12},'matrix':{'pcow_mpa':.09}})
        groups=make_groups(net,key)
        truth=[1.48,.68,1.35,.76,1.5,.7,1.34,.73,1.4,.74,1.42]
        snapshots=[(0.,[('inject_water_rate',2.4),('inject_gas_rate',16.),('produce_bhp',18.5),('produce_bhp',18.9),('produce_oil_rate',.45)]),
                   (7.,[('inject_water_bhp',24.),('inject_water_rate',1.85),('produce_oil_rate',.56),('produce_bhp',18.),('produce_bhp',18.8)]),
                   (14.,[('produce_bhp',18.9),('inject_gas_rate',24.),('inject_water_rate',2.),('produce_bhp',18.1),('produce_bhp',18.5)]),
                   (21.,[('inject_gas_rate',18.),('produce_bhp',18.6),('produce_bhp',18.),('inject_water_bhp',23.),('produce_oil_rate',.52)]),
                   (25.,[('inject_water_rate',3.),('inject_gas_bhp',22.),('produce_bhp',19.),('produce_bhp',18.4),('produce_bhp',18.7)])]
        plan=schedule(29.,*((day,{w:c(k,target,**({'bhp_limit':19. if w=='P-C' else 17.} if k.startswith('produce') and k.endswith('_rate') else {'bhp_limit':29.} if k.startswith('inject') and k.endswith('_rate') else {})) for w,(k,target) in zip(net['wells'],entries)}) for day,entries in snapshots))
        return net,p,plan,groups,truth,21.,40,[1,5,8,11,12]
    net=load(FROZEN)
    groups=make_groups(net,key,local=True)
    truth=[1.45,.72,1.48,1.32,1.42,.75,.70]+[.68,1.36,.74,1.31,1.35,.77,1.38,.73,.75,1.43,1.47,.73,.71,1.31,.69,1.35]
    p=params(sw=[.31+.024*(i%5) for i in range(48)],sg=[.062+.004*(i%3) for i in range(48)],
             full=True,rock_cr=.008,water_cr=.0004,water_B_ref=1.02,water_mu=.53,swc=.12,krw_end=.75,
             regions={'cavity':{'rock_cr':.004},'vug':{'rock_cr':.012,'nw':2.1}})
    p['provenance']='synthetic fluid, initial state and hydraulic truth on frozen A-R1 seismic geometry'
    switches=[]
    for phase,day in enumerate([0.,6.,12.,17.,21.,25.]):
        controls={}
        for i,w in enumerate(net['wells']):
            WI=sum(perf['WI'] for perf in net['completions'] if perf['well']==w)
            group=(i+phase)%4
            if group==0:
                ctl=c('inject_water_rate',WI*1.25,bhp_limit=26.5)
            elif group==1 and phase%2:
                ctl=c('inject_gas_rate',WI*48.,bhp_limit=26.)
            elif group==1:
                ctl=c('produce_oil_rate',WI*.25,bhp_limit=17.4)
            elif group==2 and phase in (2,4):
                ctl=c('produce_bhp',18.5)
            elif group==3 and phase==3:
                ctl=c('shut')
            else:
                ctl=c('produce_bhp',18.1+.2*((i+phase)%3))
            controls[w]=ctl
        switches.append((day,controls))
    pressure=[0,5,6,7,9,13,17,29,30,31,34,37,44,47]
    return net,p,schedule(28.,*switches),groups,truth,21.,40,pressure


def observation_templates(net, plan, history_end, pressure_nodes):
    switches={float(e['day']) for e in plan['events']}
    dates=sorted(set(np.arange(1.,plan['end_day']+1.))|{d+.25 for d in switches if d>0.})
    for day in dates:
        for w in net['wells']:
            if day%1.:
                yield dict(day=float(day),location=w,kind='bhp',unit='MPa')
            else:
                start=max(float(day)-1.,max(s for s in switches if s<day))
                for kind in ('oil_rate','water_rate','gas_rate'):
                    yield dict(day=float(day),start_day=start,location=w,kind=kind,unit='sm3/d')
                yield dict(day=float(day),location=w,kind='bhp',unit='MPa')
        for i in pressure_nodes:
            yield dict(day=float(day),location=str(i),kind='pressure',unit='MPa')
