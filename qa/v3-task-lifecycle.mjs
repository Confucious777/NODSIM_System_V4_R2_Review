import assert from 'node:assert/strict';
import path from 'node:path';
import {mkdir,writeFile} from 'node:fs/promises';
import {base,openBrowser} from './browser.mjs';

// Submits and modifies only the new task created in an explicitly isolated QA instance.
if(process.env.NODSIM_V3_WRITE_QA!=='1') throw Error('Use an isolated QA workspace and set NODSIM_V3_WRITE_QA=1.');
const out=process.argv[2]||'evidence/v3-r1/task-lifecycle';
await mkdir(out,{recursive:true});
const {browser}=await openBrowser();
const page=await browser.newPage({viewport:{width:1600,height:1000}});
page.setDefaultTimeout(11000);
const report={base,issues:[],checks:{}};
page.on('pageerror',error=>report.issues.push(error.message));
const button=(name,root=page)=>root.getByRole('button',{name,exact:true});
const endpoint=(id,sub='')=>`/api/v1/jobs/${encodeURIComponent(id)}${sub}`;
async function read(uri) {
  const res=await page.request.get(base+uri);
  assert.ok(res.ok(),await res.text());
  return res.json();
}
async function postVia(button,uri) {
  const [res]=await Promise.all([
    page.waitForResponse(item=>new URL(item.url()).pathname===uri&&item.request().method()==='POST'),button.click()
  ]);
  assert.ok(res.ok(),await res.text());
  return res.json();
}
async function untilTerminal(id) {
  const trail=[];
  for(let tries=0;tries<180;tries++) {
    const job=await read(endpoint(id));
    const state={status:job.status,phase:job.phase,progress:job.progress};
    if(JSON.stringify(state)!==JSON.stringify(trail.at(-1))) trail.push(state);
    if(['succeeded','failed','cancelled','blocked','interrupted'].includes(job.status)) return {job,trail};
    await new Promise(resolve=>setTimeout(resolve,300));
  }
  throw Error(`Timed out while polling ${id}`);
}
try {
  await page.goto(`${base}/?project_id=yingmai#v3/36`);
  if(await page.getByRole('button',{name:/登\s*录/}).isVisible()) await page.getByRole('button',{name:/登\s*录/}).click();
  for(let i=36;i<=41;i++) {
    await page.evaluate(id=>{location.hash=`#v3/${id}`;},i);
    const status=page.locator('.v3-data-status');
    await status.getByText('待接入',{exact:true}).waitFor();
    assert.equal(await page.locator('.v3-actions button.primary').count(),1);
    assert.equal(await page.locator('.v3-actions button.primary').isDisabled(),true);
  }
  report.checks.plannedDisabled=[36,37,38,39,40,41];
  await page.evaluate(()=>{location.hash='#v3/44';});
  await button('提交计算任务').click();
  const dialog=page.getByRole('dialog',{name:'提交计算任务'});
  await dialog.getByLabel('计算引擎',{exact:true}).selectOption('yingmai.full_graph');
  const created=await postVia(button('提交到后台',dialog),'/api/v1/jobs');
  const id=created.job_id||created.id;
  assert.ok(id);
  report.checks.created=id;
  await page.getByLabel('筛选任务').fill(id);
  await button('取消任务').click();
  const stop=page.getByRole('dialog',{name:'取消任务'});
  assert.ok((await stop.innerText()).includes(id));
  await postVia(button('确认取消',stop),endpoint(id,'/cancel'));
  const canceled=await untilTerminal(id);
  assert.equal(canceled.job.status,'cancelled');
  const artifacts=await read(endpoint(id,'/artifacts'));
  assert.equal(artifacts.items.length,0);
  report.checks.cancel={id,trail:canceled.trail,artifacts:0};
  await page.screenshot({path:path.join(out,'44_cancelled.png')});
  await button('重试').click();
  const retry=page.getByRole('dialog',{name:'重试任务'});
  const next=await postVia(button('创建重试任务',retry),endpoint(id,'/retry'));
  assert.equal(next.parent_job_id,id);
  const newId=next.job_id||next.id;
  const settled=await untilTerminal(newId);
  assert.equal(settled.job.status,'succeeded',JSON.stringify(settled.job.error));
  assert.equal(settled.job.parent_job_id,id);
  const manifest=await read(endpoint(newId,'/manifest'));
  assert.ok(manifest);
  const results=await read(endpoint(newId,'/artifacts'));
  assert.ok(results.items.length>0);
  report.checks.retry={id:newId,parent:id,trail:settled.trail,artifacts:results.items.length};
  await page.getByLabel('筛选任务').fill(newId);
  await page.getByRole('link',{name:'打开计算结果'}).waitFor();
  await page.screenshot({path:path.join(out,'44_retry.png')});
  assert.deepEqual(report.issues,[]);
  report.passed=true;
} finally {
  await writeFile(path.join(out,'task-lifecycle.json'),JSON.stringify(report,null,2));
  await browser.close();
}
