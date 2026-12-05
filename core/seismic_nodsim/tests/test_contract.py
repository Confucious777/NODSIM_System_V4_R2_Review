import copy
import unittest
from nodsim_core.network import validate


def example():
    return dict(schema_version='1.0', budget=100,
                units=dict(xyz='m', PV='m3', Tflow='m3/(day*MPa)', Tex='m3/(day*MPa)', WI='m3/(day*MPa)'),
                parameter_status='synthetic', coordinate_status='synthetic',
                nodes=[dict(id=0, xyz=[0,0,0], medium='fracture', pv_by_medium={'fracture':2},pv=2),
                       dict(id=1, xyz=[1,0,0], medium='vug', pv_by_medium={'vug':1},pv=1)],
                links=[dict(a=0,b=1,Tflow=1,Tex=2)], wells=['A'],
                completions=[dict(id='A:1',well='A',node=0,md_in=8,md_out=10,WI=1)],
                component_count=1)


class ContractTest(unittest.TestCase):
    def test_validate_and_reject_double_count(self):
        data=example(); self.assertEqual(validate(data)['nodes'],2)
        invalid=copy.deepcopy(data); invalid['nodes'][0]['pv']=3
        with self.assertRaises(ValueError): validate(invalid)

    def test_links_wells_and_budget(self):
        for change in (lambda x:x['links'].append(x['links'][0]),
                       lambda x:x['completions'][0].update(node=-1),
                       lambda x:x.update(budget=1)):
            data=example(); change(data)
            with self.assertRaises(ValueError): validate(data)
