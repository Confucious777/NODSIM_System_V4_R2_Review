"""Assemble the V4 R2 local review archive from tracked source and published QA evidence."""

import argparse
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import subprocess
import sys
import tempfile
import zipfile

# The embedded Windows Python runtime uses a restricted module search path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_v4_review import verify_review

ROOT = Path(__file__).resolve().parents[1]
PREFIX = 'NODSIM_System_V4.0_R2'
EVIDENCE = ROOT / 'evidence/v4-r2'
REPORTS = (
    'panel-resize/shell-layout.json', 'project-version/project-version.json',
    'property-import/property-import.json', 'property-provenance/property-provenance-browser.json',
    'production-dynamics/production-dynamics.json',
    'production-trace/production-trace-browser.json',
    'seismic-qc-trace/seismic-qc-trace.json', 'well-spatial/well-spatial.json',
    'seismic-read-audit.json', 'seismic-grid/seismic-grid-browser.json', 'seismic-reuse-before.json',
    'archived-units/archived-units.json', 'unit-ownership-audit.json', 'parameter-version/parameter-version-report.json',
    'simulation-plan/simulation-plan.json', 'plan-properties/plan-properties.json',
    'schedule-editor/schedule-editor.json', 'history-preflight/history-preflight.json', 'engineering-schedule/browser-report.json',
    'history-quality/specialized-report.json', 'color-audit/color-audit.json',
    'history-iterations/source-audit.json', 'history-iterations/browser-report.json',
    'field-scenarios/source-audit.json', 'field-scenarios/browser-report.json',
    'development-plans/development-plans.json', 'evidence-linkage/evidence-linkage.json',
    'dynamic-source/dynamic-source.json', 'dynamic-contract/dynamic-contract-report.json',
    'forward-series-audit.json', 'edge-throughput-audit.json', 'oil-inventory-audit.json', 'runtime-lock-audit.json',
    'regression/v3-oil-inventory/oil-inventory.json', 'regression/v3-model-parameters/model-parameters.json',
    'input-package-review.json', 'original-r2-search.json',
    'equivalence-source-audit.json', 'equivalence/equivalence-browser.json',
    'dynamic-playback/dynamic-playback-audit.json', 'dynamic-playback/dynamic-playback-baseline.json',
    'dynamic-io-before.json', 'dynamic-io-after.json',
    'spatial-v4/specialized-report.json', 'spatial-resource/spatial-resource.json', 'topology-edits/browser-report.json',
    'path-performance/path-performance.json', 'path-workbench/path-workbench-report.json', 'path-representation/browser-report.json',
    'task-lifecycle/task-lifecycle.json', 'task-restart-audit.json', 'task-selection/browser-report.json',
    's03-business/browser-run.json', 'well-source-audit.json', 'path-source-audit.json',
    'well-registration-audit.json', 'well-registration/well-registration-browser.json',
    'path-attribute-source-audit.json', 'path-vtp-vtk-audit.json',
    'regression/v3-completion-trace/completion-trace.json',
    'regression/v3-ownership-mapping/ownership-mapping.json',
    'regression/v3-artifact-library/artifact-library.json',
    'regression/v3-quality-checks/quality-checks.json', 'topology-validation/topology-validation.json',
    'regression/v3-connection-evidence/connection-evidence.json',
    'regression/v3-planned-contracts/planned-contracts.json',
    'regression/v3-published-diagnostics/published-diagnostics.json',
    'diagnostic-results/diagnostic-results.json', 'diagnostic-source-audit.json',
    'diagnostic-results-repro/diagnostic-results.json',
    'project-transfer/project-transfer.json', 'regression/v3-dynamic-layout/dynamic-layout.json',
)
FIGURES = (
    'path-workbench/50-real-occupancy.svg', 'path-workbench/50-real-occupancy.pdf',
    'path-workbench/50-real-occupancy-300dpi.png', 'path-workbench/53-profile-D.csv',
    'path-workbench/49-selected-yingmai.vtp', 'path-workbench/51-path-centerlines.vtp',
    'path-workbench/54-paths-channel-network.vtp', 'history-quality/history-fit.svg',
    'path-workbench/54-selected-patch.json', 'path-workbench/54-selected-node.json',
    'path-workbench/54-selected-completion-contact.json',
    'path-workbench/54-selected-engineering-completion.json', 'path-workbench/54-unmapped-exchange.json',
    'path-workbench/54-selected-group.json', 'path-workbench/54-native-multiselect.json',
    'history-quality/33_fit-oil.csv', 'history-quality/33_fit.png', 'history-quality/33_fit-matrix.csv',
    'history-quality/33_fit-liquid.csv', 'history-quality/35_uncertainty-values.json',
    'history-iterations/35_迭代分位.png', 'field-scenarios/43_field_water_cut.png',
    'topology-edits/17_合并预览.png', 'topology-edits/17_拆分预览.png', 'topology-edits/17_拆分版本.png',
    'regression/v3-artifact-library/45_exports.png', 'regression/v3-artifact-library/45_metadata.json',
    'regression/v3-published-diagnostics/37_exchange_water.png', 'regression/v3-published-diagnostics/37_exchange_water.csv',
    'regression/v3-oil-inventory/40_final_inventory.png', 'regression/v3-oil-inventory/40_saturation_filter.png',
    'regression/v3-oil-inventory/40_filtered.csv', 'regression/v3-model-parameters/27_initial_state.png',
    'regression/v3-model-parameters/27_initial_state.csv',
    'engineering-schedule/28_field_controls.png', 'engineering-schedule/28_field_filtered.csv',
    'task-selection/44_restored_task.png',
    'project-transfer/01_failed_import_retains_project.png',
    'parameter-version/44_编辑任务与生成版本.png',
    'dynamic-contract/30_逐井全量CSV.csv', 'dynamic-contract/30_逐井相量.svg',
    'dynamic-contract/30_逐井相量.pdf', 'dynamic-contract/48_实测节点帧.csv',
    'dynamic-playback/48_播放起始.png', 'dynamic-playback/48_四视窗连续播放.png',
    'equivalence/23_等效模型同工况对照.png', 'equivalence/23_0_出口通量.csv',
    'equivalence/23_0_Schur.csv', 'topology-validation/19_原生归属.png',
    'archived-units/14_ownership.png', 'archived-units/14_source_map.png', 'archived-units/14_matrix_state.png',
    'well-registration/05_工程完井图层.png', 'well-registration/05_井震平面核对.png',
    'well-spatial/20_components.png', 'well-spatial/20_component_members.csv',
    'evidence-linkage/47_edge_contact.png', 'evidence-linkage/47_edge_evidence.json',
    'regression/v3-ownership-mapping/21_members.png', 'regression/v3-ownership-mapping/21_fault_track.png',
    'regression/v3-ownership-mapping/central_voxel_ownership.csv',
    'regression/v3-ownership-mapping/cave_peak_voxel_ownership.csv',
    'regression/v3-ownership-mapping/fault_track_voxel_ownership.csv',
    'production-trace/07_全区生产缺测.png', 'production-trace/07_全区注入缺测.png',
    'property-provenance/06_PVDO.svg', 'property-provenance/06_PVDG.svg',
    'property-provenance/06_SWOF_24.svg', 'property-provenance/06_SGOF_24.svg',
    'property-provenance/26_SGOF_24.svg', 'property-provenance/26_登记相渗原值.png',
    'seismic-grid/03_D原生切片.png', 'seismic-grid/04_D原生三向剖面.png', 'seismic-grid/08_M极值质控.png',
)


