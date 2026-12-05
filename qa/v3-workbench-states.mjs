import assert from 'node:assert/strict';
import path from 'node:path';
import { mkdir, writeFile } from 'node:fs/promises';
import { base, openBrowser } from './browser.mjs';

const output = process.argv[2] || 'evidence/v3-r1/workbench-states';
await mkdir(output,{recursive:true});
const { browser } = await openBrowser();
const page = await browser.newPage({viewport:{width:1600,height:1000}});
page.setDefaultTimeout(7500);
const report = {base,checks:{},issues:[]};
page.on('pageerror',error=>report.issues.push(error.message));
const frame=page.locator('.v3-frame');
const dock=page.locator('.v3-results');
const scene=url=>url.pathname==='/api/v1/data/scene'&&url.searchParams.get('view')==='seismic';
const state=name=>frame.locator(`[data-v3-state="${name}"]`).first();
async function open(id) {await page.evaluate(id=>{location.hash=`#v3/${id}`;},id);}
async function failure(status,code,message) {
  await page.route(scene,route=>route.fulfill({status,contentType:'application/json',body:JSON.stringify({code,message})}),{times:1});
}
try {
  await page.goto(`${base}/?project_id=yingmai#v3/01`);
  const login=page.getByRole('button',{name:/登\s*录/});
  if(await login.isVisible())await login.click();
  await frame.waitFor();
  let release, seen;
  const request=new Promise(resolve=>{seen=resolve;});
  const gate=new Promise(resolve=>{release=resolve;});
  await page.route(scene,async route=>{
    seen();await gate;
    await route.fulfill({status:503,contentType:'application/json',body:JSON.stringify({code:'SERVICE',message:'验收注入的暂时服务故障'})});
  },{times:1});
  try {
    await open('03');
    await request;
    await page.locator('#content[data-v3-state="loading"]').waitFor();
  } finally {release();}
  await state('failed').waitFor();
  assert.equal(await page.locator('.v3-work-area canvas').count(),0);
  await page.screenshot({path:path.join(output,'03_failed.png')});
  await page.getByRole('button',{name:'重试读取',exact:true}).click();
  await frame.locator('[data-v3-state="ready"] canvas[data-role=webgl]').waitFor();
  report.checks.readRetry={injected:503,recovered:true};

  await open('04');
  await frame.locator('.v3-work-area canvas').first().waitFor();
  await failure(409,'ASSET_HASH','验收注入的登记数据摘要变化');
  await open('03');
  await state('stale').waitFor();
  await state('stale').getByText('登记数据需要重新核验',{exact:true}).waitFor();
  await page.screenshot({path:path.join(output,'03_stale.png')});
  await page.getByRole('button',{name:'重试读取',exact:true}).click();
  await frame.locator('[data-v3-state="ready"] canvas[data-role=webgl]').waitFor();
  report.checks.stale={injected:'ASSET_HASH',recovered:true};

  await open('04');
  await frame.locator('.v3-work-area canvas').first().waitFor();
  await failure(409,'NO_DATA','验收注入的无项目地震数据集');
  await open('03');
  await state('empty').waitFor();
  report.checks.noData=true;
  await open('33');
  await state('uncomputed').waitFor();
  await open('36');
  await state('planned').waitFor();
  assert.equal(await page.locator('.v3-actions button.primary').isDisabled(),true);
  report.checks.uncomputedAndPlanned=true;

  await open('05');
  await frame.locator('.v3-work-area canvas[data-role=webgl]').waitFor();
  await page.route(url=>url.pathname.endsWith('/field-files/completion_trace'),route=>route.fulfill({status:409,
    contentType:'application/json',body:JSON.stringify({code:'FIELD_REVIEW',message:'资料摘要校验失败'})}),{times:1});
  await dock.getByRole('tab',{name:'完井记录',exact:true}).click();
  await dock.locator('[data-v3-state="stale"]').waitFor();
  await dock.getByRole('button',{name:'重试读取',exact:true}).click();
  await dock.locator('[data-v3-state="ready"]').getByRole('columnheader',{name:'completion_id',exact:true}).waitFor();
  report.checks.tabRetry=true;
  const delayed=url=>url.pathname.endsWith('/view')&&url.searchParams.get('scientific')==='dynamic'
    &&url.searchParams.get('field')==='oil';
  let releaseDynamic, interceptDynamic;
  const dynamicGate=new Promise(resolve=>{releaseDynamic=resolve;});
  const dynamicSeen=new Promise(resolve=>{interceptDynamic=resolve;});
  await page.route(delayed,async route=>{
    interceptDynamic();
    await dynamicGate;
    await route.continue().catch(()=>{});
  },{times:1});
  const cancelled=page.waitForEvent('requestfailed',{predicate:request=>delayed(new URL(request.url())),timeout:7500}).catch(()=>null);
  try {
    await open('48');
    await dynamicSeen;
    await page.locator('#content[data-v3-state="loading"]').waitFor();
    await open('46');
    await page.getByRole('heading',{name:'常规设置',exact:true}).waitFor();
    const request=await cancelled;
    assert.match(request?.failure()?.errorText??'',/ABORTED/i);
  } finally {releaseDynamic();}
  await state('ready').getByText('常规设置',{exact:true}).waitFor();
  assert.equal(await page.locator('.v3-work-area canvas[data-role=webgl]').count(),0);
  report.checks.cancelledDynamic=true;
  assert.deepEqual(report.issues,[]);
  report.passed=true;
} finally {
  await writeFile(path.join(output,'workbench-states.json'),JSON.stringify(report,null,2));
  await browser.close();
}
