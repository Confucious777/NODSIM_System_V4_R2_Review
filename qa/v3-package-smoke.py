"""Start an extracted NODSIM delivery in a fresh Windows directory and check local data."""

import argparse
import hashlib
import json
from pathlib import Path
import socket
import subprocess
import urllib.request
import zipfile


def require_port(port):
    with socket.socket() as test:
        test.bind(('127.0.0.1', port))


def run(package, source, directory, port, output, source_workspace=None, path_model=None):
    require_port(port)
    destination = directory.resolve()
    destination.mkdir()
    with zipfile.ZipFile(package) as delivery:
        if delivery.testzip() is not None:
            raise ValueError('Package integrity check failed')
        for entry in delivery.infolist():
            target = (destination / entry.filename).resolve()
            if not target.is_relative_to(destination):
                raise ValueError('Invalid package path')
        manifests = [entry for entry in delivery.namelist() if entry.endswith('/版本与证据清单.json')]
        if len(manifests) != 1 or len(Path(manifests[0]).parts) != 2:
            raise ValueError('Package must have a single root manifest')
        delivery.extractall(destination)
    manifest_path = destination / manifests[0]
    install = manifest_path.parent
    manifest = json.loads(manifest_path.read_text('utf-8-sig'))
    flags = subprocess.CREATE_NO_WINDOW
    prepare = [str(source / 'runtime/python.exe'), '-X', 'utf8',
               str(install / 'scripts/prepare_v3_local.py'), str(source)]
    if source_workspace is not None:
        prepare.extend(['--import-workspace', '--source-workspace', str(source_workspace)])
    result = subprocess.run(prepare, cwd=install, check=True, capture_output=True,
                            timeout=600, creationflags=flags)
    print(result.stdout.decode('utf-8', errors='replace'), flush=True)
    started = False
    try:
        subprocess.run(['cmd.exe', '/d', '/c', f'启动平台.cmd --port {port} --no-open'],
                       cwd=install, check=True, timeout=40, creationflags=flags)
        client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        origin = f'http://127.0.0.1:{port}/api/v1'

        def get(endpoint):
            with client.open(origin + endpoint, timeout=15) as response:
                return json.load(response)

        health = get('/health')
        started = Path(health['project_root']).resolve() == install.resolve()
        if not started or Path(health['workspace']).resolve() != (install / 'workspace').resolve():
            raise AssertionError('Service is outside the extracted workspace')
        catalog = get('/data/catalog?project_id=yingmai')
        attributes = [row['id'] for row in catalog['attributes'] if row['arbitrary']]
        preview = get('/data/volume-preview?project_id=yingmai&attr=C&mode=grid')
        ndg = origin + '/data/scene?project_id=yingmai&view=network&format=ndg1&limit=1000'
        with client.open(ndg, timeout=15) as response:
            geometry = response.read(4)
        if len(attributes) != 8 or len(preview['values']) != 25920 or geometry != b'NDG1':
            raise AssertionError('Native data or geometry preview mismatch')
        with package.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        report = {'package': package.name, 'package_sha256': digest,
                  'commit': manifest['commit'], 'root': str(install), 'port': port, 'python': health['python'],
                  'native_attributes': attributes, 'preview_samples': len(preview['values']),
                  'geometry_encoding': geometry.decode(), 'passed': True}
        if path_model is not None:
            endpoint = f'/models/{path_model}'
            paths = get(endpoint + '/paths?project_id=yingmai')
            channel = get(endpoint + '/path-geometry?project_id=yingmai&network=true&background=true')
            points = sum(len(row['indices']) for row in paths['paths'])
            if (paths['model_id'] != path_model or not channel['available'] or
                len(paths['paths']) != 8 or points != 3856 or channel['voxel_count'] != 210714 or
                len(channel['network']['edges']) != 44):
                raise AssertionError('Field path or geometry registration changed after package transfer')
            report['field_path_registration'] = {'model':path_model, 'paths':len(paths['paths']),
                                                 'vertices':points, 'channel_voxels':channel['voxel_count'],
                                                 'network_edges':len(channel['network']['edges'])}
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps(report, ensure_ascii=False), flush=True)
    finally:
        if started:
            subprocess.run([str(install / 'runtime/python.exe'), '-X', 'utf8', str(install / 'scripts/control.py'), 'stop'],
                           cwd=install, check=True, timeout=25, creationflags=flags)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('package', type=Path)
    parser.add_argument('rc_source', type=Path)
    parser.add_argument('fresh_directory', type=Path)
    parser.add_argument('evidence', type=Path)
    parser.add_argument('--port', type=int, default=8868)
    parser.add_argument('--source-workspace', type=Path, help='Registered local snapshot to migrate')
    parser.add_argument('--path-model', help='Registered Yingmai path model to check after migration')
    args = parser.parse_args()
    run(args.package.resolve(strict=True), args.rc_source.resolve(strict=True), args.fresh_directory,
        args.port, args.evidence.resolve(), args.source_workspace, args.path_model)


if __name__ == '__main__':
    main()
