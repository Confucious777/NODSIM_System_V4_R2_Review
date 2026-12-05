import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import numpy as np
from nodsim_solver import simulate, well_at
from nodsim_core.network import UNITS
from nodsim_examples.v20b.cases import standards
from nodsim_examples.v20b.validate import criteria


def network(pvs, edges=(), completions=(), media=None, depth=None):
    n = len(pvs)
    media = media or ['fracture'] * n
    depth = depth or [0.] * n
    wells = list(dict.fromkeys(row[0] for row in completions))
    parent = list(range(n))
    def root(i):
        while i != parent[i]:
            i = parent[i]
        return i
    for a,b,_,_ in edges:
        parent[root(b)] = root(a)
    return dict(schema_version='1.0', budget=n, units=UNITS, parameter_status='synthetic', coordinate_status='synthetic',
        nodes=[dict(id=i, xyz=[100.*i, 0., depth[i]], medium=media[i], pv=pv, pv_by_medium={media[i]:pv}) for i,pv in enumerate(pvs)],
        links=[dict(a=a,b=b,Tflow=t,Tex=x) for a,b,t,x in edges], wells=wells,
        completions=[dict(id=f'{w}:{i}', well=w,node=j,WI=wi,md_in=float(i),md_out=float(i+1)) for i,(w,j,wi) in enumerate(completions)],
        component_count=len({root(i) for i in range(n)}))


def schedule(end, **controls):
    return dict(end_day=end, events=[dict(day=0., wells=controls)])


def control(mode, target=0., **kw):
    return dict(mode=mode,target=target,**kw)


def water(p=20., **overrides):
    return dict(physics={'gravity':False,'disgas':False,'vapoil':False,'rock_cr':.01,
                         'p_ref':20.,'water_cr':0.,'water_B_ref':1.,'water_mu':1.,'swc':0.,'krw_end':1., **overrides},
                initial={'pressure':p,'sw':1.,'sg':0.})


