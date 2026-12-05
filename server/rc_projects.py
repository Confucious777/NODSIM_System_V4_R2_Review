"""RC job-bound mutable source intake, immutable scenarios and restart registration."""

import hashlib
import json
import os
import re
import shutil
from pathlib import Path
from tempfile import NamedTemporaryFile

from core.io import read_json, sha256
from .store import Fault, label, safe_relative

ROLES=('cavity','vug','fracture','fault','trajectory','completion')
CHECKPOINT_ROLES=('solver_network','solver_axes','parameters_input','schedule_input')
JOB_ID = re.compile(r'^job-[0-9a-f]{16}$')


def upload(store, project, role, name, size, stream):
    store.project(project,True)
    name=label(name)
    suffix=Path(name).suffix.lower()
    if role not in ROLES or name!=Path(name).name or (suffix not in (('.sgy','.segy') if role in ROLES[:4] else ('.csv',))):
        raise Fault(422,'RC_INPUT','请上传与所选属性、井轨迹或完井对应的 SEG-Y 或 CSV')
    if not 0<size<=(256 if role in ROLES[:4] else 4)*1024**2:
        raise Fault(413,'SIZE','该原始资料超出单文件上限')
    directory=safe_relative(store.base / 'blobs',project)
    directory.mkdir(parents=True,exist_ok=True)
    if shutil.disk_usage(directory).free<size+512*1024**2:
        raise Fault(507,'DISK','工作区空间不足')
    digest=hashlib.sha256()
    with NamedTemporaryFile(dir=directory,delete=False) as target:
        temp=Path(target.name)
        try:
            remaining=size
            while remaining:
                data=stream.read(min(remaining,1024**2))
                if not data:
                    raise Fault(422,'RC_INPUT','原始资料传输不完整')
                target.write(data)
                digest.update(data)
                remaining-=len(data)
        except BaseException:
            target.close()
            temp.unlink(missing_ok=True)
            raise
    pin=digest.hexdigest()
    target=directory/pin
    try:
        if target.is_file() and sha256(target)==pin:
            temp.unlink()
        else:
            os.replace(temp,target)
    finally:
        temp.unlink(missing_ok=True)
    with store.db() as db:
        oid=store._obj(db,project,'assets',name,{'role':'rc_'+role,'data_kind':'real_index',
          'unit':'m' if role in ('trajectory','completion') else '', 'status':'received','storage':'workspace',
          'source_ref':target.relative_to(store.base).as_posix(),'format':suffix[1:],'sha256':pin,'size_bytes':size})
    return store.obj(oid)


def project_settings(store, project):
    store.project(project,True)
    scope=project+'-rc-domain'
    model=project+'-rc-source'
    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        if not db.execute('SELECT 1 FROM objects WHERE id=?',(scope,)).fetchone():
            store._obj(db,project,'scopes','新区块 · 米制深度域',{'coordinate_domain':'nominal_m','data_kind':'real_index'},scope)
        if not db.execute('SELECT 1 FROM objects WHERE id=?',(model,)).fetchone():
            store._obj(db,project,'models','导入资料',{'data_kind':'real_index','internal_only':True,
                'stage':'index_only','version':0,'scope_id':scope,'dataset':'project_segy'},model)
    return model


def bind_inputs(store, project, body):
    refs=body.get('sources')
    if refs is None and isinstance(body.get('files'),dict):
        refs={role:record['id'] for role,record in body['files'].items()}
    if not all(key in body for key in ('crs','z0_m','dz_m','thresholds','nodes')):
        raise Fault(422,'RC_INPUT','请填写坐标、阈值及建网预算')
    if not isinstance(refs,dict) or set(refs)!=set(ROLES):
        raise Fault(422,'RC_INPUT','选择四个地震属性和两张井资料表')
    approved={}
    for role,oid in refs.items():
        obj=store.obj(oid,'assets',project)
        path=store.asset_path(obj)
        if obj['role']!='rc_'+role or not path.is_file() or path.stat().st_size!=obj['size_bytes']:
            raise Fault(422,'RC_INPUT','导入资料与所选属性类别不一致')
        approved[role]={k:obj[k] for k in ('id','source_ref','sha256','size_bytes')}
    if len({a['id'] for a in approved.values()})!=len(ROLES):
        raise Fault(422,'RC_INPUT','每个来源类别须明确登记')
    return {**{k:body[k] for k in ('crs','z0_m','dz_m','thresholds','nodes')},'files':approved}


def publish_network(store, db, job, request, folder, artifacts):
    from .scientific_models import network_counts

    network=read_json(folder / artifacts['network']['relative_path'])
    anchor=store.obj(job['model_id'],'models',job['project_id'])
    body={'scope_id':anchor['scope_id'],'dataset':'project_segy','coordinate_domain':'nominal_m','data_kind':'real_index',
          'stage':'static_candidate','parent_id':anchor['id'],'version':1,'scientific_type':'rc_network',
          'source_job_id':job['id'],'artifact_bindings':artifacts,'algorithm_version':request['engine_version'],
          'counts':network_counts(network),'coordinate_status':network['coordinate_status'],
          'parameter_status':network['parameter_status'],'units':network['units']}
    store._obj(db,job['project_id'],'models','新区块储渗网络 · '+job['id'][-6:],body)
    for record in request['config']['files'].values():
        asset=db.execute('SELECT body FROM objects WHERE id=? AND project_id=? AND category=?',
                         (record['id'],job['project_id'],'assets')).fetchone()
        metadata=json.loads(asset['body'])
        metadata['status']='validated'
        db.execute('UPDATE objects SET body=? WHERE id=?',(json.dumps(metadata,ensure_ascii=False),record['id']))


