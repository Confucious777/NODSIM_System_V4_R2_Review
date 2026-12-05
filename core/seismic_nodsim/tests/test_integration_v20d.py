import unittest
from nodsim_integration.tables import make_schedule, observations

class IntegrationTest(unittest.TestCase):
    def test_calendar_alias_control_and_next_day_average(self):
        model={'wells':['W-A','W-D']}
        controls=[dict(date='2020-01-01',well=' W-A ',mode='produce_bhp',target=200,unit='bar'),
                  dict(date='2020-01-03',well='W-A',mode='inject_water_rate',target=12,unit='sm3/d')]
        plan=make_schedule(controls,model,'2020-01-01','2020-01-06')
        self.assertEqual(plan['events'][0]['wells']['W-A']['target'],20.)
        self.assertEqual(plan['events'][0]['wells']['W-D']['mode'],'shut')
        self.assertEqual(plan['events'][1]['day'],2.)
        rows=observations([dict(date='2020-01-02',interval_start='2020-01-01',well='W-A',oil=3,oil_sigma=.2,unit='sm3/d')], 'production',model,'2020-01-01')
        self.assertEqual(rows[0]['start_day'],0.)
        self.assertEqual(rows[0]['day'],1.)

    def test_injection_and_duplicate_role(self):
        from nodsim_integration.tables import injection_controls
        model={'wells':['W']}
        controls=injection_controls([dict(well='W',date='2020-01-01',status='OPEN',fluid='gas',rate=20,unit='sm3/d')])
        self.assertEqual(make_schedule(controls,model,'2020-01-01','2020-01-05')['events'][0]['wells']['W']['mode'],'inject_gas_rate')
        with self.assertRaisesRegex(ValueError,'duplicate'):
            make_schedule(controls+controls,model,'2020-01-01','2020-01-05')

    def test_nominal_multiplier_preserves_pv_ledger(self):
        from nodsim_integration.pipeline import materialize_multipliers
        from nodsim_examples.v20c.cases import fixture
        network,*_=fixture('C01')
        altered=materialize_multipliers(network,{'PV':{'0':1.2},'Tflow':.8,'Tex':.9,'WI':1.3})
        self.assertAlmostEqual(altered['nodes'][0]['pv'],network['nodes'][0]['pv']*1.2)
        self.assertEqual(altered['nodes'][0]['pv'],sum(altered['nodes'][0]['pv_by_medium'].values()))
        self.assertAlmostEqual(altered['completions'][0]['WI'],network['completions'][0]['WI']*1.3)

    def test_excel_template_can_be_read(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from openpyxl import load_workbook
        from nodsim_examples.v20d.templates import generate
        from nodsim_integration.tables import rows
        with TemporaryDirectory() as t:
            folder=Path(t); generate(folder)
            target=folder/'NODSIM_现场数据模板.xlsx'
            wb=load_workbook(target)
            wb['injection'].append(['2020-01-01','W','OPEN','water',20,'sm3/d',None,None]); wb.save(target); wb.close()
            self.assertEqual(rows({'path':target,'sheet':'injection'})[0]['well'],'W')

    def test_field_gate_rejects_provisional_sources(self):
        from nodsim_integration.pipeline import missing_field_evidence
        actual=missing_field_evidence({'field_evidence':{'PVT':{'status':'verified','source':'approved laboratory report'}}})
        self.assertIn('production',actual)
        self.assertNotIn('PVT',actual)
