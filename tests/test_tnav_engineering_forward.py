import datetime as dt
import unittest

from scripts.run_tnav_engineering_forward import controls, allocate_pv, reconcile_water


class EngineeringInputs(unittest.TestCase):
    def test_lr_history_carries_forward_and_stops_before_next_window(self):
        deck = "DATES\n 15 APR 2011 /\n/\nWCONHIST\n 'A' OPEN LRAT 9 2 80 3* 50 /\n/\nDATES\n 16 APR 2011 /\n/\nWCONHIST\n 'B' OPEN LRAT 7 0 0 3* 50 /\n/\n"
        plan, audit = controls(deck, ['A', 'B'], dt.date(2011,4,1), dt.date(2011,4,17))
        self.assertEqual(plan['events'][0]['wells']['A']['mode'], 'shut')
        self.assertEqual(plan['events'][-1]['wells']['A']['target'], 11.)
        self.assertEqual(plan['events'][-1]['wells']['B']['target'], 7.)
        self.assertEqual(audit[0]['source_bhp_MPa'], 5.)

    def test_nonoverlap_allocated_without_erasing_measured_overlap(self):
        pv = allocate_pv([80,20], [60,0], 100)
        self.assertAlmostEqual(sum(pv), 100.)
        self.assertGreaterEqual(pv[0],60.)
        self.assertGreater(pv[1],0.)
        with self.assertRaises(ValueError):
            allocate_pv([1,1], [60,40], 99)

    def test_inventory_constraint_preserves_direct_volume(self):
        sw = reconcile_water([50, 50], [30, 0], [.2, .8], [1., 1.], 25.)
        self.assertAlmostEqual(50 * (sw[0] + sw[1]), 25.)
        self.assertGreaterEqual(50 * sw[0], 6.)
        with self.assertRaises(ValueError):
            reconcile_water([50,50], [30,0], [.2,.8], [1.,1.], 5.)
