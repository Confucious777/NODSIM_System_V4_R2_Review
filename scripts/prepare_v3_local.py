"""Prepare an isolated UI V3 installation beside the registered field data."""

import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
DIRECTORIES = (
    'runtime', 'datasets', 'handoff', 'handoff_v2', 'core_resources',
    'core/seismic_nodsim/examples/yingmai', 'core/seismic_nodsim/examples/blackoil60',
    'core/seismic_nodsim/examples/history96', 'core/seismic_nodsim/examples/field_replay',
    'core/seismic_nodsim/reference_results', 'core/seismic_nodsim/templates',
)
FILES = ('core/seismic_nodsim/host_cases.json', 'web/yingmai-channel-data.js', 'web/yingmai-channel-plotly.js')
WORK_DATA = ('runs', 'field-review', 'field-research', 'rc-checkpoints', 'blobs', 'model-edits', 'workflows', 'path-results')


def prepare(source, import_workspace, source_workspace=None, *, skip_runtime=False):
    source = source.resolve(strict=True)
    marker = 'core/asset_catalog.json' if skip_runtime else 'runtime/python.exe'
    if source == ROOT or not (source / marker).is_file():
        raise ValueError('请选择有效的 NODSIM 源工程目录')
    for name in DIRECTORIES:
        if skip_runtime and name == 'runtime':
            continue
        src, dst = source/name, ROOT/name
        if src.is_dir():
            for folder, dirs, names in os.walk(src):
                dirs[:] = [item for item in dirs if item != '__pycache__']
                target_folder = dst / Path(folder).relative_to(src)
                for name in names:
                    if Path(name).suffix in {'.pyc', '.nbc', '.nbi'}:
                        continue
                    target = target_folder / name
                    if not target.exists():
                        target_folder.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(Path(folder) / name, target)
    for name in FILES:
        src, dst = source/name, ROOT/name
        if src.is_file() and not dst.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
    if import_workspace:
        live = (source_workspace or source / 'workspace').resolve(strict=True)
        target = ROOT / 'workspace'
        if target.exists():
            raise FileExistsError('请选择尚无 workspace 的目标工程')
        if (live / 'instance.json').exists():
            raise RuntimeError('复制项目快照前，请停止源工作区的服务')
        origin_path = (live / 'platform.sqlite3').resolve(strict=True)
        with TemporaryDirectory(prefix='.workspace-import-', dir=ROOT) as folder:
            staged = Path(folder).resolve() / 'workspace'
            if not staged.is_relative_to(ROOT) or target.parent != ROOT:
                raise RuntimeError('迁移目录不在目标工程内')
            staged.mkdir()
            for name in WORK_DATA:
                if (live / name).is_dir():
                    shutil.copytree(live / name, staged / name)
            with closing(sqlite3.connect(origin_path.as_uri() + '?mode=ro', uri=True)) as db, \
                    closing(sqlite3.connect(staged / 'platform.sqlite3')) as copy:
                db.backup(copy)
                if copy.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                    raise RuntimeError('快照数据库核验失败')
            if target.exists() or (live / 'instance.json').exists():
                raise RuntimeError('迁移期间源或目标目录状态发生变化')
            staged.rename(target)
    pins=json.loads((ROOT/'core/asset_catalog.json').read_text('utf-8-sig'))
    print(f'已配置 {sum((ROOT/record["path"]).is_file() for record in pins.values())} 项计算资源。')
    if (source / 'datasets' / 'datahub-v1').is_dir():
        config = ROOT / 'datasets' / 'datahub-source-root.json'
        config.parent.mkdir(parents=True, exist_ok=True)
        if not config.exists():
            config.write_text(json.dumps({'source_root': str(source.parent)}, ensure_ascii=False), encoding='utf-8')
    print('地震源按登记的文件指纹核对。可从源工程所在数据目录读取本机原始地震体。')


if __name__ == '__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('source',type=Path)
    cli.add_argument('--import-workspace',action='store_true')
    cli.add_argument('--skip-runtime',action='store_true',help='使用目标目录中已配置的 Python 环境')
    cli.add_argument('--source-workspace',type=Path,help='省略时使用源工程的 workspace 目录')
    args=cli.parse_args()
    if args.source_workspace and not args.import_workspace:
        cli.error('--source-workspace 需要同时使用 --import-workspace')
    prepare(args.source, args.import_workspace, args.source_workspace, skip_runtime=args.skip_runtime)
