"""Resolve uploaded source files and restart artifacts pinned by Supervisor."""

from core.io import JobIssue, read_json, sha256
from server.store import safe_relative


def bound_inputs(root, req):
    cfg=req['config']
    project=req['project_id']
    if req['engine_id'].endswith('rc_builder'):
        files={}
        for role, record in cfg['files'].items():
            ref=record['source_ref']
            if ref!=f'blobs/{project}/{record["sha256"]}':
                raise JobIssue('RC_INPUT','Invalid project asset source',3)
            path=safe_relative(root, ref)
            if not path.is_file() or path.stat().st_size!=record['size_bytes'] or sha256(path)!=record['sha256']:
                raise JobIssue('RC_INPUT',f'Project asset changed: {role}',3)
            files[role]=path
        return files
    source=cfg['source_job_id']
    folder=safe_relative(root/'runs',source+'/published')
    manifest_path=folder/'result_manifest.json'
    manifest=read_json(manifest_path)
    provenance=read_json(folder/'provenance.json')
    if (sha256(manifest_path)!=cfg['source_manifest_sha256'] or manifest['job_id']!=source
            or manifest['status']!='succeeded' or provenance['project_id']!=project):
        raise JobIssue('RC_RESTART','Source result differs from the submitted version',3)
    records={item['role']:item for item in manifest['artifacts']}
    files={}
    for role in ('solver_network','solver_axes','parameters_input','schedule_input'):
        item=records[role]
        path=safe_relative(folder,item['relative_path'])
        if not path.is_file() or sha256(path)!=item['sha256']:
            raise JobIssue('RC_RESTART',f'Restart input changed: {role}',3)
        files[role]=path
    path=safe_relative(root,cfg['restart_ref'])
    if not path.is_file() or sha256(path)!=cfg['restart_sha256']:
        raise JobIssue('RC_RESTART','Restart state changed',3)
    return {**files,'restart':path}
