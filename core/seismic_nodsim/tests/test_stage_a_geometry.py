import unittest
import numpy as np
from nodsim_builder.stage_a_source import classify, tile_labels, face_pairs


class SourceGeometryTest(unittest.TestCase):
    def test_precedence_and_no_matrix_inference(self):
        x = lambda v: np.array(v, dtype=float)
        cfg = dict(cavity_min=.05,vug_min=.05,fracture_high=.01,fracture_joint=.005,fault_joint=.25)
        got = classify(x([1.,0.,0.,0.,0.]),x([0.,.1,.1,0.,0.]),x([.3,.01,0.,.006,.001]),x([1.,1.,0.,.9,1.]),cfg)
        np.testing.assert_array_equal(got,[1,2,3,2,0])

    def test_only_faces_connect_and_local_patch_starts_are_deterministic(self):
        c=np.zeros((3,3,3),dtype=np.uint8)
        c[0,0,0]=c[1,0,0]=1
        c[2,0,0]=2
        c[2,1,1]=3
        lab,k,vox,_=tile_labels(c,2)
        np.testing.assert_array_equal(vox,[2,1,1]); np.testing.assert_array_equal(k,[1,2,3])
        pairs,area=face_pairs(lab,len(k),[15,15,4]); np.testing.assert_array_equal(pairs,[[0,1]])
        np.testing.assert_array_equal(area,[60.])
