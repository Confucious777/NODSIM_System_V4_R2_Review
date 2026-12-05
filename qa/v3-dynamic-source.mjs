import assert from 'node:assert/strict';
import path from 'node:path';
import {mkdir,readFile,writeFile} from 'node:fs/promises';
import {base,openBrowser} from './browser.mjs';

const output=process.argv[2]||'evidence/v3-r1/dynamic-source';
const fixture=JSON.parse(await readFile(process.env.NODSIM_REGRESSION_FIXTURE??'evidence/v3-r1/s03-v3-verified/browser-run.json','utf8'));
await mkdir(output,{recursive:true});
const {browser}=await openBrowser();
const page=await browser.newPage({viewport:{width:1600,height:1000},acceptDownloads:true});
page.setDefaultTimeout(7500);
const report={base,issues:[],checks:{}};
page.on('pageerror',error=>report.issues.push(error.message));
const input=name=>page.getByLabel(name,{exact:true});
const control=name=>page.getByRole('button',{name,exact:true});
const slider=input('计算时间步');
async function read(endpoint,query={}) {
  const url=new URL(`/api/v1${endpoint}`,base);
  for(const [key,value] of Object.entries({project_id:'yingmai',...query}))url.searchParams.set(key,value);
  const result=await page.request.get(url.href);
  assert.ok(result.ok(),await result.text());
  return result.json();
}
function forView(job,scientific,field,step) {
  return url=>url.pathname===`/api/v1/jobs/${job}/view`&&url.searchParams.get('scientific')===scientific&&
    url.searchParams.get('field')===field&&(step==null||url.searchParams.get('step')===String(step));
}
async function chooseStep(index) {
  await slider.evaluate((node,step)=>{node.value=String(step);node.dispatchEvent(new Event('change',{bubbles:true}));},index);
}
async function exportConfig() {
  const [file]=await Promise.all([page.waitForEvent('download'),control('导出视窗配置').click()]);
  return JSON.parse(await readFile(await file.path(),'utf8'));
}
try {
  const health=await read('/health');
  if(process.env.NODSIM_EXPECTED_QA_WORKSPACE)assert.equal(path.resolve(health.workspace),path.resolve(process.env.NODSIM_EXPECTED_QA_WORKSPACE));
  else assert.match(health.workspace,/[\\/]s03-regression-workspace$/);
  const {forward,future}=fixture.jobs;
  const original=await read(`/jobs/${forward}/view`,{scientific:'dynamic',field:'pressure',step:0});
  const wrongVariable=await read(`/jobs/${forward}/view`,{scientific:'dynamic',field:'gas',step:1});
  await page.goto(`${base}/?project_id=yingmai#v3/48`);
  const login=page.getByRole('button',{name:/登\s*录/});
  if(await login.isVisible())await login.click();
  await input('当前模型版本').selectOption(fixture.models.edited);
  await input('动态任务').selectOption(forward);
  const oldOil=forView(forward,'dynamic','oil',1);
  await page.route(oldOil,route=>route.fulfill({status:200,json:wrongVariable}));
  await chooseStep(1);
  await page.getByText('动态场所属模型、任务、变量或时间步不一致。',{exact:true}).waitFor();
  assert.equal(await slider.inputValue(),'0');
  assert.equal((await exportConfig()).day,original.times[0]);
  await page.unroute(oldOil);
  await chooseStep(1);
  await page.waitForFunction(day=>document.querySelector('.v3-work-area [data-day]')?.dataset.day===String(day),original.times[1]);
  assert.equal((await exportConfig()).step,1);
  const validConfig=await exportConfig();
  assert.equal(validConfig.network_sha256,original.network_sha256);
  const wrongNetwork=forView(forward,'dynamic','oil',2);
  const correctOil=await read(`/jobs/${forward}/view`,{scientific:'dynamic',field:'oil',step:2});
  await page.route(wrongNetwork,route=>route.fulfill({status:200,json:{...correctOil,network_sha256:'0'.repeat(64)}}));
  await chooseStep(2);
  await page.waitForFunction(()=>document.querySelector('[aria-label="计算时间步"]')?.value==='1');
  assert.equal(await slider.inputValue(),'1');
  assert.equal((await exportConfig()).step,1);
  await page.unroute(wrongNetwork);
  const node=await input('动态储集单元').locator('option').nth(1).getAttribute('value');
  const badSeries=forView(forward,'node_series','pressure');
  const correctSeries=await read(`/jobs/${forward}/view`,{scientific:'node_series',field:'pressure',node});
  await page.route(badSeries,route=>route.fulfill({status:200,json:{...correctSeries,node_id:'wrong-node'}}));
  await input('动态储集单元').selectOption(node);
  await page.getByText('节点曲线与当前模型、任务或变量不一致。',{exact:true}).waitFor();
  assert.equal(await page.locator('.v3-dynamic-series .chartcard').count(),0);
  await page.unroute(badSeries);
  report.checks.wrongField={rejected:true,currentStep:1,networkRejected:true,seriesRejected:true};

  const delayedFrame=forView(forward,'dynamic','pressure',2);
  const delayedSeries=forView(forward,'node_series','pressure');
  let release;
  const gate=new Promise(resolve=>{release=resolve;});
  await page.route(delayedFrame,async route=>{await gate;await route.continue().catch(()=>{});});
  await page.route(delayedSeries,async route=>{await gate;await route.continue().catch(()=>{});});
  const requested=match=>page.waitForRequest(request=>match(new URL(request.url())));
  const frameRequest=requested(delayedFrame), seriesRequest=requested(delayedSeries);
  await input('动态储集单元').selectOption({index:2});
  await chooseStep(2);
  await Promise.all([frameRequest,seriesRequest]);
  const cancelled=match=>page.waitForEvent('requestfailed',{predicate:request=>match(new URL(request.url()))});
  const failedFrame=cancelled(delayedFrame),failedSeries=cancelled(delayedSeries);
  try {
    await input('当前模型版本').selectOption(fixture.models.posterior);
    await Promise.all([failedFrame,failedSeries]);
    await input('动态任务').selectOption(future);
    await input('动态储集单元').waitFor();
  } finally {release();}
  assert.equal(await input('动态储集单元').inputValue(),'');
  const recent=await exportConfig();
  assert.equal(recent.model_id,fixture.models.posterior);
  assert.equal(recent.job_id,future);
  assert.equal(recent.step,0);
  await page.screenshot({path:path.join(output,'48_after_model_switch.png')});
  report.checks.switchModel={oldModel:fixture.models.edited,newModel:recent.model_id,oldTask:forward,newTask:future,aborted:2};
  assert.deepEqual(report.issues,[]);
  report.passed=true;
} finally {
  await writeFile(path.join(output,'dynamic-source.json'),JSON.stringify(report,null,2));
  await browser.close();
}