def restart_for_job(store, job, model):
    if job['status']!='succeeded' or job['project_id']!=model['project_id'] or not JOB_ID.fullmatch(job['id']):
        return None
    eligible=(job['engine_id']=='seismic_nodsim.tn_forward' and job['model_id']==model['id']
              or job['engine_id']=='seismic_nodsim.s03_history' and model.get('source_job_id')==job['id']
              and model.get('scientific_type')=='s03_posterior')
    if not eligible:
        return None
    folder=safe_relative(store.base/'runs',job['id']+'/published')
    manifest=read_json(folder/'result_manifest.json')
    roles={a['role']:a for a in manifest['artifacts']}
    if manifest.get('status')!='succeeded' or manifest.get('job_id')!=job['id'] or any(k not in roles for k in CHECKPOINT_ROLES):
        return None
    role='history_restart' if job['engine_id'].endswith('tn_forward') else 'posterior_restart'
    if role in roles:
        record=roles[role]
        restart=f'runs/{job["id"]}/published/{record["relative_path"]}'
        pin=record['sha256']
    else:
        fallback=safe_relative(store.base/'rc-checkpoints',job['id']+'.npz')
        if not fallback.is_file():
            return None
        restart=f'rc-checkpoints/{job["id"]}.npz'
        pin=sha256(fallback)
    return {'restart_ref':restart,'restart_sha256':pin,'source_job_id':job['id'],
            'source_manifest_sha256':sha256(folder/'result_manifest.json'), 'cutoff':manifest['metrics']['final_day']}


def restart_options(store, supervisor, project, model_id):
    model=store.obj(model_id,'models',project)
    result=[]
    for job in supervisor.jobs(project):
        entry=restart_for_job(store,job,model)
        if entry:
            result.append({'job_id':job['id'],'cutoff':entry['cutoff']})
    return result


def save_scenario(store, supervisor, project, body):
    from core.rc_forecast import prepare_plan
    from .scientific_models import load_model

    store.project(project,True)
    model=store.obj(body.get('model_id'),'models',project)
    source=restart_for_job(store,supervisor.get(body.get('source_job_id')),model)
    if not source:
        raise Fault(422,'RC_RESTART','所选模型与 Restart 不匹配')
    name=label(body.get('name'))
    plan={'name':name,'days':body.get('days'),'events':body.get('events',[])}
    if not isinstance(plan['events'],list) or len(plan['events'])>256:
        raise Fault(422,'RC_PLAN','最多登记 256 条井控事件')
    schedule=read_json(safe_relative(store.base/'runs',source['source_job_id']+'/published/schedule_input.json'))
    try:
        prepare_plan(schedule,plan,load_model(store,model)['wells'])
    except (ValueError,TypeError,KeyError) as error:
        raise Fault(422,'RC_PLAN',str(error)) from error
    parent_id=body.get('parent_id')
    version=1
    if parent_id:
        previous=store.obj(parent_id,'scenarios',project)
        if previous.get('model_id')!=model['id'] or not previous.get('restart_sha256'):
            raise Fault(422,'RC_PLAN','方案须归属同一模型')
        version=previous['version']+1
    with store.db() as db:
        oid=store._obj(db,project,'scenarios',name,{'model_id':model['id'],'parent_id':parent_id,'version':version,
                      'source_job_id':source['source_job_id'],'restart_sha256':source['restart_sha256'],'rc_plan':plan,
                      'data_kind':'synthetic' if model['data_kind']=='synthetic' else 'field'})
    return store.obj(oid)


def bind_plans(store, supervisor, model, body):
    ids=body.get('scenario_ids',[])
    if not isinstance(ids,list) or not 1<=len(ids)<=8 or len(set(ids))!=len(ids):
        raise Fault(422,'RC_PLAN','请选择一至八个不同方案')
    registry=[store.obj(i,'scenarios',model['project_id']) for i in ids]
    picked=registry[0]
    source=restart_for_job(store,supervisor.get(picked.get('source_job_id')),model)
    if not source or any(item.get('model_id')!=model['id'] or item.get('source_job_id')!=source['source_job_id']
                        or item.get('restart_sha256')!=source['restart_sha256'] for item in registry):
        raise Fault(422,'RC_RESTART','同批方案须绑定相同且有效的 Restart')
    if body.get('method') not in ('batch','bayes'):
        raise Fault(422,'RC_PLAN','请选择并行预测或贝叶斯优化')
    return {**source,'scenario_ids':ids,'plans':[p['rc_plan'] for p in registry],
            **{k:body[k] for k in ('method','workers','constraints','objective','variables','evaluations') if k in body}}
