"""Export original path geometry as VTK XML PolyData in native grid coordinates."""

import base64
import json
from struct import pack
from xml.etree import ElementTree as ET

import numpy as np

from .path_geometry import geometry_bundle, geometry_registration, network_geometry, patch_indices
from .path_results import path_result
from .store import Fault


VTK_MIME = 'application/vnd.vtk'
FAMILIES = {'path': 1, 'channel_voxel': 2, 'unassigned_cavity': 3, 'completion': 4,
            'network_node': 5, 'flow_edge': 6, 'exchange_edge': 7}
MEDIUM = {'C': 1, 'F': 2, 'Mv': 3, 'Mm': 4}
VTP_TYPES = {'Float64':'<f8','Int32':'<i4','UInt8':'u1'}
MAX_POINTS = 500000


def data_array(parent, value, kind, name=None, components=1, tuples=False):
    arr = np.ascontiguousarray(value, dtype=VTP_TYPES[kind])
    field = ET.SubElement(parent, 'DataArray', {'type':kind, 'format':'binary', 'NumberOfComponents':str(components)})
    if name:
        field.set('Name', name)
    if tuples:
        field.set('NumberOfTuples', str(arr.size // components))
    field.text = base64.b64encode(pack('<I', arr.nbytes) + arr.tobytes()).decode('ascii')


def encode_path_vtp(dataset, paths, support=None, network=None):
    point_blocks = []
    point_fields = {key: [] for key in ('ObjectFamily','PathIndex','VertexIndex','PatchId','NodeId','MediumCode')}
    vert_links, vert_families, vert_refs = [], [], []
    line_links, line_families, line_refs, line_offsets = [], [], [], []
    point_count = 0

    def add_points(indices, family, *, path_index=-1, vertex=-1, patch=-1, node=-1, medium=0, vertex_cell_ref=None):
        nonlocal point_count
        xyz = np.asarray(indices)
        n = len(xyz)
        if xyz.shape != (n, 3) or not np.isfinite(xyz).all():
            raise ValueError('导出坐标数组无效')
        if point_count + n > MAX_POINTS:
            raise Fault(413, 'PATH_VTP', '导出点数超出单文件范围，请缩小路径选择')
        point_blocks.append(xyz[:, [1, 0, 2]])
        for key, value in zip(point_fields, (FAMILIES[family], path_index, vertex, patch, node, medium)):
            point_fields[key].append(np.broadcast_to(value, (n,)))
        indexes = np.arange(point_count, point_count+n, dtype=np.int32)
        point_count += n
        if vertex_cell_ref is not None:
            vert_links.append(indexes)
            vert_families.append(np.full(n, FAMILIES[family], dtype=np.uint8))
            vert_refs.append(np.broadcast_to(vertex_cell_ref, (n,)))
        return indexes

    def add_line(indexes, family, reference):
        line_links.append(indexes)
        line_families.append(FAMILIES[family])
        line_refs.append(reference)
        line_offsets.append((line_offsets[-1] if line_offsets else 0)+len(indexes))

    path_keys = ('id','well_a','well_b','kind','length_nominal_m')
    path_meta = []
    contacts = {}
    for i, record in enumerate(paths):
        path_meta.append({key: record[key] for key in path_keys})
        indexes = add_points(record['indices'], 'path', path_index=i, vertex=np.arange(len(record['indices'])),
                             patch=record['patches'], node=record['nodes'], medium=[MEDIUM[m] for m in record['media']])
        add_line(indexes, 'path', i)
        for contact in record['completion_contacts']:
            contacts[contact['id']] = contact

    patches = support['patches'] if support else []
    for patch in patches:
        add_points(patch['indices'], 'channel_voxel', patch=patch['patch'], medium=MEDIUM[patch['medium']],
                   vertex_cell_ref=patch['patch'])
    background = support['background'] if support else ()
    if len(background):
        add_points(background[:, 1:], 'unassigned_cavity', patch=background[:, 0], medium=MEDIUM['C'],
                   vertex_cell_ref=background[:, 0])
    if contacts:
        add_points([row['indices'] for row in contacts.values()], 'completion', vertex_cell_ref=list(contacts))
    edge_names = []
    if network and network['nodes']:
        ids = [row['id'] for row in network['nodes']]
        native = add_points([row['indices'] for row in network['nodes']], 'network_node', node=ids,
                            patch=[row['patch'] for row in network['nodes']],
                            medium=[MEDIUM.get(row['medium'],0) for row in network['nodes']], vertex_cell_ref=ids)
        mapped = dict(zip(ids, native))
        for row in network['edges']:
            add_line([mapped[row['a']], mapped[row['b']]], f'{row["kind"]}_edge', len(edge_names))
            edge_names.append(row['id'])

    definition = {'schema_version':'4.0-r2-path-vtp.1','project_id':dataset['project_id'],'model_id':dataset['model_id'],
                  'coordinate_domain':'native_index','coordinate_status':dataset['coordinate_status'],
                  'axes':['XL','IL','k'],'units':['index']*3,'k_positive':'down','families':FAMILIES,
                  'medium_codes':MEDIUM,'paths':path_meta,'path_files':dataset['files'],
                  'mapping_sha256':dataset['mapping_sha256'],'completion_source':dataset['completion_source'],
                  'completion_contacts':list(contacts.values()),'geometry_source':support['source'] if support else None,
                  'patches':[{key:row[key] for key in ('patch','paths','medium')} | {'voxel_count':len(row['indices'])}
                             for row in patches],
                  'background_voxels':len(background),'network_edges':edge_names,
                  'sampling':'all_registered_points','length_nominal_m_reference':'archived_completion_path_summary'}
    root = ET.Element('VTKFile', {'type':'PolyData','version':'1.0','byte_order':'LittleEndian','header_type':'UInt32'})
    polydata = ET.SubElement(root, 'PolyData')
    field_data = ET.SubElement(polydata, 'FieldData')
    metadata = json.dumps(definition, ensure_ascii=False, allow_nan=False, separators=(',',':')).encode()
    data_array(field_data, np.frombuffer(metadata, dtype=np.uint8), 'UInt8', 'NODSIM_metadata_utf8', tuples=True)
    n_verts = sum(len(indexes) for indexes in vert_links)
    piece = ET.SubElement(polydata, 'Piece', {'NumberOfPoints':str(point_count),'NumberOfVerts':str(n_verts),
                            'NumberOfLines':str(len(line_links)),'NumberOfStrips':'0','NumberOfPolys':'0'})
    point_data = ET.SubElement(piece, 'PointData')
    for name, blocks in point_fields.items():
        data_array(point_data, np.concatenate(blocks), 'UInt8' if name in ('ObjectFamily','MediumCode') else 'Int32', name)
    cell_data = ET.SubElement(piece, 'CellData')
    data_array(cell_data,np.concatenate([*vert_families,line_families]),'UInt8','ObjectFamily')
    data_array(cell_data,np.concatenate([*vert_refs,line_refs]),'Int32','OriginalId')
    data_array(ET.SubElement(piece,'Points'),np.concatenate(point_blocks),'Float64',components=3)
    verts=ET.SubElement(piece,'Verts')
    data_array(verts,np.concatenate(vert_links) if n_verts else [],'Int32','connectivity')
    data_array(verts,np.arange(1,n_verts+1),'Int32','offsets')
    lines=ET.SubElement(piece,'Lines')
    data_array(lines,np.concatenate(line_links),'Int32','connectivity')
    data_array(lines,line_offsets,'Int32','offsets')
    return ET.tostring(root, encoding='utf-8', xml_declaration=True)


def export_paths(store, project, model_id, query):
    dataset = path_result(store, project, model_id)
    if not dataset['available']:
        raise Fault(404, 'PATH_VTP', dataset['message'])
    selected = set(filter(None, query.get('selection', '').split('|')))
    known = {row['id'] for row in dataset['paths']}
    if not selected <= known:
        raise Fault(422, 'PATH_VTP', '选中的路径不属于当前模型版本')
    paths = [row for row in dataset['paths'] if not selected or row['id'] in selected]
    channel = query.get('channel') == 'true'
    network_enabled = query.get('network') == 'true'
    background = query.get('background') == 'true'
    if background and not channel:
        raise Fault(422, 'PATH_VTP', '导出未归属洞穴需同时选择通道体素')
    try:
        support, network = None, None
        if channel or network_enabled:
            model = store.obj(model_id,'models',project)
            registered = geometry_registration(store, model, dataset)
            if registered is None:
                raise Fault(404, 'PATH_VTP', '当前版本未登记通道及网络几何')
            directory, manifest = registered
            if channel:
                with geometry_bundle(directory, manifest) as bundle:
                    patches = [{**row,'indices':patch_indices(bundle,row)} for row in manifest['patches']
                               if not selected or selected.intersection(row['paths'])]
                    cavity = bundle['unassigned_cavity'] if background else np.empty((0,4),dtype=np.int32)
                    if cavity.ndim != 2 or cavity.shape[1] != 4 or cavity.dtype.kind not in 'ui':
                        raise ValueError('未归属洞穴的坐标数组不符合登记')
                support = {'source':manifest['source'],'patches':patches,'background':cavity}
            if network_enabled:
                network = network_geometry(store, model, manifest)
        return encode_path_vtp(dataset, paths, support, network)
    except (OSError, KeyError, ValueError) as error:
        raise Fault(409, 'PATH_VTP', str(error)) from error
