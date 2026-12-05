"""Conservative adapter to the local NODSIM fully implicit W/O/G core."""
from dataclasses import dataclass
import numpy as np
from scipy.optimize import brentq
from .blackoil.core import BlackOilNode, BlackOilOptions, GeneralizedBlackOilNetwork, RateControlResult, surface_component_rates_from_phase_rates
from .blackoil.pvt import BlackOilPVT, GasBranch, GasPVT, OilBranch, OilPVT, WaterPVT
from .blackoil.relperm import ThreePhaseRelPerm



def si_to_nodsim(conductance_m3):
    return conductance_m3 * 1e3 * 86400 * 1e6

@dataclass(frozen=True)
class DarcyLink:
    i:int
    j:int
    name:str
    conductance:float
    kind:str
    pore_volume_m3:float=0.
    phase_conductance_multipliers:tuple=(1.,1.,1.)

@dataclass(frozen=True)
class Completion:
    node:int
    WI:float  # m3 cP / day / MPa

@dataclass(frozen=True)
class Well:
    name:str
    control:str   # inject_water_rate, inject_gas_rate, inject_water_bhp, inject_gas_bhp, produce_bhp, shut
    target:float
    completions:tuple


def load_real_gate(config):
    required=('crs','vertical_domain','depth_datum','independent_matrix_mask','real_well_trajectory','pv_rm3','T_m3','WI','PVT','relperm','initial_state','dynamic_observations','boundary_conditions')
    missing=[key for key in required if config.get(key) is None]
    if config.get('status')!='physical_ready' or missing:
        raise ValueError('Field simulation blocked. Unconfirmed inputs: '+', '.join(missing))


class PhysicalNetwork(GeneralizedBlackOilNetwork):
    def __init__(self,nodes,links,pvt,relperm,options,wells=()):
        self.wells=tuple(wells)
        if self.wells and options.gravity:
            raise ValueError('This completion coupling requires a common pressure datum with gravity off')
        super().__init__(nodes,links,pvt,relperm,options)
        seen=set()
        for link in self.connections:
            pair=tuple(sorted((link.i,link.j))); type_a=self.nodes[link.i].name[0];type_b=self.nodes[link.j].name[0]
            expected='exchange' if (type_a=='M')^(type_b=='M') else 'flow' if type_a!='M' and type_b!='M' else None
            if link.i==link.j or link.kind!=expected or pair in seen or link.pore_volume_m3!=0 or not np.isfinite(link.conductance) or link.conductance<=0:
                raise ValueError('Invalid or overlapping reservoir interface')
            seen.add(pair)
        if any(n.name[0] not in 'CFM' or n.pore_volume_m3 is None for n in self.nodes):raise ValueError('C/F/M nodes must have independently assigned positive storage')
        for w in self.wells:
            if w.control not in ('inject_water_rate','inject_gas_rate','inject_water_bhp','inject_gas_bhp','produce_bhp','shut') or not np.isfinite(w.target) or w.target<0:
                raise ValueError('Invalid well control')
            if len({c.node for c in w.completions})!=len(w.completions):raise ValueError('Aggregate same-well/node intervals before solving')
            if w.control!='shut' and (not w.completions or any(not 0<=c.node<self.node_count or not np.isfinite(c.WI) or c.WI<=0 for c in w.completions)):
                raise ValueError('Open wells require validated completion indices')

    def _jacobian_sparsity(self):
        jac=super()._jacobian_sparsity().tolil()
        for well in self.wells:
            if well.control.endswith('_rate'):
                # Eliminated common BHP couples every perforation in the rate well.
                for a in well.completions:
                    for b in well.completions:jac[4*a.node:4*a.node+4,4*b.node:4*b.node+4]=1
        return jac.tocsr()

    def _rate_control_sources_from_properties(self,fixed_source,group_matrix,group_rates,flashes,relative_permeability,peaceman_well_index_m3_cp_d_mpa=None):
        if np.any(group_rates) or peaceman_well_index_m3_cp_d_mpa is not None:raise ValueError('Use distinct completion controls')
        source=fixed_source.copy(); produced=np.zeros_like(source); phase_production=np.zeros_like(source)
        inj_bhp=np.full(self.node_count,np.nan); prod_bhp=np.full(self.node_count,np.nan)
        for w in self.wells:
            if w.control=='shut':continue
            nodes=[c.node for c in w.completions]; pressure=np.array([flashes[i].pressure_mpa for i in nodes]);wi=np.array([c.WI for c in w.completions]);
            if w.control=='produce_bhp':
                for node,index in zip(nodes,wi):
                    fl=flashes[node]; q=relative_permeability[node]/np.array([fl.pvt.muw,fl.pvt.muo,fl.pvt.mug])*index*max(0.,fl.pressure_mpa-w.target)
                    qsc=surface_component_rates_from_phase_rates(*q,fl)
                    source[node]-=qsc; produced[node]+=qsc; phase_production[node]+=q;prod_bhp[node]=w.target
                continue
            channel=0 if w.control.startswith('inject_water') else 2
            coeff=np.array([flashes[i].pvt.inverse_fvf[channel]/(flashes[i].pvt.muw if channel==0 else flashes[i].pvt.mug) for i in nodes])*wi
            bhp=w.target
            if w.control.endswith('_rate'):
                def residual(p):return np.dot(coeff,np.maximum(p-pressure,0))-w.target
                bhp=brentq(residual,float(pressure.min()),float(pressure.max()+w.target/coeff.min()+1),xtol=1e-12)
            src=coeff*np.maximum(bhp-pressure,0)
            source[nodes,channel]+=src;inj_bhp[nodes]=bhp
        return RateControlResult(source,phase_production,produced,prod_bhp,inj_bhp)