def run_git(*args):
    return subprocess.check_output(['git', '-C', str(ROOT), *args])


def checked_file(relative):
    target = (EVIDENCE / relative).resolve(strict=True)
    if not target.is_file() or not target.is_relative_to(EVIDENCE.resolve(strict=True)):
        raise ValueError(f'Invalid evidence file: {relative}')
    return target


def load_report(relative):
    return json.loads(checked_file(relative).read_text(encoding='utf-8-sig'))


SCENE_ENTRYPOINTS = {
    'v3-workbench.js': '01 06 18 24 42 43 46',
    'v3-science.js': '02 03 04 09 12 13 14 15 16 17 21 30 31 47 48',
    'v3-well-workbench.js': '05 11',
    'v3-production-dynamics.js': '07',
    'v3-quality.js': '08 19',
    'ui-s03.js': '10',
    'v3-partitions.js': '20',
    'v3-parameter-view.js': '22',
    'ui-analysis.js': '23',
    'v3-forward-plans.js': '25 29',
    'v3-plan-property.js': '26',
    'v3-initial-plan.js': '27',
    'v3-schedule.js · v4-engineering-schedule.js': '28',
    'v3-history.js': '32 33 34 35',
    'v4-diagnostic-view.js': '36 38',
    'v3-history-diagnostics.js': '37',
    'v3-planned.js': '39 41',
    'v3-oil-inventory.js': '40',
    'ui-jobs.js': '44',
    'v3-artifact-library.js': '45',
    'v4-path-workbench.js': '49 50 51 52 53 54',
}
VIEWPORT_REPORTS = ('browser-54', 'responsive/1366x768', 'responsive/1920x1080')


