"""Rate targets, BHP limits and event-time stepping for the existing lumped black-oil core."""
from dataclasses import dataclass
import numpy as np
import pandas as pd
from scipy.optimize import brentq
from .physics import PhysicalNetwork
from .blackoil.core import RateControlResult,surface_component_rates_from_phase_rates


@dataclass(frozen=True)
class Control:
    name: str
    control: str
    target: float
    completions: tuple
    bhp_limit: float | None = None


class ScheduledNetwork(PhysicalNetwork):
    """One common BHP per well, positive injection/production magnitudes, no crossflow.

    Rate control limits are maximum BHP for injectors and minimum BHP for producers.
    Pressures are MPa at a common datum. Rates are surface volumes per day.
    """
    def apply_controls(self, controls):
        names=set();allowed={'shut','produce_bhp','produce_liquid_rate','inject_water_rate','inject_gas_rate','inject_water_bhp','inject_gas_bhp'}
        for w in controls:
            if w.name in names or w.control not in allowed or not np.isfinite(w.target) or w.target<0:
                raise ValueError(f'Invalid well or target: {w.name}')
            names.add(w.name)
            if w.control=='shut':continue
            if self.options.gravity:raise ValueError('This well module requires common-datum completion pressures')
            if not w.completions or len(set(c.node for c in w.completions))!=len(w.completions):
                raise ValueError('Each active well requires distinct validated reservoir completions')
            if any(not isinstance(c.node,(int,np.integer)) or not 0<=c.node<self.node_count or not np.isfinite(c.WI) or c.WI<=0 for c in w.completions):
                raise ValueError('Bad completion location or well index')
            if w.bhp_limit is not None and (not w.control.endswith('_rate') or not np.isfinite(w.bhp_limit) or w.bhp_limit<=0):
                raise ValueError('BHP limit requires a positive pressure and a rate control')
            if w.control.endswith('_bhp') and w.target<=0:raise ValueError('BHP must be positive')
        self.wells=tuple(controls)

    def _well_flows(self,flashes,kr):
        result=[]
        for w in self.wells:
            if w.control=='shut' or (w.control.endswith('_rate') and w.target==0):
                result.append((w,[],None,'shut',np.zeros((0,3)),np.zeros((0,3))))
                continue
            ids=np.array([c.node for c in w.completions],dtype='i4')
            wi=np.array([c.WI for c in w.completions]);p=np.array([flashes[i].pressure_mpa for i in ids]);prod=w.control.startswith('produce')
            unit_phase=np.zeros((len(ids),3));unit_sc=np.zeros_like(unit_phase)
            for k,(i,WI) in enumerate(zip(ids,wi)):
                flash=flashes[i]; viscosities=np.array([flash.pvt.muw,flash.pvt.muo,flash.pvt.mug])
                if prod:
                    unit_phase[k]=WI*kr[i]/viscosities
                    unit_sc[k]=surface_component_rates_from_phase_rates(*unit_phase[k],flash)
                else:
                    phase=0 if w.control.startswith('inject_water') else 2
                    unit_phase[k,phase]=WI/viscosities[phase]
                    unit_sc[k,phase]=unit_phase[k,phase]*flash.pvt.inverse_fvf[phase]
            # Surface production is controlled on water+oil (including vaporized oil where enabled).
            slopes=unit_sc[:,:2].sum(axis=1) if prod else unit_sc.sum(axis=1)
            drop=lambda bhp:np.maximum(p-bhp,0.) if prod else np.maximum(bhp-p,0.)
            bhp=w.target; mode='bhp'
            if w.control.endswith('_rate'):
                limit=w.bhp_limit
                # Nonnegative absolute producer BHP is a physical bound even for an unconstrained input.
                if prod and limit is None:limit=0.
                if limit is not None and slopes@drop(limit)<=w.target:
                    bhp=limit;mode='bhp_limit'
                else:
                    if not np.any(slopes>0):raise ValueError(f'Well {w.name} has zero mobility for the requested rate')
                    left,right=(limit,p.max()) if prod else (p.min(),limit if limit is not None else p.max()+w.target/slopes[slopes>0].min()+1)
                    bhp=brentq(lambda b:slopes@drop(b)-w.target,left,right,xtol=1e-12);mode='rate'
            delta=drop(bhp)[:,None]
            result.append((w,ids,float(bhp),mode,unit_phase*delta,unit_sc*delta))
        return result

    def _rate_control_sources_from_properties(self,fixed_source,group_matrix,group_rates,flashes,relative_permeability,peaceman_well_index_m3_cp_d_mpa=None):
        if np.any(group_rates) or peaceman_well_index_m3_cp_d_mpa is not None:raise ValueError('Use well-level controls only')
        source=fixed_source.copy();qprod=np.zeros_like(source);sprod=np.zeros_like(source);inj=np.full(self.node_count,np.nan);prd=inj.copy()
        for w,ids,bhp,mode,phase,sc in self._well_flows(flashes,relative_permeability):
            if mode=='shut':continue
            if w.control.startswith('produce'):
                source[ids]-=sc;qprod[ids]+=phase;sprod[ids]+=sc;prd[ids]=bhp
            else:source[ids]+=sc;inj[ids]=bhp
        return RateControlResult(source,qprod,sprod,prd,inj)


def run_schedule(model,events,end,dt):
    """Events contain the complete set of active wells in half-open time intervals."""
    starts=np.asarray([t for t,_ in events],float)
    if len(starts)==0 or starts[0]!=0 or np.any(~np.isfinite(starts)) or np.any(np.diff(starts)<=0) or not np.isfinite(dt) or dt<=0 or not np.isfinite(end) or end<=starts[-1]:
        raise ValueError('Invalid event times or simulation interval')
    for _,controls in events:model.apply_controls(controls)
    rows=[]
    def advance(start,stop):
        state=model.state.copy(); history_size=len(model.history)
        try:
            diag=model.step(stop-start,np.zeros((model.node_count,3)))
            flashes=model.flash_all(); controls=model._well_flows(flashes,model.relative_permeabilities(flashes))
            check=np.zeros((model.node_count,3));items=[]
            for well,ids,bhp,mode,phase,sc in controls:
                sign=-1 if well.control.startswith('produce') else 1
                if len(ids):check[ids]+=sign*sc
                total=sc.sum(axis=0);items.append(dict(start_day=start,end_day=stop,well=well.name,requested_mode=well.control,active_mode=mode,requested_target=well.target,bhp_limit_mpa=well.bhp_limit,bhp_mpa=bhp,water_sc_m3d=total[0],oil_sc_m3d=total[1],gas_sc_m3d=total[2],completed_nodes=','.join(map(str,ids)),max_component_balance=max(diag.component_balance_relative_error.values())))
            np.testing.assert_allclose(check,diag.surface_component_source_rates_m3d,rtol=1e-9,atol=1e-11)
            return items
        except RuntimeError:
            model.state=state;del model.history[history_size:]
            if stop-start<dt/32:raise
            try:
                mid=(start+stop)/2
                return advance(start,mid)+advance(mid,stop)
            except BaseException:
                model.state=state;del model.history[history_size:];raise
    for n,(start,controls) in enumerate(events):
        model.apply_controls(controls);finish=float(starts[n+1] if n+1<len(events) else end);t=float(start)
        while t<finish-1e-12:
            next_t=min(finish,t+dt);rows.extend(advance(t,next_t));t=next_t
    return pd.DataFrame(rows)