class SolverContract(unittest.TestCase):
    def test_single_node_and_same_host_completion(self):
        m=network([100.], completions=[('W',0,1.),('W',0,3.)])
        r=simulate(m,water(),schedule(2.,W=control('inject_water_rate',.25)),{'dt':.5})
        self.assertEqual(r['status'],'success',r.get('reason'))
        np.testing.assert_allclose(r['pressure'][:,0],20+.25*r['day'],atol=1e-9)
        np.testing.assert_allclose(r['completion_rate'][1:,:,0],np.tile([.0625,.1875],(4,1)),atol=1e-9)
        self.assertAlmostEqual(well_at(r,'W',1.)['component_rate'][0],.25,places=9)
        self.assertLess(r['metrics']['max_component_balance'],1e-6)

    def test_double_node_pressure(self):
        m=network([100.,100.], [(0,1,1.,0.)],[('W',0,1.)])
        r=simulate(m,water([21.,19.]),schedule(1.,W=control('shut')),{'dt':.25})
        self.assertEqual(r['status'],'success',r.get('reason'))
        np.testing.assert_allclose(r['pressure'][:,0],20+(1.5)**(-np.arange(5)),atol=1e-9)
        np.testing.assert_allclose(r['pressure'][:,1],20-(1.5)**(-np.arange(5)),atol=1e-9)

    def test_failure_contract(self):
        r=simulate({},water(),{}, {})
        self.assertEqual(r['status'],'failed')
        self.assertTrue(r['reason'])

    def test_reference_cases(self):
        for name,(m,p,s,h) in standards().items():
            with self.subTest(case=name):
                result=simulate(m,p,s,{'dt':h})
                self.assertEqual(result['status'],'success',result.get('reason'))
                checks=criteria(name,result,m,s,h)
                self.assertTrue(all(checks.values()),checks)

    def test_restart_and_fingerprint(self):
        m,p,s,h=standards()['B08']
        with TemporaryDirectory() as temporary:
            path=Path(temporary)/'state.npz'
            settings={'dt':h}
            full=simulate(m,p,s,settings)
            first=simulate(m,p,s,settings|{'stop_day':2.,'checkpoint':path})
            resume=simulate(m,p,s,settings|{'restart':path})
            self.assertEqual(first['status'],'success')
            self.assertEqual(resume['status'],'success')
            for k in ('pressure','saturation','completion_rate'):
                np.testing.assert_array_equal(full[k][full['day']>2.],resume[k][1:])
            new=deepcopy(p)
            new['multipliers']={'PV':1.01}
            invalid=simulate(m,new,s,settings|{'restart':path})
            self.assertEqual(invalid['status'],'failed')
            self.assertIn('fingerprint',invalid['reason'])

    def test_restart_after_appending_a_new_schedule(self):
        model=network([100.],completions=[('I',0,1.)])
        params=water()
        original=schedule(2.,I=control('inject_water_bhp',22.))
        extended={'end_day':3.,'events':[original['events'][0],
                  {'day':2.,'wells':{'I':control('inject_water_bhp',21.)}}]}
        with TemporaryDirectory() as temporary:
            path=Path(temporary)/'state.npz'
            settings={'dt':.25}
            first=simulate(model,params,original,settings|{'checkpoint':path, 'checkpoint_final_only':True})
            self.assertEqual(first['status'],'success',first.get('reason'))
            resumed=simulate(model,params,extended,settings|{'restart':path})
            restored=simulate(model,params,extended,settings)
            self.assertEqual(resumed['status'],'success',resumed.get('reason'))
            for k in ('pressure','saturation','component_concentration','cumulative_net'):
                np.testing.assert_array_equal(restored[k][restored['day']>=2.],resumed[k])
            changed=deepcopy(extended)
            changed['events'][0]['wells']['I']['target']=22.1
            self.assertIn('fingerprint',simulate(model,params,changed,settings|{'restart':path})['reason'])

    def test_wi_transmissibility_and_pv_modifiers(self):
        m=network([100.,100.],[(0,1,1.,2.)],[('I',0,1.)])
        state=water([21.,19.])
        state['multipliers']={'PV':{'0':2.},'Tflow':{'0:1':3.},'Tex':.5,'WI':{'I:0':2.}}
        result=simulate(m,state,schedule(1.,I=control('inject_water_bhp',22.)),{'dt':.25})
        self.assertEqual(result['status'],'success',result.get('reason'))
        np.testing.assert_allclose(result['pv'][0],[202.,99.])
        self.assertAlmostEqual(result['edge_phase_rate'][0,0,0],8.,places=10)
        self.assertAlmostEqual(result['exchange_phase_rate'][0,0,0],2.,places=10)
        self.assertAlmostEqual(result['completion_rate'][0,0,0],2.,places=10)

    def test_phase_and_component_units(self):
        m=network([100.], completions=[('I',0,3.)])
        state=water(water_mu=2.,water_B_ref=1.2)
        r=simulate(m,state,schedule(1.,I=control('inject_water_bhp',22.)),{'dt':.25})
        self.assertEqual(r['status'],'success',r.get('reason'))
        self.assertAlmostEqual(r['completion_reservoir_rate'][0,0,0],3.)
        self.assertAlmostEqual(r['completion_rate'][0,0,0],2.5)

    def test_invalid_depth_is_rejected(self):
        m,p,s,h=standards()['B03']
        m['coordinate_status']='nominal_same_datum_unverified'
        self.assertIn('gravity requires',simulate(m,p,s,{'dt':h})['reason'])

    def test_custom_pvt_rejects_unsaturated_first_gas_row(self):
        m=network([100.],completions=[('W',0,1.)])
        state=water()
        state['physics']['pvt_tables']={
            'water':dict(reference_pressure_mpa=20.,formation_volume_factor=1.,compressibility_per_mpa=0.,viscosity_cp=1.),
            'oil':[dict(rs=0.,p_MPa=[20.,30.],B=[1.,1.],mu_cP=[2.,2.])],
            'gas':[dict(p_MPa=20.,rv=[0.,.01],B=[.1,.1],mu_cP=[.1,.1])],
            'densities':dict(rho_w_sc=1000.,rho_o_sc=800.,rho_g_sc=1.2)}
        s=schedule(1.,W=control('shut'))
        self.assertIn('PVTG first entry',simulate(m,state,s,{'dt':.25})['reason'])
        state['physics']['pvt_tables']['gas'][0]['rv']=[.01,0.]
        self.assertEqual(simulate(m,state,s,{'dt':.25})['status'],'success')

if __name__=='__main__':
    unittest.main()
