"""Resolve nominal completion contacts to their published source index records."""

import csv
import hashlib
import io
import math

import numpy as np

from core.registry import ASSETS

from . import scientific_models
from .store import ROOT, Fault, safe_relative


LEDGER_ROLE = 'seismic_examples_yingmai_builder_inputs_open_completion_geometry_csv'


def completion_trace(store, model, net, identifier):
    if model.get('scientific_type') != 's04_field_prior':
        raise Fault(404, 'COMPLETION_TRACE', '该版本未登记完井原生索引证据')
    completion = next((row for row in net['completions'] if row['id'] == identifier), None)
    if not completion or not completion.get('pieces'):
        raise Fault(404, 'COMPLETION_TRACE', '完井段未登记源体素记录')

    asset = ASSETS[LEDGER_ROLE]
    ledger = safe_relative(ROOT, asset['path'])
    if not ledger.is_file():
        raise Fault(404, 'COMPLETION_TRACE', '该安装目录缺少完井源记录')
    selected = set(completion['pieces'])
    registered = ledger.read_bytes()
    ledger_sha256 = hashlib.sha256(registered).hexdigest()
    if len(registered) != asset['size_bytes'] or ledger_sha256 != asset['sha256']:
        raise Fault(409, 'COMPLETION_TRACE', '完井源记录与登记摘要不一致')
    stream = io.StringIO(registered.decode('utf-8-sig'), newline='')
    records = {int(row['piece']): row for row in csv.DictReader(stream) if int(row['piece']) in selected}
    mapping = scientific_models.artifact_path(store, model, 'source_mapping')
    with np.load(mapping, allow_pickle=False) as arrays:
        patches = arrays['geometry_patch']
        owners = arrays['owner']

    pieces = []
    edge = completion['md_in']
    for key in completion['pieces']:
        row = records.get(key)
        if not row:
            raise Fault(409, 'COMPLETION_TRACE', '完井证据编号与源记录不一致')
        try:
            patch = int(row['patch'])
            md_in, md_out = float(row['md_in']), float(row['md_out'])
            indices = [int(row[name]) for name in ('inline', 'crossline', 'k')]
            cavity_value = float(row['洞穴识别'])
        except (ValueError, KeyError) as error:
            raise Fault(409, 'COMPLETION_TRACE', '完井源记录缺少有效轴索引') from error
        if (row['well'] != completion['well'] or row['schedule_line'] != str(completion['schedule_line'])
                or not math.isclose(md_in, edge, rel_tol=0, abs_tol=1e-7) or md_out <= md_in
                or not 0 <= patch < len(patches) or patches[patch] != patch or owners[patch] != completion['node']):
            raise Fault(409, 'COMPLETION_TRACE', '完井段与源记录的井号、井深或归属不一致')
        pieces.append({'piece': key, 'indices': indices, 'patch': patch, 'md_in': md_in, 'md_out': md_out,
                       'coordinate_status': row['status'],
                       'cavity_sample': cavity_value if math.isfinite(cavity_value) else None})
        edge = md_out
    if not math.isclose(edge, completion['md_out'], rel_tol=0, abs_tol=1e-7):
        raise Fault(409, 'COMPLETION_TRACE', '完井段末端与源记录不一致')
    return {
        'model_id': model['id'], 'completion_id': identifier, 'well': completion['well'], 'node': completion['node'],
        'coordinate_status': completion['coordinate_status'], 'pieces': pieces,
        'mapping_sha256': model['artifact_bindings']['source_mapping']['sha256'],
        'ledger': ledger.name, 'ledger_sha256': ledger_sha256, 'ledger_asset_id': asset['asset_id'],
        'ledger_registered_sha256': asset['sha256'], 'model_coordinate_status': net['coordinate_status'],
    }
