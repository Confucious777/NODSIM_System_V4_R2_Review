import assert from 'node:assert/strict';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { execFile } from 'node:child_process';
import { promisify } from 'node:util';
import { createHash } from 'node:crypto';
import { mkdir, writeFile } from 'node:fs/promises';
import { api, base, openBrowser, saveJSON } from './browser.mjs';
import { byId } from '../web/v3-catalog.js';

const root = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const workspace = path.join(root,'evidence','v4-r2','qa-workspace');
assert.equal(base,'http://127.0.0.1:8895');
const health = () => api('/api/v1/health');
const original = await health();
assert.equal(path.resolve(original.workspace),workspace);
assert.equal(path.resolve(original.project_root),root);
const output = process.argv[2] || 'evidence/v4-r2/project-transfer';
await mkdir(output,{recursive:true});
const runtime = path.join(root,'runtime','python.exe');
const execute = promisify(execFile);
const python = (...args) => execute(runtime,['-B','-X','utf8',...args],{cwd:root,timeout:50000,windowsHide:true});
const control = (...args) => python(path.join(root,'scripts','control.py'),...args,'--workspace',workspace);
const snapshotWork = String.raw`
import hashlib,json,sqlite3,sys
from pathlib import Path
root=Path(sys.argv[1]).resolve(strict=True)
with sqlite3.connect((root/'platform.sqlite3').as_uri()+'?mode=ro', uri=True) as db:
    records={}
    for table in ('projects','objects','jobs','events','artifacts'):
        data=db.execute('SELECT * FROM '+table+' ORDER BY rowid').fetchall()
        records[table]={'rows':len(data),'sha256':hashlib.sha256(json.dumps(data).encode()).hexdigest()}
    folders=sorted(str(p.relative_to(root)) for p in root.glob('.project-import-*'))
    blobs={}
    for directory in ('blobs','runs'):
        files=[]
        for p in sorted((root/directory).rglob('*')):
            digest=None
            if p.is_file():
                with p.open('rb') as stream:
                    digest=hashlib.file_digest(stream,'sha256').hexdigest()
            files.append((str(p.relative_to(root)),digest))
        blobs[directory]={'paths':len(files),'sha256':hashlib.sha256(json.dumps(files).encode()).hexdigest()}
print(json.dumps({'registry':records,'file_tree':blobs,'staging':folders}))
`;
const corruptExport = String.raw`
import json,sys,zipfile
source,target=sys.argv[1:3]
with zipfile.ZipFile(source) as source,zipfile.ZipFile(target,'w',zipfile.ZIP_DEFLATED) as result:
    for name in source.namelist():
        data=source.read(name)
        if name=='registry.json':
            value=json.loads(data)
            value['configs'][0]['model_id']='nonexistent-model-record'
            data=json.dumps(value,ensure_ascii=False).encode()
        result.writestr(name,data)
`;
const fingerprint = async () => JSON.parse((await python('-c',snapshotWork,workspace)).stdout);
const report = {base,checks:{},issues:[]};
const ref = route => `/api/v1${route}`;
const get = route => api(ref(route));
const exported = (project) => `${base}${ref(`/projects/${project}/export`)}`;
const dataSnapshot = async project => {
  const routes=['','/scopes','/models','/assets','/configs','/results'];
  const response=await Promise.all(routes.map(suffix=>get(`/projects/${project}${suffix}`)));
  return response.map(({request_id,...data})=>data);
};
async function post(route,body) {
  const res=await fetch(`${base}${ref(route)}`,{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify(body),signal:AbortSignal.timeout(15000)});
  assert.ok(res.ok,await res.clone().text());
  return res.json();
}
const assertIdle = async () => {
  const jobs=(await get('/jobs')).items;
  assert.ok(!jobs.some(job=>['queued','running','validating','cancel_requested'].includes(job.status)));
};
function noImportsInStaging(status) { assert.deepEqual(status.staging,[]); }
const content='well,md,x,y,z\r\nQA-1,0,1,2,3\r\nQA-1,10,2,3,4\r\n';
const {browser}=await openBrowser();
const submit = name => ({name,exact:true});
let origin, seedAsset, standard, malformed;
try {
  await assertIdle();
  const created=await post('/projects',{name:`V4 R2 转移验收 ${new Date().toISOString()}`,import_from:'yingmai'});
  origin=created.id;
  seedAsset=await post(`/projects/${origin}/assets`,{name:'QA井轨迹.csv',role:'trajectory',unit:'m',content});
  const scope=await post(`/projects/${origin}/scopes`,{name:'QA 派生研究区',parent_id:`${origin}-domain`,mask_asset_id:seedAsset.id});
  const model=await post(`/projects/${origin}/models`,{name:'QA 派生模型',parent_id:`${origin}-static`,scope_id:scope.id});
  const config=await post(`/projects/${origin}/configs`,{name:'QA 独立配置',model_id:model.id,scope_id:scope.id,
    parameters:{asset_ids:[seedAsset.id],thresholds:[0,0.125]}});
  const response=await fetch(exported(origin));
  assert.ok(response.ok);
  const contents=Buffer.from(await response.arrayBuffer());
  standard=path.join(output,'source-qa-export.zip');
  malformed=path.join(output,'invalid-qa-reference.zip');
  await writeFile(standard,contents);
  await python('-c',corruptExport,standard,malformed);
  const source=await dataSnapshot(origin);
  const seedHash=createHash('sha256').update(content).digest('hex');
  assert.equal(seedAsset.sha256,seedHash);
  const page=await browser.newPage({viewport:{width:1600,height:1000}});
  const second=await browser.newPage({viewport:{width:1600,height:1000}});
  for(const instance of [page,second]) {
    instance.setDefaultTimeout(11000);
    instance.on('pageerror',error=>report.issues.push(error.message));
    await instance.goto(`${base}/?project_id=${origin}#v4/01`);
    const login=instance.getByRole('button',{name:/登\s*录/});
    if(await login.isVisible())await login.click();
    await instance.getByRole('button',submit('导入项目 ZIP')).waitFor();
  }
  const projectControl = instance => instance.getByLabel('当前项目',{exact:true});
  const modelControl = instance => instance.getByLabel('当前模型版本',{exact:true});
  const importer = instance => instance.getByRole('dialog',{name:'导入项目 ZIP',exact:true});
  const routeMatch = address => new URL(address).pathname===ref('/projects/import');
  const waitProject = (instance,id) => instance.waitForFunction(id=>
    document.querySelector('select[aria-label="当前项目"]')?.value===id,id);
  const prepare = async (instance,file) => {
    await instance.getByRole('button',submit('导入项目 ZIP')).click();
    await importer(instance).getByLabel('选择已导出的项目包',{exact:true}).setInputFiles(file);
  };
  const send = instance => importer(instance).getByRole('button',submit('导入并打开')).click();
  await modelControl(page).selectOption(model.id);
  await page.waitForFunction(id=>document.querySelector('select[aria-label="当前模型版本"]')?.value===id,model.id);
  const old=await fingerprint();
  noImportsInStaging(old);
  await prepare(page,malformed);
  const bad=page.waitForResponse(item=>routeMatch(item.url())&&item.request().method()==='POST');
  await send(page);
  const rejected=await bad;
  assert.equal(rejected.status(),422);
  const error=importer(page).locator('.errslot').getByText(/项目包|引用/);
  await error.waitFor();
  const rejectionMessage=await error.innerText();
  assert.equal(await projectControl(page).inputValue(),origin);
  assert.equal(await modelControl(page).inputValue(),model.id);
  assert.deepEqual(await fingerprint(),old);
  await page.screenshot({path:path.join(output,'01_failed_import_retains_project.png')});
  await importer(page).getByRole('button',submit('取消')).click();
  report.checks.rejected={status:422,message:rejectionMessage,project:origin,model:model.id,
    unchangedCatalogHashes:old.registry,unchangedWorkspaceTrees:old.file_tree,noStaging:true};

  await Promise.all([prepare(page,standard),prepare(second,standard)]);
  const pending=[page,second].map(instance=>instance.waitForResponse(item=>routeMatch(item.url())&&item.request().method()==='POST'));
  await Promise.all([send(page),send(second)]);
  assert.ok((await Promise.all(pending)).every(response=>response.ok()));
  const copies=await Promise.all([page,second].map(async instance=>{
    await instance.waitForFunction(id=>{
      const picker=document.querySelector('select[aria-label="当前项目"]');
      return picker?.value&&picker.value!==id;
    },origin);
    return projectControl(instance).inputValue();
  }));
  assert.equal(new Set([origin,...copies]).size,3);
  async function checkCopy(id) {
    const [copy,scopes,models,assets,configs]=await dataSnapshot(id);
    assert.equal(copy.name,created.name);
    const uploaded=assets.items.find(item=>item.name===seedAsset.name);
    const importedScope=scopes.items.find(item=>item.name===scope.name);
    const importedModel=models.items.find(item=>item.name===model.name);
    const importedConfig=configs.items.find(item=>item.name===config.name);
    assert.ok(uploaded&&importedScope&&importedModel&&importedConfig);
    assert.notEqual(uploaded.id,seedAsset.id);
    assert.equal(uploaded.sha256,seedHash);
    assert.equal(importedScope.mask_asset_id,uploaded.id);
    assert.equal(importedModel.scope_id,importedScope.id);
    assert.equal(importedConfig.model_id,importedModel.id);
    assert.deepEqual(importedConfig.parameters.asset_ids,[uploaded.id]);
    const raw=await fetch(`${base}${ref(`/assets/${uploaded.id}/download`)}`);
    assert.ok(raw.ok);
    assert.equal(createHash('sha256').update(Buffer.from(await raw.arrayBuffer())).digest('hex'),seedHash);
    return {project:id,asset:uploaded.id,scope:importedScope.id,model:importedModel.id,configuration:importedConfig.id};
  }
  const imported=await Promise.all(copies.map(checkCopy));
  for(const key of ['asset','scope','model','configuration'])assert.notEqual(imported[0][key],imported[1][key]);
  assert.deepEqual(await dataSnapshot(origin),source);
  noImportsInStaging(await fingerprint());
  report.checks.concurrent={copies:imported,assetSha256:seedHash,sourceDataPreserved:true};

  await projectControl(page).selectOption(origin);
  await waitProject(page,origin);
  await prepare(page,standard);
  let release, notify;
  const gate=new Promise(resolve=>{release=resolve;});
  const committed=new Promise(resolve=>{notify=resolve;});
  const delayedRoute=async route=>{
    const upstream=await route.fetch();
    const imported=await upstream.json();
    notify({ok:upstream.ok(),id:imported.id});
    await gate;
    await route.fulfill({response:upstream});
  };
  await page.route(routeMatch,delayedRoute);
  try {
    const received=page.waitForResponse(item=>routeMatch(item.url())&&item.request().method()==='POST');
    await send(page);
    const late=await Promise.race([committed,new Promise((_,reject)=>setTimeout(()=>reject(Error('Late import timed out')),12000))]);
    assert.ok(late.ok&&late.id);
    await importer(page).getByRole('button',submit('取消')).click();
    await page.evaluate(()=>{location.hash='#v4/02';});
    await page.locator('#page-title').getByText(byId['02'].title,{exact:true}).waitFor();
    release();
    const finished=await received;
    assert.ok(finished.ok());
    await page.getByText('项目包已导入，可刷新项目列表后打开。',{exact:true}).waitFor();
    assert.equal(await projectControl(page).inputValue(),origin);
    const saved=await checkCopy(late.id);
    await page.getByRole('button',submit('刷新')).click();
    await projectControl(page).locator(`option[value="${saved.project}"]`).waitFor({state:'attached'});
    assert.equal(await projectControl(page).inputValue(),origin);
    report.checks.late={saved,projectWhileWaiting:origin,navigationPreserved:true};
  } finally {release();await page.unroute(routeMatch,delayedRoute);}

  const deferredNotice='项目包已导入，可刷新项目列表后打开。';
  await page.getByText(deferredNotice,{exact:true}).waitFor({state:'hidden'});
  await page.evaluate(()=>{location.hash='#v4/01';});
  await prepare(page,standard);
  let releaseList, openedList;
  const listHeld=new Promise(resolve=>{openedList=resolve;});
  const listGate=new Promise(resolve=>{releaseList=resolve;});
  const projectsRoute=address=>new URL(address).pathname===ref('/projects');
  const delayList=async route=>{openedList();await listGate;await route.continue().catch(()=>{});};
  await page.route(projectsRoute,delayList);
  try {
    await send(page);
    await Promise.race([listHeld,new Promise((_,reject)=>setTimeout(()=>reject(Error('Imported project list was not requested')),12000))]);
    await importer(page).getByRole('button',submit('取消')).click();
    await page.evaluate(()=>{location.hash='#v4/02';});
    await page.locator('#page-title').getByText(byId['02'].title,{exact:true}).waitFor();
    releaseList();
    await page.getByText(deferredNotice,{exact:true}).waitFor();
    assert.equal(await projectControl(page).inputValue(),origin);
    report.checks.late.closedDuringListRefresh=true;
  } finally {releaseList();await page.unroute(projectsRoute,delayList);}

  await assertIdle();
  await control('stop');
  await control('start','--port','8895','--no-open');
  let restarted, verifyError, restoredCopies;
  for(let i=0;i<30;i++) {
    try {
      restarted=await health();
      if(restarted.pid!==original.pid) {
        assert.equal(path.resolve(restarted.workspace),workspace);
        const copiesAfterRestart=await Promise.all(copies.map(checkCopy));
        assert.deepEqual(await dataSnapshot(origin),source);
        restoredCopies=copiesAfterRestart;
        break;
      }
    } catch(error) {
      if(!['ECONNREFUSED','ECONNRESET','UND_ERR_SOCKET'].includes(error.cause?.code))throw error;
      verifyError=error;
    }
    await new Promise(resolve=>setTimeout(resolve,200));
  }
  assert.ok(restoredCopies,verifyError?.message??'The isolated instance did not restart');
  assert.deepEqual(restoredCopies,imported);
  noImportsInStaging(await fingerprint());
  report.checks.restart={before:original.pid,after:restarted.pid,copiesPreserved:true};
  assert.deepEqual(report.issues,[]);
  report.passed=true;
} catch(error) {
  report.failure=error.stack||error.message;
  throw error;
} finally {
  await saveJSON(path.join(output,'project-transfer.json'),report);
  await browser.close();
}
