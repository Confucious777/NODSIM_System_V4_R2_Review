"""Concurrent duplicate submit and intentional rerun behavior."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from server.store import Store
from worker.supervisor import Supervisor


class SubmissionTests(unittest.TestCase):
    def test_equivalent_active_request_reuses_queued_task_and_terminal_can_rerun(self):
        with TemporaryDirectory() as scratch:
            store = Store(Path(scratch))
            with patch('worker.supervisor.threading.Thread.start'):
                worker = Supervisor(store)
            request = {'project_id': 'yingmai', 'model_id': 'yingmai-static', 'operation': 'graph_inspect',
                       'engine_id': 'yingmai.full_graph', 'parameters': {}}
            with ThreadPoolExecutor(max_workers=2) as pool:
                first, second = list(pool.map(worker.submit, (request, request)))
            self.assertEqual(first['id'], second['id'])
            self.assertEqual(worker.q.qsize(), 1)
            self.assertEqual(worker.cancel(first['id'])['status'], 'cancelled')
            new = worker.submit(request)
            self.assertNotEqual(first['id'], new['id'])
