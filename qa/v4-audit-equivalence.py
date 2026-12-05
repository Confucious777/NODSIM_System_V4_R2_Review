"""Verify same-condition reduction records against the supplied archive and flux identities."""

import argparse
import csv
import hashlib
import io
import json
from math import isclose
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from urllib.request import build_opener, ProxyHandler
from zipfile import ZipFile

TABLE_FILES = {'comparison': 'results/同址单相对照.csv', 'schur': 'results/块内压力修正核验.csv'}
CASE = ('roi', 'block', 'axis', 'mode', 'exchange_trial_ratio', 'time_star')


def value(text):
    if text == '':
        return None
    try:
        return float(text)
    except ValueError:
        return text


def same(a, b):
    return isclose(a, b, rel_tol=1e-12, abs_tol=1e-12)


def flux_error(row):
    return abs(row['q_out_star'] - row['reference_q_out_star'])


def verify_balance(row):
    residual = abs(row['q_in_star'] - row['q_out_star'] - row['storage_rate_star'])
    assert same(residual, row['balance_abs']), (row, residual)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--base', default='http://127.0.0.1:8894')
    parser.add_argument('--source', type=Path, default=Path('F:/英买/英买_地震NODSIM_模型改进_20261202.zip'))
    args = parser.parse_args()
    endpoint = urlsplit(args.base)
    if endpoint.scheme != 'http' or endpoint.hostname != '127.0.0.1' or endpoint.path not in ('', '/'):
        parser.error('Use the local NODSIM instance')
    root = args.base.rstrip('/') + '/api/v1'
    client = build_opener(ProxyHandler({}))

    def get(resource):
        with client.open(root + resource, timeout=30) as response:
            return json.load(response)

    health = get('/health')
    assert Path(health['project_root']).resolve() == Path(__file__).resolve().parents[1]
    result = {'archive': str(args.source.resolve(strict=True)), 'tables': {}}
    tables = {}
    with args.source.open('rb') as stream:
        result['archive_sha256'] = hashlib.file_digest(stream, 'sha256').hexdigest()
    with ZipFile(args.source, metadata_encoding='utf-8') as archive:
        for name, expected in TABLE_FILES.items():
            (member,) = [item for item in archive.namelist() if item == expected or item.endswith('/'+expected)]
            binary = archive.read(member)
            reader = csv.DictReader(io.StringIO(binary.decode('utf-8-sig')))
            archived = [{key: value(text) for key, text in row.items()} for row in reader]
            params = urlencode({'project_id': 'yingmai', 'name': name, 'limit': 2000})
            published = get('/data/measurements?' + params)
            assert published['source'] == 'increment/'+expected
            assert reader.fieldnames == published['columns'] and archived == published['rows']
            assert published['total'] == len(archived) > 0
            tables[name] = archived
            result['tables'][name] = {'source': member, 'sha256': hashlib.sha256(binary).hexdigest(),
                                      'rows': len(archived), 'columns': reader.fieldnames}

    fine = {}
    comparison_errors = []
    absent_relative = 0
    for row in tables['comparison']:
        verify_balance(row)
        error = flux_error(row)
        assert same(row['absolute_q_error'], error)
        baseline = row['reference_q_out_star']
        if baseline > 1e-8:
            signed = 100*(row['q_out_star'] - baseline)/baseline
            assert same(row['relative_q_error_pct'], signed)
        else:
            assert row['relative_q_error_pct'] is None
            absent_relative += 1
        if row['model'] == 'voxel_reference':
            key = tuple(row[field] for field in CASE)
            assert key not in fine
            fine[key] = row['q_out_star']
        comparison_errors.append(error)
    for row in tables['comparison']:
        assert same(row['reference_q_out_star'], fine[tuple(row[field] for field in CASE)])

    field_gaps = []
    for row in tables['schur']:
        verify_balance(row)
        assert same(row['reference_q_out_star'], fine[tuple(row[field] for field in CASE)])
        assert same(row['absolute_q_error'], flux_error(row))
        assert row['n_active'] == row['n_interface'] + row['internal_eliminated']
        assert row['elapsed_all_steps_s'] > 0 and row['reference_all_steps_s'] > 0
        field_gaps.append(row['max_field_difference'])
    result.update({'matched_reference_conditions': len(fine), 'relative_error_missing': absent_relative,
                   'max_absolute_comparison_flux_error': max(comparison_errors),
                   'max_recorded_schur_field_difference': max(field_gaps), 'passed': True})
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    print(json.dumps({key: value for key, value in result.items() if key != 'tables'}, ensure_ascii=False))


if __name__ == '__main__':
    main()
