import unittest
import numpy as np

from nodsim_builder.stage_a_r1 import (ancestor_closure, edge_semantics, medium_summary,
                                      partition_medium, small_screen)


class R1Tests(unittest.TestCase):
    def test_geometric_path_closure(self):
        np.testing.assert_array_equal(ancestor_closure([3],[0,0,1,1]), [True,True,False,True])

    def test_medium_pf_and_mix(self):
        m=medium_summary([6,3,1])
        self.assertEqual(m['dominant_role'],'C')
        self.assertTrue(m['mixed'])
        self.assertEqual(m['pressure_states'],1)

    def test_edge_semantics(self):
        m=edge_semantics('F','F',1.,2.,False)
        self.assertEqual((m['Tflow'],m['Tex']),(3.,0.))
        self.assertEqual(m['shared_law_components'],2)
        m=edge_semantics('F','Mv',1.,2.,True)
        self.assertEqual((m['Tflow'],m['Tex']),(0.,3.))

    def test_screen_requires_same_well_alternative_and_tiny_geometry(self):
        sizes={1:1,2:2,3:488,4:2}
        claims={1:{'A'},2:{'B'},3:{'A'},4:{'A','B'}}
        self.assertEqual(small_screen(sizes,claims,{'A'},2),{1})

    def test_one_seed_cannot_cross_disconnected_regions(self):
        with self.assertRaises(ValueError):
            partition_medium(np.array([0]),np.array([1]),np.array([1.]),3,np.array([0]))

class PoolSharingTests(unittest.TestCase):
    def test_exact_common_host_and_direct_well_contact(self):
        from nodsim_builder.stage_a_r1_vugs import pool_vugs
        graph=dict(pairs=np.array([[0,1],[0,2],[0,3],[0,4],[4,5]]),role=np.array([2,3,3,3,3,2]),
                   distance_m=np.array([0.,50.,50.,50.,50.,50.]),voxels=np.ones(6,dtype=int))
        owner=np.array([0,0,0,0,0,1]); seeds=[0,5]; tags=['main','main']
        pools=pool_vugs(graph,owner,seeds,tags,np.array([3]),3,500.)
        self.assertEqual(len(pools),1)
        self.assertEqual(pools[0]['host'],0)
        np.testing.assert_array_equal(owner,[0,2,2,0,0,1])

    def test_vug_link_confined_to_original_neighbor(self):
        model=edge_semantics('C','C',3.,4.,True)
        self.assertEqual(model['Tex'],0.)
        self.assertEqual(model['Tflow'],7.)
        self.assertEqual(model['pressure_states']+model['storage_states']+model['transport_states'],0)
