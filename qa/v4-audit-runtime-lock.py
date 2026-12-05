"""Check the isolated Python environment against the delivered dependency pins."""

import argparse
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import platform
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    root = Path(sys.prefix).resolve()
    assert root == (ROOT/'.venv').resolve() and sys.prefix != sys.base_prefix
    assert not (ROOT/'runtime').exists()
    lock = ROOT / 'requirements.lock.txt'
    pins = dict(tuple(line.strip().split('==')) for line in lock.read_text(encoding='utf-8-sig').splitlines() if line.strip())
    installed = {name:version(name) for name in pins}
    assert pins == installed
    subprocess.run([sys.executable, '-m', 'pip', 'check'], check=True)
    result = {
        'passed': True, 'python': platform.python_version(), 'architecture': platform.machine(),
        'isolated_environment': root.name, 'pip_check': True, 'pins': installed, 'requirements_sha256': hashlib.sha256(lock.read_bytes()).hexdigest(),
    }
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(json.dumps(result, indent=2)+'\n', encoding='utf-8')
    print(f'{len(installed)} dependency pins verified in {root.name}')


if __name__ == '__main__':
    main()
