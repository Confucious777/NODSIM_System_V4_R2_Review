import unittest
from core.registry import REGISTRY


class SeismicNodsimRegistration(unittest.TestCase):
    def test_registered_fixed_cases(self):
        for name in ('load48', 'builder48', 'blackoil60', 'history96', 'predict96'):
            record = REGISTRY['seismic_nodsim.' + name].record()
            self.assertIn(record['availability'], ('runnable_verified', 'blocked_data'))
            self.assertFalse(record['field_solver_ready'])
            self.assertFalse(record['parameter_schema']['additionalProperties'])
            self.assertTrue(record['inputs'])
