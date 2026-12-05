import assert from 'node:assert/strict';
import path from 'node:path';
import {mkdir,readFile,writeFile} from 'node:fs/promises';
import {base,openBrowser} from './browser.mjs';

if (process.env.NODSIM_V3_WRITE_QA !== '1') throw Error('Run against the isolated QA workspace.');
const out=process.argv[2]||'evidence/v3-r1/state-regression';
const fixture=JSON.parse(await readFile(process.env.NODSIM_REGRESSION_FIXTURE??'evidence/v3-r1/s03-v3-verified/browser-run.json','utf8'));
await mkdir(out,{recursive:true});
const {browser}=await openBrowser();
const page=await browser.newPage({viewport:{width:1600,height:1000}});
page.setDefaultTimeout(10000);
const report={base,issues:[],checks:{}};
page.on('pageerror',error=>report.issues.push(error.message));
const dock=page.locator('.v3-results');
const tab=name=>dock.getByRole('tab',{name,exact:true});
const model=page.getByLabel('当前模型版本',{exact:true});
const object=page.getByLabel('井与计算对象',{exact:true});
const pane=dock.locator('.v3-results-content');
const endpoint=(id,sub='')=>`${base}/api/v1/jobs/${encodeURIComponent(id)}${sub}`;
async function read(id,sub) {
  const res=await page.request.get(endpoint(id,sub));
  assert.ok(res.ok(),await res.text());
  return res.json();
}
try {
  if(process.env.NODSIM_EXPECTED_QA_WORKSPACE) {
    const health=await page.request.get(`${base}/api/v1/health`);
    assert.ok(health.ok());
    assert.equal(path.resolve((await health.json()).workspace),path.resolve(process.env.NODSIM_EXPECTED_QA_WORKSPACE));
  }
  await page.goto(`${base}/?project_id=yingmai#v3/17`);
  const login=page.getByRole('button',{name:/登\s*录/});
  if(await login.isVisible())await login.click();
  await model.selectOption(fixture.models.built);
  let release, intercept;
  const gate=new Promise(resolve=>{release=resolve;});
  const received=new Promise(resolve=>{intercept=resolve;});
  const oldURL=url=>url.pathname.endsWith(`/${fixture.models.built}/scientific`)&&url.searchParams.get('id')==='0';
  await page.route(oldURL,async route=>{intercept();await gate;await route.continue().catch(()=>{});});
  try {
    await object.selectOption('0');
    await received;
    await model.selectOption(fixture.models.edited);
    await object.waitFor();
    await tab('对象列表').waitFor();
    await page.waitForFunction(()=>document.querySelector('.v3-frame select[aria-label="井与计算对象"]')?.value==='');
  } finally {release();}
  await page.unroute(oldURL);
  const currentResponse=page.waitForResponse(item=>item.ok()&&new URL(item.url()).pathname.endsWith(`/${fixture.models.edited}/scientific`)&&new URL(item.url()).searchParams.get('id')==='0');
  await object.selectOption('0');
  const source=await (await currentResponse).json();
  assert.equal(source.model_id,fixture.models.edited);
  await page.locator('.v3-inspector').getByText('体素归属与原始字段',{exact:true}).waitFor();
  assert.ok((await page.locator('.v3-inspector pre').textContent()).includes(`"pv": ${source.object.pv}`));
  report.checks.switchModel={abortedSource:fixture.models.built,displayedSource:source.model_id};
  await page.screenshot({path:path.join(out,'17_switch.png')});

  const verified=await read(fixture.jobs.forward);
  const config={...verified.request.config,options:{dt:.5,min_dt:.5,max_newton:1,tol:1e-14}};
  const response=await page.request.post(`${base}/api/v1/jobs`,{data:{project_id:'yingmai',model_id:verified.model_id,
    operation:'simulate',engine_id:verified.engine_id,data_kind:'synthetic',parameters:config}});
  assert.ok(response.ok(),await response.text());
  const {id}=await response.json();
  let job;
  for(let i=0;i<80;i++) {
    job=await read(id);
    if(['failed','succeeded','cancelled','blocked','interrupted'].includes(job.status))break;
    await new Promise(resolve=>setTimeout(resolve,300));
  }
  assert.equal(job.status,'failed',JSON.stringify(job.error));
  assert.ok(job.error);
  assert.equal((await read(id,'/artifacts')).items.length,0);
  await page.evaluate(()=>{location.hash='#v3/44';});
  await page.getByLabel('筛选任务').fill(id);
  await tab('错误详情').click();
  await pane.getByText(id,{exact:true}).waitFor();
  const formatMessage=typeof job.error==='string' ? job.error : (job.error.message??JSON.stringify(job.error));
  await pane.getByText(formatMessage,{exact:true}).waitFor();
  await page.screenshot({path:path.join(out,'44_failed.png')});
  await tab('配置快照').click();
  await pane.getByText(job.request_hash,{exact:true}).waitFor();
  await page.screenshot({path:path.join(out,'44_snapshot.png')});
  report.checks.failedJob={id,error:job.error,requestHash:job.request_hash,artifactCount:0};
  assert.deepEqual(report.issues,[]);
  report.passed=true;
} finally {
  await writeFile(path.join(out,'state-regression.json'),JSON.stringify(report,null,2));
  await browser.close();
}
