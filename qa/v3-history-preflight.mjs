import assert from 'node:assert/strict';
import path from 'node:path';
import {mkdir,readFile,writeFile} from 'node:fs/promises';
import {base,openBrowser} from './browser.mjs';

const output=process.argv[2]||'evidence/v3-r1/history-preflight';
await mkdir(output,{recursive:true});
const {browser}=await openBrowser();
const page=await browser.newPage({viewport:{width:1600,height:1000}});
page.setDefaultTimeout(7500);
const fixture=JSON.parse(await readFile(process.env.NODSIM_QA_FIXTURE ?? 'evidence/v3-r1/s03-v3-verified/browser-run.json','utf8'));
const saved=JSON.parse(await readFile(process.env.NODSIM_QA_PLAN_REPORT ?? 'evidence/v3-r1/simulation-plan/simulation-plan.json','utf8'));
const report={base,issues:[],checks:{}};
page.on('pageerror',error=>report.issues.push(error.message));
const model=fixture.models.edited;
const historyJob=fixture.jobs.history;
const project='yingmai';
async function read(endpoint) {
  const result=await page.request.get(`${base}/api/v1${endpoint}`);
  assert.ok(result.ok(),await result.text());
  return result.json();
}
function post(endpoint,data) { return page.request.post(`${base}/api/v1${endpoint}`,{data}); }
try {
  const health=await read('/health');
  const expectedWorkspace = process.env.NODSIM_EXPECTED_QA_WORKSPACE;
  if (expectedWorkspace) assert.equal(path.resolve(health.workspace), path.resolve(expectedWorkspace));
  else assert.match(health.workspace,/[\\/]s03-regression-workspace$/);
  const source=await read(`/jobs/${historyJob}`);
  const forward=(await read(`/projects/${project}/configs`)).items.find(item=>item.id===saved.checks.task.plan);
  const pressure=source.request.config.observations.find(row=>row.kind==='pressure');
  const config={...forward.parameters,groups:source.request.config.groups,fit:source.request.config.fit,
    observations:[...source.request.config.observations,{...pressure,day:0,value:null},{...pressure,day:1,value:0}]};
  const request={project_id:project,model_id:model,parameters:config};
  const invalid=await post('/s03/history-preflight',{...request,parameters:{...config,observations:[pressure,pressure]}});
  assert.equal(invalid.status(),422);
  const preflight=await post('/s03/history-preflight',request);
  assert.ok(preflight.ok(),await preflight.text());
  const audit=await preflight.json();
  assert.equal(audit.status,'validated');
  assert.equal(audit.counts.missing,1);
  assert.equal(audit.observations.find(row=>row.kind==='pressure'&&row.day===1).value,0);
  assert.equal(audit.observations.find(row=>row.kind==='pressure'&&row.day===1).status,'used');
  report.checks.preview={counts:audit.counts,historyEnd:audit.history_end,recordedZero:true};

  await page.goto(`${base}/?project_id=${project}#v3/32`);
  const login=page.getByRole('button',{name:/登\s*录/});
  if(await login.isVisible())await login.click();
  await page.getByLabel('当前模型版本',{exact:true}).selectOption(model);
  await page.getByRole('button',{name:'配置全历史 ES-MDA',exact:true}).click();
  const modal=page.getByRole('dialog',{name:'全历史 ES-MDA 配置'});
  await modal.getByLabel('载入正演方案',{exact:true}).selectOption(forward.id);
  assert.deepEqual(JSON.parse(await modal.getByLabel('注采制度',{exact:true}).inputValue()),forward.parameters.schedule);
  await modal.getByLabel('参数分组',{exact:true}).fill(JSON.stringify(config.groups));
  await modal.getByLabel('独立历史观测',{exact:true}).fill(JSON.stringify(config.observations));
  await modal.getByRole('button',{name:'检查拟合配置',exact:true}).click();
  await modal.getByText('输入校验通过',{exact:true}).waitFor();
  await page.screenshot({path:path.join(output,'32_preflight.png')});
  await modal.getByLabel('独立历史观测',{exact:true}).fill(JSON.stringify(source.request.config.observations));
  const submitted=page.waitForResponse(item=>item.request().method()==='POST'&&new URL(item.url()).pathname==='/api/v1/jobs');
  await modal.getByRole('button',{name:'提交全历史拟合',exact:true}).click();
  const newJob=await submitted;
  assert.ok(newJob.ok(),await newJob.text());
  const {id:jobId}=await newJob.json();
  let task;
  for(let attempts=0;attempts<100;attempts++) {
    task=await read(`/jobs/${jobId}`);
    if(['succeeded','failed','cancelled','blocked','interrupted'].includes(task.status))break;
    await new Promise(resolve=>setTimeout(resolve,300));
  }
  assert.equal(task.status,'succeeded',JSON.stringify(task.error));
  assert.deepEqual(task.request.config.schedule,forward.parameters.schedule);
  assert.ok(task.request.config.input_sources.some(item=>item.purpose==='forward_plan'&&item.name.includes(forward.id)));
  const posterior=(await read(`/projects/${project}/models`)).items.find(item=>item.source_job_id===jobId&&item.scientific_type==='s03_posterior');
  assert.ok(posterior);
  report.checks.job={id:jobId,posterior:posterior.id,forwardPlan:forward.id};
  await page.evaluate(()=>{location.hash='#v3/33';});
  await page.getByLabel('拟合任务',{exact:true}).selectOption(jobId);
  await page.getByRole('tab',{name:'拟合指标',exact:true}).click();
  const scores=page.getByRole('tabpanel',{name:'拟合指标'});
  await scores.getByRole('columnheader',{name:'R²',exact:true}).waitFor();
  assert.ok((await scores.getByRole('row').count())>2);
  const values=await read(`/jobs/${jobId}/view?project_id=${project}&scientific=history`);
  const reported=values.errors.find(item=>item.stage==='posterior'&&item.kind==='oil_rate'&&item.count>1);
  const samples=values.rows.filter(item=>item.kind===reported.kind&&item.location===reported.location&&item.period===reported.period);
  const mean=samples.reduce((sum,item)=>sum+item.value,0)/samples.length;
  const square=1-samples.reduce((sum,item)=>sum+(item.value-item.posterior_mean)**2,0)/samples.reduce((sum,item)=>sum+(item.value-mean)**2,0);
  const resultRow=scores.getByRole('row').filter({hasText:reported.location}).filter({hasText:'oil_rate'}).filter({hasText:'posterior'});
  const shown=Number(await resultRow.getByRole('cell').last().textContent());
  assert.ok(Math.abs(square-shown)<1e-5);
  await resultRow.scrollIntoViewIfNeeded();
  await page.screenshot({path:path.join(output,'33_fit_metrics.png')});
  report.checks.metrics={count:samples.length,unit:samples[0].unit,rSquared:square};
  await page.evaluate(()=>{location.hash='#v3/35';});
  await page.getByLabel('拟合任务',{exact:true}).selectOption(jobId);
  await page.getByRole('tab',{name:'集合健康度',exact:true}).click();
  const region=page.getByRole('tabpanel',{name:'集合健康度'});
  await region.getByRole('columnheader',{name:'恢复成员',exact:true}).waitFor();
  const healthResult=await read(`/jobs/${jobId}/view?project_id=${project}&scientific=history_health`);
  assert.equal(healthResult.job_id,jobId);
  assert.equal(healthResult.stages.length,source.request.config.fit.iterations+1);
  assert.ok(healthResult.stages.every(stage=>stage.attempts.length>=source.request.config.fit.members));
  await region.getByLabel('集合尝试筛选',{exact:true}).selectOption('failed');
  if(healthResult.stages[0].attempts.every(item=>!item.reason)) {
    await region.getByText('所选轮次没有失败尝试',{exact:true}).waitFor();
  }
  await region.getByRole('columnheader',{name:'恢复成员',exact:true}).scrollIntoViewIfNeeded();
  await page.screenshot({path:path.join(output,'35_ensemble_health.png')});
  report.checks.health={job:jobId,stages:healthResult.stages.map(({iteration,attempts,recovered,unrecovered})=>({iteration,count:attempts.length,recovered,unrecovered}))};
  assert.deepEqual(report.issues,[]);
  report.passed=true;
} finally {
  await writeFile(path.join(output,'history-preflight.json'),JSON.stringify(report,null,2));
  await browser.close();
}
