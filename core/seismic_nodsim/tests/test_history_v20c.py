import unittest
import numpy as np
from nodsim_history.esmda import step
from nodsim_history.observations import production_average, controlled


class HistoryTest(unittest.TestCase):
    def test_analysis_matches_observation_space(self):
        rng=np.random.default_rng(42)
        m=rng.normal(size=(8,5)); y=rng.normal(size=(8,12)); d=rng.normal(size=12)
        sigma=rng.uniform(.2,2.,12); noise=rng.normal(size=y.shape); alpha=4.
        yc=y-y.mean(0); mc=m-m.mean(0)
        c=yc.T@yc/7+alpha*np.diag(sigma**2)
        cross=mc.T@yc/7
        expected=m+(d+np.sqrt(alpha)*noise*sigma-y)@np.linalg.solve(c,cross.T)
        np.testing.assert_allclose(step(m,y,d,sigma,alpha,noise),expected,atol=2e-13)

    def test_average_uses_only_production_intervals(self):
        day=np.array([0.,.1,.5,1.]); flows=np.array([-99.,-2.,1.,-4.])
        self.assertAlmostEqual(production_average(day,flows,0.,1.),2.2)

    def test_controlled_data(self):
        self.assertTrue(controlled('oil_rate','produce_oil_rate'))
        self.assertTrue(controlled('bhp','produce_bhp'))
        self.assertFalse(controlled('bhp','produce_oil_rate'))
        self.assertTrue(controlled('gor','inject_water_rate'))

    def test_bad_inflation_rejected(self):
        from nodsim_history.esmda import inflation
        with self.assertRaises(ValueError):
            inflation([2.,2.,2.])
        np.testing.assert_array_equal(inflation([4.]*4),[4.]*4)

    def test_canonical_table_conversion_and_control_filter(self):
        from nodsim_examples.v20c.cases import fixture
        from nodsim_history.observations import prepare, schedule_for
        model,_,plan,*_=fixture('C01')
        base=dict(location='I',kind='bhp',unit='bar',value=206.,sigma=3.)
        rows=[base | {'day':6.}, base | {'day':6.25},base | {'day':2.25,'value':''},
              dict(location='P',kind='oil_rate',unit='stb/d',day=19.,start_day=17.,value=8.,sigma=1.)]
        active, audit=prepare(rows,model,plan,18.)
        self.assertEqual([x['status'] for x in audit],['used','controlled_or_shut','missing','crosses_split'])
        self.assertAlmostEqual(active[0]['value'],20.6)
        self.assertAlmostEqual(active[0]['sigma'],.3)
        self.assertEqual([e['day'] for e in schedule_for(plan,18.,[dict(day=3.25,start_day=3.)])['events']],[0.,3.,3.25,6.,12.])

    def test_ratios_response(self):
        from nodsim_history.observations import vector
        result=dict(day=np.array([0.,1.]),well_names=['W'],well_rate=np.array([[[0.,0.,0.]],[[-3.,-1.,-7.]]]))
        rows=[dict(day=1.,location='W',kind='water_cut'),dict(day=1.,location='W',kind='gor')]
        np.testing.assert_array_equal(vector(result,rows),[.75,7.])
        result['well_rate'][:]=0.
        with self.assertRaisesRegex(ValueError,'undefined'):
            vector(result,rows)

    def test_does_not_read_prediction_measurement(self):
        from nodsim_examples.v20c.cases import fixture
        from nodsim_history import history_match
        model,p,plan,groups,*_=fixture('C01')
        def forward(net, parameters, schedule, options, *, workers):
            self.assertEqual(schedule['end_day'],18.)
            return [dict(status='success',metrics=dict(max_component_balance=0.,max_saturation_closure=0.,final_day=18.),
                         day=np.array([0.,2.,18.]),well_names=net['wells'],
                         pressure=np.tile(x['multipliers']['PV']['0'],(3,4))) for x in parameters]
        history=dict(day=2.,kind='pressure',location='0',unit='MPa',value=1.2,sigma=.05)
        secret=dict(history,day=20.,value=object(),sigma=object())
        one=history_match(model,p,plan,[history,secret],groups,history_end=18.,members=8,forward_batch=forward)
        two=history_match(model,p,plan,[history],groups,history_end=18.,members=8,forward_batch=forward)
        self.assertEqual(one['status'],'success')
        np.testing.assert_array_equal(one['posterior'],two['posterior'])

    def test_failure_retry_keeps_index_and_records_reason(self):
        from nodsim_examples.v20c.cases import fixture
        from nodsim_history.ensemble import evaluate
        from nodsim_history.parameterization import Parameterization
        model,p,plan,groups,*_=fixture('C01')
        space=Parameterization(model,groups)
        called=[]
        def forward(net, parameters, schedule, options, *, workers):
            called.append(len(parameters))
            if len(called)==1:
                return [dict(status='failed',reason='forced test failure'),success]
            return [success]
        success=dict(status='success',metrics=dict(max_component_balance=0.,max_saturation_closure=0.,final_day=24.),
                     day=np.array([0.,2.,24.]),well_names=model['wells'],pressure=np.full((3,4),20.))
        response=evaluate(model,p,space,np.zeros((2,len(groups))),plan,[dict(day=2.,kind='pressure',location='0')],
                          {'dt':1.},1,forward)
        self.assertEqual(called,[2,1])
        self.assertFalse(response['failed'])
        self.assertEqual(response['attempts'][0]['reason'],'forced test failure')
        self.assertEqual(response['attempts'][-1]['member'],0)

    def test_posterior_network_and_multiplier_forward_match(self):
        from nodsim_examples.v20c.cases import fixture
        from nodsim_history.parameterization import Parameterization
        from nodsim_core.network import validate
        from nodsim_solver import simulate
        model,p,plan,groups,truth,*_=fixture('C01')
        space=Parameterization(model,groups)
        net=space.posterior_network(np.log(truth))
        validate(net)
        a=simulate(model,space.parameters(np.log(truth),p),plan,{'dt':.5})
        b=simulate(net,p,plan,{'dt':.5})
        self.assertEqual(a['status'],'success')
        self.assertEqual(b['status'],'success')
        np.testing.assert_array_equal(a['well_rate'],b['well_rate'])
