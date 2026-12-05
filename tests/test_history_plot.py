import unittest
import numpy as np
from server.history_plot import history_iteration_payload, history_plot_payload


def row(index, phase, period, start, end, value):
    return dict(row_id=index, kind=phase, period=period, start_day=start, day=end,
                value=value, sigma=1.0, status='used', location='W1', unit='sm3/d')


class HistoryPlotContract(unittest.TestCase):
    def test_align_rounds_by_scientific_keys_and_rank_only_history(self):
        oil = row(90, 'oil_rate', 'history', 0., 2., 4.)
        water = row(10, 'water_rate', 'history', 0., 2., 2.)
        held = row(12, 'oil_rate', 'prediction', 2., 4., 10.)
        raw = np.array([[[8., 4.], [2., 7.]], [[2., 4.], [5., 8.]]])
        forecast = np.array([[4., 2., 100.], [8., 5., 10.]])
        response = history_plot_payload([oil, water, held], [water, oil], raw, forecast, 'W1')
        self.assertEqual(response['best_index'], 0)
        self.assertEqual(response['rows'][0]['round_best'], [7., 4.])
        self.assertEqual(response['rows'][0]['prior_members'], [4., 7.])
        self.assertIsNone(response['rows'][2]['prior_members'])
        self.assertEqual(response['rows'][2]['round_best'], [None, None])
        self.assertEqual(response['rows'][2]['members'][0], 100.)

    def test_archived_task_does_not_invent_holdout_members(self):
        used = row(2, 'oil_rate', 'history', 0., 2., 4.)
        held = row(3, 'oil_rate', 'prediction', 2., 4., 10.)
        result = history_plot_payload([used, held], [used], np.array([[[3.], [5.]]]), None, 'W1')
        self.assertEqual(result['rows'][0]['members'], [3., 5.])
        self.assertIsNone(result['rows'][1]['members'])
        self.assertEqual(result['coverage'], 'history')

    def test_round_values_remain_aligned_to_observation_ids(self):
        water = row(10, 'water_rate', 'history', 0., 2., 2.)
        oil = row(90, 'oil_rate', 'history', 0., 2., 4.)
        raw = np.array([[[8., 4.], [2., 7.]], [[2., 4.], [5., 8.]]])
        result = history_iteration_payload([water, oil], raw, 'W1', [90, 10])
        self.assertEqual(result['member_count'], 2)
        self.assertEqual([r['row_id'] for r in result['observations']], [90, 10])
        self.assertEqual(result['rounds'], [
            {'iteration': 0, 'members': [[4., 7.], [8., 2.]]},
            {'iteration': 1, 'members': [[4., 8.], [2., 5.]]},
        ])

    def test_round_lookup_rejects_mismatched_well_or_interval(self):
        water = row(10, 'water_rate', 'history', 0., 2., 2.)
        oil = row(90, 'oil_rate', 'history', 1., 2., 4.)
        raw = np.array([[[8., 4.], [2., 7.]]])
        with self.assertRaises(ValueError):
            history_iteration_payload([water, oil], raw, 'W2', [90])
        with self.assertRaises(ValueError):
            history_iteration_payload([water, oil], raw, 'W1', [90, 10])
        with self.assertRaises(ValueError):
            history_iteration_payload([water, oil], raw, 'W1', [90, 90])
        with self.assertRaises(ValueError):
            history_iteration_payload([water, oil], raw, 'W1', [404])
