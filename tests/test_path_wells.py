"""Keep registered well coordinates on their original axes."""

import unittest

from server.path_wells import parse_well_tracks


CSV = '''well,md_deck,x_deck,y_deck,z_deck,inline_fractional,crossline_fractional,conditional_k_fractional,vertical_status
A,0,500,700,25,90.01,30.01,13,unverified
A,1,501,701,26,,30.02,14,unverified
A,2,502,702,27,90.03,30.03,15,unverified
A,3,503,703,28,90.04,30.04,16,unverified
B,0,600,800,50,120,40,18,unverified
'''


class PathWellTests(unittest.TestCase):
    def test_plan_coordinates_keep_gaps_and_do_not_use_conditional_k(self):
        [well] = parse_well_tracks(CSV, {'A'})
        self.assertEqual(well['id'], 'A')
        self.assertEqual(well['samples'][0], {'md': 0., 'plan': [90.01, 30.01], 'deck_xyz_m': [500., 700., 25.]})
        self.assertIsNone(well['samples'][1]['plan'])
        self.assertEqual(well['samples'][2]['plan'], [90.03, 30.03])
        self.assertEqual(well['vertical_status'], ['unverified'])

    def test_rejects_nonfinite_components_and_conflicting_station_id(self):
        for source in (CSV.replace('501,701', 'nan,701'), CSV.replace('A,2,502', 'A,1,502')):
            with self.assertRaises(ValueError):
                parse_well_tracks(source, {'A'})
