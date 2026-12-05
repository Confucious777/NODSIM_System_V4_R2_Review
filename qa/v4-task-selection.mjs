import assert from 'node:assert/strict';
import path from 'node:path';
import {mkdir} from 'node:fs/promises';
import {api,base,openBrowser,saveJSON} from './browser.mjs';

const output=process.argv[2]??'evidence/v4-r2/task-selection';
await mkdir(output,{recursive:true});
const projects=(await api('/api/v1/projects')).items;
const other=projects.find(item=>item.id!=='yingmai'&&item.status!=='archived');
assert.ok(other,'Run with the isolated multi-project fixture');
const jobs=(await api('/api/v1/jobs?project_id=yingmai')).items;
const candidate=jobs.find(job=>job.status==='failed');
assert.ok(candidate,'Run with the isolated task lifecycle fixture');
const failed=await api(`/api/v1/jobs/${candidate.id}`);
assert.ok(failed.request_hash);
const events=(await api(`/api/v1/jobs/${failed.id}/events`)).items;
assert.ok(events.length);
const {browser}=await openBrowser();
const page=await browser.newPage({viewport:{width:1600,height:1000}});
page.setDefaultTimeout(7500);
const dock=page.locator('.v3-results');
const filter=page.getByLabel('任务状态',{exact:true});
const search=page.getByLabel('筛选任务',{exact:true});
const report={base,project:'yingmai',checks:{},issues:[],passed:false};
page.on('pageerror',error=>report.issues.push(error.message));
async function snapshot() {
  await dock.getByRole('tab',{name:'配置快照',exact:true}).click();
  await dock.getByText(failed.id,{exact:true}).waitFor();
  await dock.getByText(failed.request_hash,{exact:true}).waitFor();
}
try {
  await page.goto(`${base}/?project_id=yingmai#v4/44`);
  const login=page.getByRole('button',{name:/^登\s*录$/});
  await login.or(search).first().waitFor();
  if(await login.isVisible())await login.click();
  await filter.selectOption('failed');
  await search.fill(failed.id);
  await snapshot();
  await page.reload();
  assert.equal(await filter.inputValue(),'failed');
  assert.equal(await search.inputValue(),failed.id);
  await snapshot();
  await dock.getByRole('tab',{name:'运行日志',exact:true}).click();
  await dock.getByText(failed.id,{exact:true}).first().waitFor();
  assert.ok(await dock.locator('tbody tr').count()>0);
  await page.screenshot({path:path.join(output,'44_restored_task.png')});
  await page.goto(`${base}/?project_id=${encodeURIComponent(other.id)}#v4/44`);
  assert.equal(await search.inputValue(),'');
  assert.equal(await filter.inputValue(),'all');
  await page.goto(`${base}/?project_id=yingmai#v4/44`);
  assert.equal(await search.inputValue(),failed.id);
  await snapshot();
  const artifact=(await api('/api/v1/projects/yingmai/results')).items.find(item=>item.role==='solver_axes');
  assert.ok(artifact&&artifact.job_id!==failed.id);
  await page.evaluate(()=>{location.hash='#v4/45';});
  await page.getByLabel('成果筛选',{exact:true}).fill(artifact.sha256);
  await dock.getByRole('tab',{name:'来源记录',exact:true}).click();
  await dock.getByRole('button',{name:'查看生成任务',exact:true}).click();
  await page.waitForURL(/#v4\/44$/);
  assert.equal(await search.inputValue(),'');
  assert.equal(await filter.inputValue(),'all');
  await dock.getByRole('tab',{name:'配置快照',exact:true}).click();
  await dock.getByText(artifact.job_id,{exact:true}).waitFor();
  report.checks={task:failed.id,requestHash:failed.request_hash,events:events.length,reloaded:true,partitionedByProject:true,
    sourceTaskOpened:artifact.job_id};
  assert.deepEqual(report.issues,[]);
  report.passed=true;
} finally {
  await saveJSON(path.join(output,'browser-report.json'),report);
  await browser.close();
}
