"""Independent smoke test for the application route and actual child calculation."""
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic,sleep
import unittest
import numpy as np

from nodsim_builder.seismic_io import CacheCatalog
from nodsim_handover.service import create_app
from nodsim_integration.pipeline import write

ROOT=Path.cwd()


class HandoverInterfaces(unittest.TestCase):
    def test_readonly_cache_and_relative_path(self):
        with TemporaryDirectory() as directory:
            folder=Path(directory)
            cube=np.arange(12,dtype=np.float32).reshape(2,2,3)
            np.save(folder/'cube.npy',cube)
            index=folder/'index.json'
            write(index,{'cubes':{'test':{'array':'cube.npy','shape':[2,2,3],'dtype':'<f4'}}})
            value=CacheCatalog(index).open_cube('test')
            np.testing.assert_array_equal(value,cube)
            self.assertFalse(value.flags.writeable)
            del value

    def test_flask_registered_case_runs_solver(self):
        with TemporaryDirectory() as directory:
            client=create_app({'small':ROOT/'configs/small.json'},Path(directory)).test_client()
            self.assertEqual(client.get('/api/nodsim/cases').json,{'cases':['small']})
            self.assertEqual(client.post('/api/nodsim/jobs',json={'case':'unknown'}).status_code,404)
            created=client.post('/api/nodsim/jobs',json={'case':'small'})
            self.assertEqual(created.status_code,202)
            url='/api/nodsim/jobs/'+created.json['job_id']
            deadline=monotonic()+70
            while monotonic()<deadline:
                current=client.get(url).json
                if 'exit_code' in current:
                    break
                sleep(.2)
            self.assertEqual(current.get('exit_code'),0,current)
            self.assertEqual(current['status'],'success')
            self.assertIn('success',client.get(url+'/log').json['text'])
            artifact=client.get(url+'/files/baseline_forward.json')
            with artifact:
                self.assertEqual(artifact.status_code,200)
                self.assertEqual(artifact.json['status'],'success')
            self.assertEqual(client.get(url+'/files/job.json').status_code,404)

