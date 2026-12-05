from unittest import TestCase
from unittest.mock import patch

from core.registry import ASSETS
from server.completion_trace import completion_trace
from server.store import Fault


class CompletionSourcePinTest(TestCase):
    def test_completion_trace_rejects_mismatched_registered_source_digest(self):
        role = 'seismic_examples_yingmai_builder_inputs_open_completion_geometry_csv'
        changed = {**ASSETS[role], 'sha256': '0' * 64}
        model = {'scientific_type': 's04_field_prior'}
        net = {'completions': [{'id': 'test', 'pieces': [265]}]}
        with patch.dict(ASSETS, {role: changed}):
            with self.assertRaises(Fault) as failed:
                completion_trace(None, model, net, 'test')
        self.assertEqual(failed.exception.status, 409)
        self.assertIn('登记摘要', str(failed.exception))
