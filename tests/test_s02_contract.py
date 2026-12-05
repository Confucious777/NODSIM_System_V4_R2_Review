import unittest
from core.registry import REGISTRY


class ScientificIntegrationContract(unittest.TestCase):
    def test_published_posterior_has_separate_engine(self):
        engine = REGISTRY['seismic_nodsim.posterior96']
        self.assertEqual(engine.kind, 'synthetic')
        self.assertIn('solver_axes', engine.outputs)
        self.assertIn('solver_network', engine.outputs)
        self.assertNotEqual(engine.sample, 'predict96')
