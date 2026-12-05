"""Tests for the V4 reader of already calculated well paths."""

import unittest

from server.path_results import parse_paths


VERTICES = """起点井,终点井,类型,顶点序号,Inline,Crossline,样点索引,X_m,Y_m,名义深度_m,地震片区,NODSIM节点,介质
A,B,primary,0,90,25,11,100,200,600,4,0,裂缝
A,B,primary,1,91,25,11,115,200,600,5,1,洞穴
A,B,primary,2,91,25,12,115,200,604,5,1,洞穴
"""
SUMMARY = """起点井,终点井,类型,体素顶点数,沿体素路径长度_m,名义最浅_m,名义最深_m,起井完井片段,终井完井片段
A,B,primary,3,19.000,600,604,7,9
"""


class PathResultsTest(unittest.TestCase):
    def parse(self, vertices=VERTICES, summary=SUMMARY, owner=(0, 0, 0, 0, 0, 1)):
        return parse_paths(vertices, summary, owner, {(0, 1): 'flow:0:1'})

    def test_preserves_native_and_nominal_points_and_actual_edges(self):
        paths = self.parse()
        self.assertEqual(len(paths), 1)
        path = paths[0]
        self.assertEqual(path['id'], 'A/B/primary')
        self.assertEqual(path['indices'], [[90, 25, 11], [91, 25, 11], [91, 25, 12]])
        self.assertEqual(path['nominal_xyz_m'][-1], [115, 200, 604])
        self.assertEqual(path['length_nominal_m'], 19)
        self.assertEqual(path['completion_pieces'], [7, 9])
        self.assertEqual(path['patches'], [4, 5, 5])
        self.assertEqual(path['nodes'], [0, 1, 1])
        self.assertEqual(path['crossings'], [{'step': 1, 'source': 0, 'target': 1, 'edge_id': 'flow:0:1'}])

    def test_rejects_gaps_bad_values_and_inconsistent_owner(self):
        for vertices in (
            VERTICES.replace(',91,25,12,', ',91,25,14,'),
            VERTICES.replace(',115,200,604,', ',nan,200,604,'),
            VERTICES.replace(',5,1,洞穴', ',5,0,洞穴'),
            VERTICES.replace(',primary,2,', ',primary,1,'),
        ):
            with self.subTest(vertices=vertices), self.assertRaises(ValueError):
                self.parse(vertices)
        with self.assertRaises(ValueError):
            self.parse(summary=SUMMARY.replace('19.000', '21.000'))

    def test_reports_crossing_without_registered_edge(self):
        [path] = parse_paths(VERTICES, SUMMARY, (0, 0, 0, 0, 0, 1), {})
        self.assertIsNone(path['crossings'][0]['edge_id'])
