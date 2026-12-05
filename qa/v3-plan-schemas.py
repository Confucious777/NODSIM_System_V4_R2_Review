"""Validate browser-exported planned contracts with isolated test data."""

import argparse
import json
from pathlib import Path

from jsonschema import Draft202012Validator


def example(schema):
    if 'enum' in schema:
        return schema['enum'][0]
    if schema['type'] in ('integer', 'number'):
        return schema.get('minimum', 0)
    if schema['type'] == 'array':
        return [example(schema['items'])] * schema.get('minItems', 1)
    return 'fixture-id'


def verify(contract):
    request = contract['requestSchema']
    result = contract['resultSchema']
    for schema in (request, result):
        Draft202012Validator.check_schema(schema)
    common = {
        'contract_version': '1.0', 'capability_id': contract['id'], 'project_id': 'fixture-project',
        'model_id': 'fixture-model',
    }
    reference = 'source_asset_ids' if 'source_asset_ids' in request['properties'] else 'source_job_ids'
    common[reference] = ['fixture-source']
    fields = request['properties']['parameters']['properties']
    parameters = {key: example(schema) for key, schema in fields.items()}
    Draft202012Validator(request).validate({**common, 'region_id': 'fixture-region', 'parameters': parameters})
    artifact = {
        'role': contract['supportedOutputs'][0], 'artifact_id': 'fixture-artifact', 'source_job_id': 'fixture-source',
        'model_id': 'fixture-model', 'variable': 'fixture-variable', 'sha256': 'a' * 64, 'unit': 'fixture-unit',
        'coordinate_status': 'unknown', 'volume_reference': 'not_applicable',
    }
    published = {**common, 'job_id': 'fixture-job', 'status': 'succeeded', 'artifacts': [artifact]}
    validator = Draft202012Validator(result)
    validator.validate(published)
    if validator.is_valid({**published, 'artifacts': [{**artifact, 'sha256': 'incorrect'}]}):
        raise AssertionError('SHA-256 validation not active')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('browser_output', type=Path)
    root = parser.parse_args().browser_output
    contracts = list(root.glob('*_contract.json'))
    if len(contracts) != 10:
        raise AssertionError('Expected ten scenario contracts')
    for file in contracts:
        verify(json.loads(file.read_text('utf-8-sig')))
    checks = {'tested_contracts': len(contracts), 'invalid_sha256_rejected': len(contracts),
              'fixture_scope': 'QA only', 'passed': True}
    (root / 'schema-verification.json').write_text(json.dumps(checks, indent=2), encoding='utf-8')
    print(checks)


if __name__ == '__main__':
    main()