def scene_api_index(commit, checked_sources):
    reports = [load_report(directory+'/browser-report.json') for directory in VIEWPORT_REPORTS]
    bindings = [report.get('sourceBinding') for report in reports]
    if not any(bindings):
        return None
    if any(not item or item['revision'] != commit for item in bindings):
        raise ValueError('Browser records must reference the packaged source revision')
    entrypoints = {}
    for filenames, ids in SCENE_ENTRYPOINTS.items():
        entry = ['web/' + filename for filename in filenames.split(' · ')]
        for name in entry:
            if name not in checked_sources:
                raise ValueError('Missing scene source file: ' + name)
        for scene in ids.split():
            if scene in entrypoints:
                raise ValueError('Repeated scene source mapping: ' + scene)
            entrypoints[scene] = entry
    snapshots = [{row['id']: row for row in report['records']} for report in reports]
    expected = {f'{i:02}' for i in range(1,55)}
    if set(entrypoints) != expected or any(set(rows) != expected for rows in snapshots):
        raise ValueError('Scene index requires all 54 routes')
    lines = [
        '# V4.0 R2 场景源码与实测接口索引', '',
        f'复核提交 `{commit}`。',
        '三种窗口尺寸均从同一提交的本机实例访问。实际接口记录来自场景开启后的浏览器请求。',
        '操作流程、物理量和缺失状态的专项证据见 [54 场景验收记录](docs/V4_R2_54场景阶段清单.md)。',
        '原版复现及待登记成果见 [终验核对](docs/V4_R2_终验核对.md)。', '',
        '| 场景 | 主要源码入口 | 1600 × 1000 实机截图 | 实际接口请求 |',
        '| --- | --- | --- | --- |',
    ]
    for scene in sorted(expected):
        record = snapshots[0][scene]
        files = '、'.join(f'[{Path(name).name}]({name})' for name in entrypoints[scene])
        requests = []
        for viewport in snapshots:
            for call in viewport[scene]['requests']:
                names = ', '.join(call['queryFields'])
                fields = f'（{names}）' if names else ''
                result = call.get('status') or (call.get('failure') or '记录期内待响应')
                detail = f"`{call['method']} {call['path']}` {result}{fields}"
                if detail not in requests:
                    requests.append(detail)
        actual = '<br>'.join(requests) or '复用工作区已加载信息'
        lines.append(f"| {scene} {record['page']} | {files} | [截图](<evidence/v4-r2/browser-54/{record['file']}>) | {actual} |")
    return '\n'.join(lines)+'\n'


def evidence_paths():
    listing = list(REPORTS) + list(FIGURES)
    for path in VIEWPORT_REPORTS:
        name = f'{path}/browser-report.json'
        report = load_report(name)
        records = report['records']
        if report['incidents'] or len(records) != 54 or any(row['error'] or row['overflow'] for row in records):
            raise ValueError(f'Incomplete layout record: {name}')
        listing.append(name)
        if path == 'browser-54':
            if any(not row['file'] for row in records):
                raise ValueError('Missing scene screenshot')
            listing.extend(f'{path}/{row["file"]}' for row in records)
    paths = load_report('path-workbench/path-workbench-report.json')
    if not paths['passed'] or len(paths['screenshots']) < 12:
        raise ValueError('The path workbench evidence is incomplete')
    listing.extend(f'path-workbench/{item["file"]}' for item in paths['screenshots'])
    return tuple(dict.fromkeys(listing))


def package(destination, revision):
    commit = run_git('rev-parse', '--verify', f'{revision}^{{commit}}').decode().strip()
    tracked = run_git('archive', '--format=zip', commit)
    changed = run_git('-c', 'core.quotepath=false', 'diff', '--name-status', '350cfa1', commit).decode('utf-8')
    destination.parent.mkdir(exist_ok=True, parents=True)
    if destination.exists():
        raise FileExistsError(destination)
    manifest = {'product': 'NODSIM V4.0 R2', 'commit': commit, 'base_commit': '350cfa1',
                'acceptance': '阶段复核', 'files': {}}

    with tempfile.TemporaryDirectory(prefix='.v4-review-', dir=destination.parent) as temp:
        staging = Path(temp) / destination.name
        with zipfile.ZipFile(staging, 'w', zipfile.ZIP_DEFLATED, compresslevel=4) as output:
            def add(name, data):
                leaf = PurePosixPath(name)
                if leaf.is_absolute() or '..' in leaf.parts or name in manifest['files']:
                    raise ValueError(f'Invalid or repeated package member: {name}')
                manifest['files'][name] = {'sha256': hashlib.sha256(data).hexdigest(), 'bytes': len(data)}
                output.writestr(f'{PREFIX}/{name}', data)

            with zipfile.ZipFile(io.BytesIO(tracked)) as source:
                for file in source.infolist():
                    if not file.is_dir():
                        add(file.filename, source.read(file))
            for relative in evidence_paths():
                add('evidence/v4-r2/' + relative, checked_file(relative).read_bytes())
            scene_index = scene_api_index(commit, manifest['files'])
            if scene_index is not None:
                add('场景源码与实测接口索引.md', scene_index.encode('utf-8'))
            add('版本变更文件清单.txt', changed.encode('utf-8'))
            output.writestr(f'{PREFIX}/版本与证据清单.json', json.dumps(manifest, ensure_ascii=False, indent=2))
        audit = verify_review(staging)
        staging.rename(destination)
    digest = audit['package_sha256']
    destination.with_suffix('.sha256').write_text(f'{digest}  {destination.name}\n', encoding='utf-8')
    print(json.dumps({'file': str(destination), 'commit': commit, 'members': len(manifest['files']) + 1,
                      'sha256': digest}, ensure_ascii=False))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination', type=Path)
    parser.add_argument('--revision', default='HEAD')
    args = parser.parse_args()
    package(args.destination.resolve(), args.revision)
