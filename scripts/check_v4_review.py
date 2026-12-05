"""Verify source and delivered QA evidence in a NODSIM V4 R2 review archive."""

import argparse
import hashlib
import json
from pathlib import Path
import re
from struct import unpack
import zipfile

PREFIX = 'NODSIM_System_V4.0_R2/'
MANIFEST = '版本与证据清单.json'
EVIDENCE = 'evidence/v4-r2/'
SCENE_IDS = {f'{i:02}' for i in range(1, 55)}
ISSUE_IDS = {f'A{i:02}' for i in range(1, 21)}
VIEWPORTS = {
    'browser-54': (1600, 1000),
    'responsive/1366x768': (1366, 768),
    'responsive/1920x1080': (1920, 1080),
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def verify_review(package):
    with zipfile.ZipFile(package) as archive:
        all_members = [entry.filename for entry in archive.infolist() if not entry.is_dir()]
        require(len(all_members) == len(set(all_members)), 'Archive has repeated file entries')
        members = {name.removeprefix(PREFIX) for name in all_members if name.startswith(PREFIX)}
        require(len(members) == len(all_members), 'Archive contains files outside the project directory')

        def read(name):
            require(name in members, f'Missing archive member: {name}')
            return archive.read(PREFIX + name)

        def report(name):
            return json.loads(read(EVIDENCE + name))

        def check_image(name, size):
            data = read(EVIDENCE+name)
            valid_png = (len(data) >= 24 and data[:8] == b'\x89PNG\r\n\x1a\n' and
                         data[12:16] == b'IHDR' and unpack('>II', data[16:24]) == size)
            require(valid_png, f'Invalid screenshot or size: {name}')

        manifest = json.loads(read(MANIFEST))
        require(manifest.get('product') == 'NODSIM V4.0 R2', 'Unexpected review product')
        require(bool(manifest.get('acceptance')), 'Manifest acceptance state is missing')
        require(re.fullmatch(r'[0-9a-f]{40}', manifest.get('commit', '')), 'Manifest commit is invalid')
        entries = manifest['files']
        require(members == set(entries) | {MANIFEST}, 'Archive and digest manifest file lists differ')
        for name, metadata in entries.items():
            key = PREFIX+name
            require(archive.getinfo(key).file_size == metadata['bytes'], f'File size differs: {name}')
            with archive.open(key) as stream:
                digest = hashlib.file_digest(stream, 'sha256').hexdigest()
            require(digest == metadata['sha256'], f'File SHA-256 differs: {name}')

        scene_doc = read('docs/V4_R2_54场景阶段清单.md').decode('utf-8-sig')
        expected_scenes = re.findall(r'^\| (\d\d) \|', scene_doc, flags=re.MULTILINE)
        require(set(expected_scenes) == SCENE_IDS and len(expected_scenes) == len(SCENE_IDS),
                'The scene checklist must contain 54 distinct scenes')
        screenshots = set()
        viewports = []
        scene_index = '场景源码与实测接口索引.md' in members
        if scene_index:
            index = read('场景源码与实测接口索引.md').decode('utf-8-sig')
            indexed = re.findall(r'^\| (\d\d) ', index, flags=re.MULTILINE)
            require(set(indexed) == SCENE_IDS and len(indexed) == len(SCENE_IDS), 'Scene index requires all 54 routes')
        for directory, size in VIEWPORTS.items():
            browser = report(directory+'/browser-report.json')
            require((browser['viewport']['width'], browser['viewport']['height']) == size, f'Wrong viewport: {directory}')
            if scene_index:
                binding = browser.get('sourceBinding') or {}
                tracked = {'web/app.js', 'web/v3-workbench.js', 'web/v3-catalog.js', 'web/v3.css'}
                hashes = binding.get('files', {})
                require(binding.get('revision') == manifest['commit'] and set(hashes) == tracked,
                        f'Source revision binding differs: {directory}')
                require(all(hashes[name] == hashlib.sha256(read(name).replace(b'\r\n', b'\n')).hexdigest()
                            for name in tracked),
                        f'Served source file does not match the archive: {directory}')
            frames = browser['records']
            require(not browser['incidents'] and len(frames) == len(SCENE_IDS), f'Incomplete browser report: {directory}')
            require({row['id'] for row in frames} == SCENE_IDS, f'Missing or repeated browser routes: {directory}')
            reviewed_requests = 0
            for row in frames:
                require(row['route'] in (f"#v3/{row['id']}", f"#v4/{row['id']}"), f'Route differs: {row["id"]}')
                require(not row['error'] and not row['overflow'], f'Browser report records an error: {row["route"]}')
                for request in row.get('requests', []):
                    require(request['path'].startswith('/api/v1/') and '?' not in request['path'],
                            f'Invalid source request in report: {row["route"]}')
                    reviewed_requests += 1
                if directory == 'browser-54':
                    name = row['file']
                    require(name and name not in screenshots, f'Missing or repeated screenshot: {row["route"]}')
                    check_image(directory+'/'+name, size)
                    screenshots.add(name)
            viewports.append({'size': list(size), 'scenes': len(frames), 'recorded_api_requests': reviewed_requests})

        paths = report('path-workbench/path-workbench-report.json')
        require(paths['passed'] and not paths['issues'] and len(paths['screenshots']) >= 12,
                'Path workbench report has failed checks or missing screenshots')
        routes = set()
        path_images = set()
        for item in paths['screenshots']:
            require(item['file'] not in path_images, 'Repeated path workbench screenshot')
            check_image('path-workbench/'+item['file'], VIEWPORTS['browser-54'])
            path_images.add(item['file'])
            routes.add(item['route'])
        require(routes == {f'#v4/{i}' for i in range(49, 55)}, 'Path screenshots do not cover the six scenes')

        issue_doc = read('docs/V4_R2_整改索引.md').decode('utf-8-sig')
        issue_refs = []
        for line in issue_doc.splitlines():
            if not re.match(r'^\| A\d\d \|', line):
                continue
            issue, _, codes, reports = [part.strip() for part in line.strip('|').split('|')]
            source_names = re.findall(r'`([^`]+)`', codes)
            evidence_names = re.findall(r'`([^`]+)`', reports)
            require(source_names and evidence_names, f'Incomplete trace for {issue}')
            for name in source_names:
                require(name in members, f'Missing source for {issue}: {name}')
            for name in evidence_names:
                relative = EVIDENCE+name
                require(relative in members or any(entry.startswith(relative+'/') for entry in members),
                        f'Missing evidence for {issue}: {name}')
            issue_refs.append({'id': issue, 'source_files': len(source_names), 'evidence_refs': len(evidence_names)})
        require({row['id'] for row in issue_refs} == ISSUE_IDS and len(issue_refs) == len(ISSUE_IDS),
                'The issue index must contain 20 distinct issues')

        properties = None
        if EVIDENCE+'property-provenance/property-provenance-browser.json' in members:
            properties = report('property-provenance/property-provenance-browser.json')
            checks = properties['checks']
            reviewed = [row for row in checks if row['scene'] == '#v4/06']
            groups = {(row['keyword'], row['region']) for row in reviewed}
            expected = {('PVDO', None), ('PVDG', None)} | {
                (key, str(index)) for key in ('SWOF', 'SGOF') for index in range(1, 25)
            }
            require(properties['passed'] and not properties['issues'] and len(reviewed) == 50 and groups == expected,
                    'Property source review has incomplete table coverage')
            require(sum(row['rows'] for row in reviewed) == 725 and len(checks) == 51,
                    'Property source review has incomplete record coverage')
            require(any(row['scene'] == '#v4/26' and row['keyword'] == 'SGOF' and row['region'] == '24' for row in checks),
                    'Property source review lacks the cross-scene check')
            check_image('property-provenance/26_登记相渗原值.png', VIEWPORTS['browser-54'])

        units = None
        if EVIDENCE+'unit-ownership-audit.json' in members:
            units = report('unit-ownership-audit.json')
            rois = {'central', 'fault_track', 'cave_peak'}
            expected_models = {f'{roi}__{resolution}' for roi in rois for resolution in ('baseline', 'block16')}
            require(units['passed'] and set(units['models']) == expected_models and set(units['mapping']) == rois,
                    'Archived ownership evidence is missing a source model')
            require(all(entry['class_disagreements'] == 0 and entry['matrix_api_state'] == 'blocked_data'
                        and entry['physical_status'] == 'index_only' for entry in units['mapping'].values()),
                    'Archived ownership states differ from the field archive')
            browser = report('archived-units/archived-units.json')
            require(browser['passed'] and not browser['issues'] and browser['checks']['14']['restored'],
                    'Archived ownership browser check failed')
            for name in ('14_ownership.png', '14_source_map.png', '14_matrix_state.png'):
                check_image('archived-units/'+name, VIEWPORTS['browser-54'])

        iterations = None
        if EVIDENCE+'history-iterations/source-audit.json' in members:
            iterations = report('history-iterations/source-audit.json')
            browser = report('history-iterations/browser-report.json')
            indicators = {'oil_rate', 'water_rate', 'gas_rate', 'water_cut'}
            require(iterations['passed'] and browser['passed'] and not browser['issues']
                    and iterations['task'] == browser['task'] and iterations['scope'] == browser['scope'] == 'synthetic',
                    'History iteration audit and browser evidence do not correspond')
            require(set(row['variable'] for row in iterations['window_checks']) == indicators
                    and set(row['variable'] for row in browser['checks']) == indicators,
                    'History iteration evidence is missing an indicator')
            check_image('history-iterations/35_迭代分位.png', VIEWPORTS['browser-54'])

        throughput = None
        if EVIDENCE+'edge-throughput-audit.json' in members:
            throughput = report('edge-throughput-audit.json')
            browser = report('regression/v3-published-diagnostics/published-diagnostics.json')
            scenario = browser['checks']['37']
            require(throughput['passed'] and browser['passed'] and scenario['job'] == throughput['task']
                    and scenario['model'] == throughput['model'] and scenario['rows'] == throughput['edge_axis'],
                    'Archived phase throughput and browser report do not correspond')
            require(scenario['filtered']['csvVerified'] and scenario['filtered']['emptyVerified']
                    and scenario['pathTrace']['paths'], 'Phase throughput filter, export or path trace was not checked')
            check_image('regression/v3-published-diagnostics/37_exchange_water.png', VIEWPORTS['browser-54'])

        inventory = None
        if EVIDENCE+'oil-inventory-audit.json' in members:
            inventory = report('oil-inventory-audit.json')
            browser = report('regression/v3-oil-inventory/oil-inventory.json')
            cases = browser['checks']
            require(inventory['passed'] and browser['passed'] and not browser['issues']
                    and cases['data']['job'] == inventory['task'] and cases['data']['model'] == inventory['model'],
                    'Archived oil inventory and browser report do not correspond')
            require(cases['globalScale']['stableAcrossSteps'] and cases['globalScale']['range'] == inventory['global_ranges']['oil_component_sm3']
                    and cases['validation']['missingNotZero'] and cases['validation']['negativeRejected']
                    and cases['browser']['csvVerified'], 'Oil inventory scale, export or validation evidence is incomplete')
            check_image('regression/v3-oil-inventory/40_final_inventory.png', VIEWPORTS['browser-54'])
            check_image('regression/v3-oil-inventory/40_saturation_filter.png', VIEWPORTS['browser-54'])

        field_forecasts = None
        if EVIDENCE+'field-scenarios/source-audit.json' in members:
            field_forecasts = report('field-scenarios/source-audit.json')
            browser = report('field-scenarios/browser-report.json')
            require(field_forecasts['passed'] and browser['passed'] and len(field_forecasts['plans']) == 3
                    and field_forecasts['model'] == browser['model'] and field_forecasts['job'] == browser['job']
                    and field_forecasts['cutoff'] == browser['checks']['timeline']['cutoff'],
                    'Archived engineering forecasts and browser evidence do not correspond')
            require(browser['checks']['timeline']['from'] == 0 and browser['checks']['zeroInjection']['allMissing'],
                    'Forecast timeline or missing injection metric was not checked')
            check_image('field-scenarios/43_field_water_cut.png', VIEWPORTS['browser-54'])

        artifact_library = None
        if EVIDENCE+'regression/v3-artifact-library/45_metadata.json' in members:
            artifact_library = report('regression/v3-artifact-library/artifact-library.json')
            selected = report('regression/v3-artifact-library/45_metadata.json')
            checks = artifact_library['checks']
            require(artifact_library['passed'] and not artifact_library['issues']
                    and selected['id'] == checks['download']['artifact']
                    and selected['sha256'] == checks['download']['sha256']
                    and selected['size_bytes'] == checks['download']['bytes'],
                    'Artifact download and registration metadata do not correspond')
            require(checks['metadata']['restored'] and checks['metadata']['linkedJob']
                    and checks['binaryDownload']['bytes'] > 128*1024,
                    'Artifact selection recovery, source job link or large download was not checked')
            check_image('regression/v3-artifact-library/45_exports.png', VIEWPORTS['browser-54'])

        fit_matrix = None
        if EVIDENCE+'history-quality/33_fit-matrix.csv' in members:
            fit_matrix = report('history-quality/specialized-report.json')
            checked = fit_matrix['checks']['liquid']
            require(fit_matrix['passed'] and not fit_matrix['issues'] and checked['paired'] and checked['traceCsv']
                    and checked['gasAvailable'] and checked['rows'] > 0,
                    'History matrix did not establish the reported liquid-rate and source checks')
            require(checked['columns'] == [checked['well']+' · '+name for name in ('日产液','日产油','日产水')],
                    'Default history matrix indicator layout differs')
            check_image('history-quality/33_fit.png', VIEWPORTS['browser-54'])

        topology_edits = None
        if EVIDENCE+'topology-edits/browser-report.json' in members:
            topology_edits = report('topology-edits/browser-report.json')
            cases = topology_edits['checks']
            require(topology_edits['passed'] and not topology_edits['issues'] and cases['merge']['undoRedo']
                    and cases['split']['originalIntact'] and cases['split']['resultTabs']
                    and cases['split']['parent'] == cases['merge']['version']
                    and sum(cases['split']['branches']) == cases['merge']['voxels'] and cases['edge']['approvalRequired'],
                    'Topology edit evidence does not establish immutable versions and ownership conservation')
            for name in ('17_合并预览.png', '17_拆分预览.png', '17_拆分版本.png'):
                check_image('topology-edits/'+name, VIEWPORTS['browser-54'])

        partitions = None
        if EVIDENCE+'well-spatial/20_component_members.csv' in members:
            partitions = report('well-spatial/well-spatial.json')
            record = partitions['checks']['partition']
            require(partitions['passed'] and not partitions['issues'] and record['paginationVerified']
                    and record['fullCsvVerified'] and record['cleared'] and record['latePageIgnored'],
                    'Partition member paging, export or selection behavior was not verified')
            check_image('well-spatial/20_components.png', VIEWPORTS['browser-54'])

        ownership_mapping = None
        if EVIDENCE+'regression/v3-ownership-mapping/ownership-mapping.json' in members:
            ownership_mapping = report('regression/v3-ownership-mapping/ownership-mapping.json')
            original = report('unit-ownership-audit.json')['comparison_csv']
            require(ownership_mapping['passed'] and not ownership_mapping['issues'],
                    'Comparison ownership browser report contains failures')
            for roi, key in [('central','central'), ('cave_peak','cave'), ('fault_track','fault_track')]:
                case = ownership_mapping['checks'][key]
                require(case['countsChecked'] and case['csvRows'] == original[roi]['rows']
                        and original[roi]['matches_original_labels'], 'Comparison ownership proof differs for '+roi)
            check_image('regression/v3-ownership-mapping/21_fault_track.png', VIEWPORTS['browser-54'])

        evidence_edge = None
        if EVIDENCE+'evidence-linkage/47_edge_evidence.json' in members:
            evidence_edge = report('evidence-linkage/evidence-linkage.json')
            record = evidence_edge['checks']['edge']
            exported = report('evidence-linkage/47_edge_evidence.json')
            require(evidence_edge['passed'] and not evidence_edge['issues'] and record['model'] == exported['model']
                    and record['edgeId'] == exported['contact']['id'] and record['face'] == exported['face']['id']
                    and record['returnedNode'] == evidence_edge['checks']['networkPick']['active'],
                    'Network edge evidence or node return does not match the test report')
            check_image('evidence-linkage/47_edge_contact.png', VIEWPORTS['browser-54'])

        initial_state = None
        if EVIDENCE+'regression/v3-model-parameters/27_initial_state.csv' in members:
            initial_state = report('regression/v3-model-parameters/model-parameters.json')
            record = initial_state['checks']['state']
            audited = report('oil-inventory-audit.json')['initial_state_csv']
            require(initial_state['passed'] and not initial_state['issues'] and record['step'] == 0
                    and record['boundToPublishedArrays'] and record['mismatchedNetworkRejected']
                    and audited['matches_published_arrays'] and audited['rows'] == record['rows'],
                    'Initial-state provenance or CSV did not match the published task')
            check_image('regression/v3-model-parameters/27_initial_state.png', VIEWPORTS['browser-54'])

        engineering_schedule = None
        if EVIDENCE+'engineering-schedule/browser-report.json' in members:
            engineering_schedule = report('engineering-schedule/browser-report.json')
            record = engineering_schedule['checks']
            require(engineering_schedule['passed'] and not engineering_schedule['issues'] and record['validExport']
                    and record['filteredRows'] > 100 and record['adoptedChartRows'] > 0 and record['invalidRangeRejected'],
                    'Engineering schedule browser evidence is incomplete')
            check_image('engineering-schedule/28_field_controls.png', VIEWPORTS['browser-54'])

        task_selection = None
        if EVIDENCE+'task-selection/browser-report.json' in members:
            task_selection = report('task-selection/browser-report.json')
            record = task_selection['checks']
            require(task_selection['passed'] and not task_selection['issues'] and record['reloaded']
                    and record['partitionedByProject'] and record['events'] > 0 and record['sourceTaskOpened'],
                    'Task selection and project scope were not verified after refresh')
            check_image('task-selection/44_restored_task.png', VIEWPORTS['browser-54'])

        path_representation = None
        if EVIDENCE+'path-representation/browser-report.json' in members:
            path_representation = report('path-representation/browser-report.json')
            require(path_representation['passed'] and not path_representation['issues']
                    and path_representation['invalidRepresentationRejected'], 'Path representation evidence is incomplete')
            cases = path_representation['checks']
            require(cases['49']['representation'] == 'both' and cases['49']['actualBytes'] == cases['49']['fullBytes'],
                    'Combined path geometry proof differs')
            for scene, kind in [('50', 'projection'), ('54', 'spatial')]:
                case = cases[scene]
                require(case['representation'] == kind and case['actualBytes'] < case['fullBytes'],
                        'Path view did not reduce its response to the selected representation')

        runtime_lock = None
        if EVIDENCE+'runtime-lock-audit.json' in members:
            runtime_lock = report('runtime-lock-audit.json')
            lines = read('requirements.lock.txt').decode('utf-8-sig').splitlines()
            pins = {name: version for name, version in (line.strip().split('==') for line in lines if line.strip())}
            require(runtime_lock['passed'] and runtime_lock['pip_check']
                    and runtime_lock['isolated_environment'] == '.venv' and runtime_lock['pins'] == pins
                    and runtime_lock['requirements_sha256'] == entries['requirements.lock.txt']['sha256'],
                    'Python dependency verification differs from the delivered lock file')

        input_review = None
        if EVIDENCE+'input-package-review.json' in members:
            input_review = report('input-package-review.json')
            reviewed = input_review['remediation']
            require(reviewed['verified_against_extracted_copy'] and len(reviewed['reviewed_members']) == 5,
                    'Remediation package receipt is incomplete')

        result = {
            'product': manifest['product'], 'commit': manifest['commit'], 'acceptance': manifest['acceptance'],
            'verified_file_digests': len(entries), 'scene_screenshots': len(screenshots),
            'path_workbench_screenshots': len(path_images), 'viewports': viewports, 'issue_refs': issue_refs,
            'input_package_review': bool(input_review), 'property_source_review': bool(properties),
            'unit_ownership_review': bool(units), 'history_iteration_review': bool(iterations),
            'edge_throughput_review': bool(throughput), 'oil_inventory_review': bool(inventory),
            'field_forecast_review': bool(field_forecasts), 'artifact_library_review': bool(artifact_library),
            'history_fit_matrix_review': bool(fit_matrix), 'topology_edit_review': bool(topology_edits),
            'partition_member_review': bool(partitions), 'ownership_mapping_review': bool(ownership_mapping),
            'evidence_edge_review': bool(evidence_edge), 'initial_state_review': bool(initial_state),
            'engineering_schedule_review': bool(engineering_schedule), 'task_selection_review': bool(task_selection),
            'scene_source_index_review': scene_index, 'path_representation_review': bool(path_representation),
            'runtime_lock_review': bool(runtime_lock), 'passed': True,
        }
    with package.open('rb') as stream:
        result['package_sha256'] = hashlib.file_digest(stream, 'sha256').hexdigest()
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('package', type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    result = verify_review(args.package.resolve(strict=True))
    data = json.dumps(result, ensure_ascii=False, indent=2)+'\n'
    if args.output:
        args.output.write_text(data, encoding='utf-8')
    print(json.dumps({key: value for key, value in result.items() if key != 'issue_refs'}, ensure_ascii=False))


if __name__ == '__main__':
    main()
