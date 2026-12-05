import assert from 'node:assert/strict';
import path from 'node:path';
import {mkdir,readFile,writeFile} from 'node:fs/promises';
import {base,openBrowser} from './browser.mjs';

const output=process.argv[2]||'evidence/v3-r1/simulation-plan';
await mkdir(output,{recursive:true});
const {browser}=await openBrowser();
const page=await browser.newPage({viewport:{width:1600,height:1000}});
const report={base,issues:[],checks:{}};
page.on('pageerror',error=>report.issues.push(error.message));
const fixture=JSON.parse(await readFile(process.env.NODSIM_QA_FIXTURE ?? 'evidence/v3-r1/s03-v3-verified/browser-run.json','utf8'));
const model=fixture.models.edited;
const button=(name,root=page)=>root.getByRole('button',{name,exact:true});
const control=(name,root=page)=>root.getByLabel(name,{exact:true});
const post=(endpoint,data)=>page.request.post(`${base}/api/v1${endpoint}`,{data});
async function read(endpoint) {
  const response=await page.request.get(`${base}/api/v1${endpoint}`);
  assert.ok(response.ok(),await response.text());
  return response.json();
}
try {
  const identity=await read('/health');
  const expectedWorkspace = process.env.NODSIM_EXPECTED_QA_WORKSPACE;
  if (expectedWorkspace) assert.equal(path.resolve(identity.workspace), path.resolve(expectedWorkspace));
  else assert.match(identity.workspace,/[\\/]s03-regression-workspace$/);
  const previous=await read(`/jobs/${fixture.jobs.forward}`);
  const config={...previous.request.config,options:{...previous.request.config.options,dt:0.75}};
  const invalid=structuredClone(config);
  invalid.parameters.initial.sw=0.98;
  const payload={project_id:'yingmai',model_id:model,parameters:invalid};
  const rejected=await post('/s03/forward-preflight',payload);
  assert.equal(rejected.status(),422,await rejected.text());
  const success=await post('/s03/forward-preflight',{...payload,parameters:config});
  assert.ok(success.ok(),await success.text());
  const preflight=await success.json();
  assert.equal(preflight.status,'validated');
  assert.equal(preflight.end_day,12);
  report.checks.preflight=preflight;

  await page.goto(`${base}/?project_id=yingmai#v3/25`);
  const login=page.getByRole('button',{name:/登\s*录/});
  if(await login.isVisible())await login.click();
  await control('当前模型版本').selectOption(model);
  await button('保存正演方案').click();
  const modal=page.getByRole('dialog',{name:'通用黑油正演配置'});
  await control('正演方案名称',modal).fill('R1 实测正演方案');
  await control('流体 PVT、相渗及初态',modal).fill(JSON.stringify(config.parameters));
  if(config.synthetic_pvt)await control('采用核心合成 PVT 关系',modal).check();
  await control('注采制度',modal).fill(JSON.stringify(config.schedule));
  await control('求解参数',modal).fill(JSON.stringify(config.options));
  const saving=page.waitForResponse(item=>item.request().method()==='POST'&&new URL(item.url()).pathname==='/api/v1/projects/yingmai/configs');
  await button('保存方案版本',modal).click();
  const saved=await saving;
  assert.ok(saved.ok(),await saved.text());
  const plan=await saved.json();
  assert.equal(plan.model_id,model);
  assert.equal(plan.plan_sha256,preflight.plan_sha256);
  await control('当前正演方案').selectOption(plan.id);
  await page.getByText('R1 实测正演方案',{exact:true}).filter({visible:true}).last().waitFor();
  await page.screenshot({path:path.join(output,'25_plan.png')});
  await page.getByRole('tab',{name:'前置检查',exact:true}).click();
  await page.getByText('输入校验通过',{exact:true}).waitFor();
  await page.screenshot({path:path.join(output,'25_preflight.png')});
  const badBind=await post('/jobs',{project_id:'yingmai',model_id:fixture.models.built,engine_id:'seismic_nodsim.s03_forward',
    operation:'simulate',data_kind:'synthetic',simulation_plan_id:plan.id});
  assert.equal(badBind.status(),409);
  const override=await post('/jobs',{project_id:'yingmai',model_id:model,engine_id:'seismic_nodsim.s03_forward',
    operation:'simulate',data_kind:'synthetic',simulation_plan_id:plan.id,parameters:{options:{dt:2}}});
  assert.equal(override.status(),422);
  await button('派生正演方案').click();
  await control('正演方案名称',modal).fill('R1 实测正演子方案');
  await control('求解参数',modal).fill(JSON.stringify({...config.options,dt:0.5}));
  const lineage=page.waitForResponse(item=>item.request().method()==='POST'&&new URL(item.url()).pathname==='/api/v1/projects/yingmai/configs');
  await button('保存方案版本',modal).click();
  const savedChild=await lineage;
  assert.ok(savedChild.ok(),await savedChild.text());
  const child=await savedChild.json();
  assert.equal(child.parent_id,plan.id);
  assert.equal(child.revision,2);
  assert.notEqual(child.plan_sha256,plan.plan_sha256);
  assert.equal((await read('/projects/yingmai/configs')).items.find(item=>item.id===plan.id).parameters.options.dt,0.75);
  report.checks.lineage={parent:plan.id,child:child.id,overrideRejected:true};
  await control('当前正演方案').selectOption(plan.id);
  await button('使用此方案计算').click();
  await page.waitForURL(/#v3\/29$/);
  assert.equal(await control('当前正演方案').inputValue(),plan.id);
  await page.screenshot({path:path.join(output,'29_plan.png')});
  const submitted=page.waitForResponse(item=>item.request().method()==='POST'&&new URL(item.url()).pathname==='/api/v1/jobs');
  await button('提交方案计算').click();
  const response=await submitted;
  assert.ok(response.ok(),await response.text());
  const {id}=await response.json();
  let task;
  for(let attempts=0;attempts<80;attempts++) {
    task=await read(`/jobs/${id}`);
    if(['succeeded','failed','cancelled','blocked','interrupted'].includes(task.status))break;
    await new Promise(resolve=>setTimeout(resolve,300));
  }
  assert.equal(task.status,'succeeded',JSON.stringify(task.error));
  assert.deepEqual(task.request.config.schedule,config.schedule);
  assert.equal(task.request.config.options.dt,0.75);
  const snapshot=await read(`/projects/yingmai/v2-configs/${task.request.reviewed_config.id}`);
  assert.deepEqual(snapshot.simulation_plan,{id:plan.id,sha256:plan.plan_sha256});
  await page.getByRole('tab',{name:'配置快照',exact:true}).click();
  const snapshotPane=page.getByRole('tabpanel',{name:'配置快照'});
  await snapshotPane.getByText(plan.id,{exact:true}).waitFor();
  await snapshotPane.getByText(plan.plan_sha256,{exact:true}).waitFor();
  await page.screenshot({path:path.join(output,'44_snapshot.png')});
  const retryResult=await post(`/jobs/${id}/retry`,{});
  assert.ok(retryResult.ok(),await retryResult.text());
  const retry=await retryResult.json();
  assert.deepEqual(retry.request.config,task.request.config);
  const retrySnapshot=await read(`/projects/yingmai/v2-configs/${retry.request.reviewed_config.id}`);
  assert.deepEqual(retrySnapshot.simulation_plan,snapshot.simulation_plan);
  assert.equal(retry.parent_job_id,id);
  let retried;
  for(let attempts=0;attempts<80;attempts++) {
    retried=await read(`/jobs/${retry.id}`);
    if(['succeeded','failed','cancelled','blocked','interrupted'].includes(retried.status))break;
    await new Promise(resolve=>setTimeout(resolve,300));
  }
  assert.equal(retried.status,'succeeded',JSON.stringify(retried.error));
  const result=await read(`/jobs/${id}/view?project_id=yingmai&scientific=forward`);
  const replay=await read(`/jobs/${retry.id}/view?project_id=yingmai&scientific=forward`);
  assert.deepEqual(replay.rows,result.rows);
  assert.deepEqual(replay.steps,result.steps);
  assert.equal(result.metrics.final_day,config.schedule.end_day);
  assert.ok(result.metrics.max_component_balance<1e-10);
  report.checks.task={id,plan:plan.id,inputHash:task.request_hash,snapshot:snapshot.id,planHash:plan.plan_sha256,retry:retry.id,
    identicalRows:result.rows.length,acceptedSteps:result.metrics.accepted_steps,finalDay:result.metrics.final_day,
    componentBalance:result.metrics.max_component_balance};
  assert.deepEqual(report.issues,[]);
  report.passed=true;
} finally {
  await writeFile(path.join(output,'simulation-plan.json'),JSON.stringify(report,null,2));
  await browser.close();
}
