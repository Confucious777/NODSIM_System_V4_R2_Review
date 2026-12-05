"""Round-trip the path geometry format and explicit native-coordinate provenance."""

import base64
import json
from struct import unpack_from
import unittest
from xml.etree import ElementTree as ET

import numpy as np

from server.path_vtp import encode_path_vtp


def decode(root, query, dtype):
    blob = base64.b64decode(root.find(query).text)
    assert unpack_from('<I', blob)[0] == len(blob)-4
    return np.frombuffer(blob, dtype=dtype, offset=4)


class VtpExportTest(unittest.TestCase):
    def test_native_paths_and_points_keep_family_and_order(self):
        dataset = {'project_id':'Y','model_id':'m','coordinate_status':'nominal',
                   'files':{'points': {'sha256':'p'}},'mapping_sha256':'m','completion_source':{'sha256':'w'}}
        paths = [{'id':'a/b/primary','well_a':'a','well_b':'b','kind':'primary','length_nominal_m':8,
                  'indices':[[501,610,4],[502,610,4]],'patches':[2,3],'nodes':[1,1],'media':['F','C'],
                  'completion_contacts':[{'id':7,'indices':[501,610,4],'well':'a'}]}]
        support = {'source':{'labels_sha256':'g'},'patches':[{'patch':2,'medium':'F','paths':['a/b/primary'],
                                                            'indices':np.array([[501,610,4],[501,611,4]])}],
                   'background':np.array([[5,502,613,4]])}
        geometry = {'nodes':[{'id':1,'patch':2,'medium':'F','indices':[501.5,610.5,4]},
                             {'id':2,'patch':3,'medium':'C','indices':[502.5,610.5,4]}],
                    'edges':[{'id':'flow:1:2','a':1,'b':2,'kind':'flow'}]}
        doc=ET.fromstring(encode_path_vtp(dataset,paths,support,geometry))
        self.assertEqual(doc.attrib['type'],'PolyData')
        piece=doc.find('.//Piece')
        self.assertEqual([piece.attrib[key] for key in ('NumberOfPoints','NumberOfVerts','NumberOfLines')],['8','6','2'])
        coords=decode(piece,'./Points/DataArray','<f8').reshape(-1,3)
        offsets=decode(piece,"./Lines/DataArray[@Name='offsets']",'<i4')
        order=decode(piece,"./Lines/DataArray[@Name='connectivity']",'<i4')
        self.assertEqual(offsets.tolist(),[2,4])
        np.testing.assert_array_equal(coords[order[:2]],[[610,501,4],[610,502,4]])
        np.testing.assert_array_equal(coords[order[2:]],[[610.5,501.5,4],[610.5,502.5,4]])
        meta=json.loads(decode(doc,".//FieldData/DataArray[@Name='NODSIM_metadata_utf8']",'u1').tobytes())
        self.assertEqual(meta['axes'],['XL','IL','k'])
        self.assertEqual(meta['paths'][0]['id'],'a/b/primary')
        self.assertEqual(meta['geometry_source']['labels_sha256'],'g')
        self.assertEqual(meta['network_edges'],['flow:1:2'])
        cells=decode(piece,"./CellData/DataArray[@Name='ObjectFamily']",'u1')
        self.assertEqual(len(cells),8)
        self.assertEqual(len(set(cells.tolist())),6)
