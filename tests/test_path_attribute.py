"""Verify native-volume profiles retain audited coordinates and quality flags."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from server.path_attribute import attribute_profile


REFERENCE = {'attribute': 'C', 'origin': [500, 610, 0], 'shape': [3, 4, 5], 'native_sha256': 'c'}
ROW = {'id': 'w1/w2/primary', 'indices': [[500, 610, 0], [501, 610, 0], [501, 610, 1]]}
AUDIT = {'reference_shape': REFERENCE['shape'], 'source_sha256': {'C': 'c', 'M': 'm', 'D': 'd', 'R': 'r'},
         'fault_hole': {'IL': 500, 'unavailable_voxels': 20},
         'fault_indices_for_reference': {'IL': 'i-1', 'XL': 'j+10', 'k': 'k+4'},
         'detail': 'registered-grid.csv'}


def geometry(key, sha, origin=None, shape=None):
    return {'id': key, 'name': key, 'native_sha256': sha, 'origin': origin or REFERENCE['origin'],
            'shape': shape or REFERENCE['shape'], 'metadata': {'attribute_unit': 'unknown'}}


class AttributeProfileTests(unittest.TestCase):
    def setUp(self):
        self.db = SimpleNamespace(meta={'mapping': dict(AUDIT)}, attrs={
            'C': geometry('C','c'), 'M': geometry('M','m'), 'R': geometry('R','r'),
            'D': geometry('D','d',[501,600,0],[2,14,9])})

    def test_selects_fault_samples_in_native_grid_and_preserves_a_missing_trace(self):
        with patch('server.path_attribute.raw_native', return_value=(np.array([3., 4.]), 'segy/D')) as read:
            data = attribute_profile(self.db, ROW, REFERENCE, 'D')
        read.assert_called_once()
        coords = read.call_args.args[2]
        self.assertEqual([axis.tolist() for axis in coords], [[0,0],[10,10],[4,5]])
        self.assertEqual(data['native_offset'], [0,0,4])
        samples = data['samples']
        self.assertEqual([sample['indices'] for sample in samples], ROW['indices'])
        self.assertEqual([sample['native_indices'] for sample in samples], [None,[501,610,4],[501,610,5]])
        self.assertEqual([sample['value'] for sample in samples], [None,3.,4.])
        self.assertEqual([sample['qc'] for sample in samples], ['outside_native_grid','valid','valid'])

    def test_preserves_raw_suspect_values_and_finite_zero(self):
        with patch('server.path_attribute.raw_native', return_value=(np.array([-9., 0., np.nan]), 'segy/M')):
            samples = attribute_profile(self.db, ROW, REFERENCE, 'M')['samples']
        self.assertEqual([sample['value'] for sample in samples], [-9.,0.,None])
        self.assertEqual([sample['qc'] for sample in samples], ['suspect_negative','valid','missing'])

    def test_rejects_mismatched_hash_and_registration(self):
        self.db.attrs['M']['native_sha256'] = 'mismatch'
        self.db.meta['mapping']['fault_indices_for_reference'] = {'IL':'i','XL':'j','k':'k'}
        for key in ('M','D'):
            with self.subTest(key=key), self.assertRaises(ValueError):
                attribute_profile(self.db, ROW, REFERENCE, key)
