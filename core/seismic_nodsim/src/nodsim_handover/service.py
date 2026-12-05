"""Flask jobs for administrator-provided NODSIM configurations."""
from pathlib import Path
import json
from datetime import datetime, timezone
import os
import re
import subprocess
import sys
from threading import Lock
from uuid import uuid4

from flask import Blueprint,Flask,jsonify,request,send_from_directory

JOB_ID=re.compile(r'^[a-f0-9]{32}$')
ARTIFACTS={'status.json','baseline_forward.json','baseline_forward.npz','forecast_summary.json',
           'history_audit.json','forecast_audit.json','responses.csv','per_well_error.csv',
           'posterior_network.json','posterior_point.npz','network_input.json','history_ensembles.npz'}


def create_blueprint(registry,runs_root,max_active=1):
    """Return a Blueprint exposing only programmatically registered case names."""
    if max_active<1:
        raise ValueError('max_active must be at least one')
    registry={str(name):Path(path).resolve(strict=True) for name,path in registry.items()}
    if any(not p.is_file() for p in registry.values()):
        raise ValueError('registry values must be individual configuration files')
    root=Path(runs_root).resolve()
    root.mkdir(exist_ok=True,parents=True)
    blueprint=Blueprint('seismic_nodsim',__name__)
    active={}
    lock=Lock()

    def find_job(identifier):
        if not JOB_ID.fullmatch(identifier):
            return None
        folder=root/identifier
        return folder if (folder/'job.json').is_file() else None

    def status(identifier,folder):
        result=json.loads((folder/'job.json').read_text(encoding='utf8'))
        execution=folder/'output/status.json'
        if execution.is_file():
            try:
                core=json.loads(execution.read_text(encoding='utf8'))
            except (OSError,json.JSONDecodeError):
                core={}
            result.update(status=core.get('status','running'),mode=core.get('mode'),reason=core.get('reason'))
        if identifier in active:
            code=active[identifier].poll()
            if code is not None:
                active.pop(identifier)
                result['exit_code']=code
        if 'exit_code' in result and result['status']=='running':
            result.update(status='failed' if result['exit_code'] else 'success')
        if identifier not in active and result['status']=='running':
            result['status']='unknown'
        if ((folder/'output/history_audit.json').is_file() and result['status']=='running'):
            result['stage']='history_done'
        return result

    @blueprint.get('/cases')
    def cases():
        return jsonify(cases=sorted(registry))

    @blueprint.post('/jobs')
    def start_job():
        selection=request.get_json(silent=True)
        if not isinstance(selection,dict) or set(selection)!={'case'} or not isinstance(selection['case'],str):
            return jsonify(error='Supply an object containing a registered case name'),400
        name=selection['case']
        if name not in registry:
            return jsonify(error='Unknown case'),404
        with lock:
            for previous in list(active):
                status(previous,root/previous)
            if len(active)>=max_active:
                return jsonify(error='Worker limit reached'),429
            identifier=uuid4().hex
            folder=root/identifier
            folder.mkdir(exist_ok=False)
            info=dict(job_id=identifier,case=name,created_utc=datetime.now(timezone.utc).isoformat(),status='running')
            (folder/'job.json').write_text(json.dumps(info),encoding='utf8')
            argv=[sys.executable,'-u','-m','nodsim_handover','run',str(registry[name]),'--output',str(folder/'output')]
            flags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0
            try:
                with (folder/'run.log').open('wb') as log:
                    active[identifier]=subprocess.Popen(argv,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,creationflags=flags,env={**os.environ,'PYTHONIOENCODING':'utf-8'})
            except OSError as error:
                info.update(status='failed',reason=str(error))
                (folder/'job.json').write_text(json.dumps(info),encoding='utf8')
                return jsonify(info),500
        return jsonify(info),202

    @blueprint.get('/jobs/<identifier>')
    def job(identifier):
        folder=find_job(identifier)
        if folder is None:
            return jsonify(error='Job not found'),404
        with lock:
            info=status(identifier,folder)
            if 'exit_code' in info:
                (folder/'job.json').write_text(json.dumps(info),encoding='utf8')
        return jsonify(info)

    @blueprint.get('/jobs/<identifier>/log')
    def log(identifier):
        folder=find_job(identifier)
        if folder is None:
            return jsonify(error='Job not found'),404
        path=folder/'run.log'
        if not path.is_file():
            return jsonify(text='')
        with path.open('rb') as stream:
            stream.seek(max(0,path.stat().st_size-65536))
            return jsonify(text=stream.read().decode('utf-8',errors='replace'))

    @blueprint.get('/jobs/<identifier>/files/<name>')
    def download(identifier,name):
        folder=find_job(identifier)
        if folder is None or name not in ARTIFACTS:
            return jsonify(error='Artifact not found'),404
        return send_from_directory(folder/'output',name,as_attachment=True)

    return blueprint


def create_app(registry,runs_root,max_active=1):
    app=Flask(__name__)
    app.register_blueprint(create_blueprint(registry,runs_root,max_active),url_prefix='/api/nodsim')
    return app