def constant_test_pvt():
    return BlackOilPVT(water=WaterPVT(20.,1.,1e-4,.5), oil=OilPVT([
        OilBranch(0.,np.array([5.,50.]),np.array([1.1,1.1]),np.array([1.,1.])),
        OilBranch(100.,np.array([20.,50.]),np.array([1.25,1.25]),np.array([.8,.8]))]),
        gas=GasPVT([GasBranch(p,np.array([0.]),np.array([b]),np.array([.025])) for p,b in [(5.,.02),(20.,.01),(50.,.004)]]),rho_o_sc=800.,rho_w_sc=1000.,rho_g_sc=1.)


def synthetic(t_scale=1.):
    # Synthetic arrangement only. The fourth C object has storage and an unopened completion.
    nodes=[BlackOilNode(k,2000.,pv) for k,pv in zip(('C1','F1','M1','C2'),(1000.,1250.,900.,250.))]
    links=[DarcyLink(0,1,'C1__F1',22.*t_scale,'flow'),DarcyLink(1,2,'F1__M1',8.,'exchange')]
    wells=[Well('W1','inject_water_rate',2.,(Completion(0,3.),Completion(1,2.))),Well('W2','produce_bhp',19.85,(Completion(1,3.),)),Well('W3','shut',0.,(Completion(3,3.),))]
    p=PhysicalNetwork(nodes,links,constant_test_pvt(),ThreePhaseRelPerm(swc=.2,sorw=.2,sorg=.15,sgc=0.),BlackOilOptions(disgas=True,vapoil=False,gravity=False,reference_pressure_mpa=20.,rock_compressibility_per_mpa=5e-4,nonlinear_tolerance=1e-10),wells)
    p.initialize(np.array([20.,20.,20.,20.]),sw=np.array([.35,.27,.25,.25]),sg=np.array([.09,.07,.07,.05]))
    return p


def run_steps(model,count,step):
    output=[];time=0.
    def step_with_retry(dt,depth=0):
        prior=model.state.copy()
        try:return [(dt,model.step(dt,np.zeros((model.node_count,3))))]
        except RuntimeError:
            model.state=prior
            if depth>=5:raise
            try:
                return step_with_retry(dt/2,depth+1)+step_with_retry(dt/2,depth+1)
            except RuntimeError:
                model.state=prior
                raise
    for _ in range(count):
        accepted=step_with_retry(step)
        time+=step; _,d=accepted[-1]
        closure=max(abs(sum(f.saturations)-1) for f in model.flash_all())
        output.append(dict(time_days=time,max_component_relative_error=max(max(x.component_balance_relative_error.values()) for _,x in accepted), component_relative_error=d.component_balance_relative_error,max_saturation_closure=closure,accepted_substeps=len(accepted), injected_water_m3d=float(np.sum((d.surface_component_source_rates_m3d+d.producer_component_rates_surface_m3d)[:,0])),produced_water_m3d=float(d.producer_component_rates_surface_m3d[:,0].sum()),produced_oil_m3d=float(d.producer_component_rates_surface_m3d[:,1].sum()),produced_gas_sm3d=float(d.producer_component_rates_surface_m3d[:,2].sum()),pressures_mpa=model.state.pressure_mpa.tolist(),saturations=[f.saturations.tolist() for f in model.flash_all()]))
    return output
