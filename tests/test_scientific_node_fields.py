"""Faults caught at the published dynamic-result reader."""

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import numpy as np

from server.scientific_arrays import display_field, displayed_flux, inventory_fields, playback_arrays
from server.scientific_view import network_scene
from server.store import Fault


AXES = {'node_ids': [0,1], 'phases': ['water','oil','gas'], 'components': ['water','oil','gas'],
        'edge_endpoints': [[0,1]], 'well_names': [], 'completion_ids': [], 'completion_wells': []}
NETWORK = {'nodes': [{'id':0, 'role':'C', 'xyz':[0,0,0]}, {'id':1, 'role':'F', 'xyz':[1,1,1]}],
           'links':[{'a':0,'b':1,'Tflow':1,'Tex':0}], 'wells':[], 'completions':[]}


def fixture():
    return {'day':np.array([0.,1.]),'pressure':np.array([[10.,11.],[10.,12.]]),
            'saturation':np.full((2,2,3),[.25,.5,.25])}


class ScientificArrayTest(unittest.TestCase):
    def test_playback_shares_immutable_arrays_and_reads_replaced_file(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'published.npz'
            np.savez_compressed(source, **fixture())

            def read():
                with playback_arrays(source) as arrays:
                    return arrays['pressure']

            with ThreadPoolExecutor(max_workers=4) as pool:
                loaded = list(pool.map(lambda _: read(), range(4)))
            self.assertTrue(all(item is loaded[0] for item in loaded))
            self.assertFalse(loaded[0].flags.writeable)
            replacement = source.with_name('replacement.npz')
            revised = fixture()
            revised['pressure'] += 10
            np.savez_compressed(replacement, **revised)
            replacement.replace(source)
            self.assertIsNot(loaded[0], read())
            np.testing.assert_array_equal(read(), revised['pressure'])

    def test_larger_archive_uses_normal_reader(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'published.npz'
            np.savez_compressed(source, **fixture())
            with patch('server.scientific_arrays._DYNAMIC_CACHE_LIMIT', 1):
                with playback_arrays(source) as arrays:
                    self.assertIsInstance(arrays, np.lib.npyio.NpzFile)
                    np.testing.assert_array_equal(arrays['pressure'], fixture()['pressure'])


    def test_illegal_values_and_axes_become_structured_errors(self):
        for field,fill in [('day',np.array([0.,0.])), ('pressure',np.array([['10','11'],['10','12']])),
                           ('pressure',np.array([[10.,11.],[10.,np.inf]])), ('pressure',np.array([[10.]])),
                           ('saturation',np.full((2,2,3),[2.,.5,.25])),
                           ('saturation',np.full((2,2,3),[.2,.5,.25]))]:
            with self.subTest(field=field,values=fill),self.assertRaises(Fault) as caught:
                arrays=fixture()
                arrays[field]=fill
                display_field(arrays,AXES,'water' if field=='saturation' else 'pressure')
            self.assertEqual(caught.exception.status,409)
            self.assertEqual(caught.exception.code,'SCIENTIFIC_VIEW')

    def test_missing_marks_use_null_without_contaminating_range(self):
        arrays=fixture()
        arrays['pressure'][0,1]=np.nan
        days, values, unit, span = display_field(arrays,AXES,'pressure')
        self.assertEqual(days.tolist(),[0,1])
        self.assertTrue(np.isnan(values[0,1]))
        self.assertEqual(unit,'MPa')
        self.assertEqual(span,[10,12])
        scene, objects = network_scene(NETWORK,'result',values=[10.,None],scale=span,field='pressure')
        self.assertIsNone(objects['1']['pressure'])
        self.assertTrue(all(np.isfinite(layer.get('colors',[])).all() for layer in scene['layers']))

    def test_saturation_roundoff_is_not_clipped(self):
        arrays=fixture()
        arrays['saturation'][0,1]=[0.,1.00000000017,0.]
        _, values, unit, span=display_field(arrays,AXES,'oil')
        self.assertEqual(values[0,1],1.00000000017)
        self.assertEqual((unit,span),('1',[0,1]))
        axes={**AXES,'phases':['gas','oil','water']}
        with self.assertRaises(Fault):
            display_field(arrays,axes,'oil')

    def test_flux_axis_checked_against_bound_network(self):
        arrays={'edge_index':np.array([[0,1]]),'edge_phase_rate':np.zeros((2,1,3)),
                'exchange_phase_rate':np.zeros((2,1,3)), 'completion_phase_rate':np.zeros((2,0,3)),
                'completion_nodes':np.array([],dtype=int),'well_bhp':np.zeros((2,0)), 'well_rate':np.zeros((2,0,3))}
        result=displayed_flux(arrays,AXES,NETWORK,2,1)
        self.assertEqual(result['edge_phase_rate'].shape,(1,3))
        arrays['edge_index']=np.array([[1,0]])
        with self.assertRaises(Fault):
            displayed_flux(arrays,AXES,NETWORK,2,1)

    def test_inventory_ranges_use_all_steps_and_preserve_missing_values(self):
        arrays=fixture()
        arrays['pv']=np.array([[10.,20.],[10.,20.]])
        arrays['component_concentration']=np.array([[[0.,3.,1.],[0.,np.nan,1.]],[[0.,2.,1.],[0.,4.,1.]]])
        _,pv,oil,saturation,ranges=inventory_fields(arrays,AXES)
        self.assertEqual(pv.shape,(2,2))
        self.assertEqual(oil[0,0],30.)
        self.assertTrue(np.isnan(oil[0,1]))
        self.assertEqual(saturation[0,1],.5)
        self.assertEqual(ranges,{'oil_component_sm3':[0,80.],'oil_saturation':[0,1]})

    def test_inventory_rejects_negative_values_and_wrong_component_order(self):
        arrays=fixture()
        arrays['pv']=np.array([[10.,20.],[10.,20.]])
        arrays['component_concentration']=np.ones((2,2,3))
        with self.assertRaises(Fault):
            inventory_fields(arrays,{**AXES,'components':['oil','water','gas']})
        arrays['component_concentration'][-1,0,1]=-1.
        with self.assertRaises(Fault):
            inventory_fields(arrays,AXES)
