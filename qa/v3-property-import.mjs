import assert from 'node:assert/strict';
import path from 'node:path';
import { mkdir, writeFile } from 'node:fs/promises';
import { base, openBrowser } from './browser.mjs';

if(process.env.NODSIM_V3_WRITE_QA!=='1')throw Error('Use an isolated QA workspace.');
const out=process.argv[2]||'evidence/v3-r1/property-import';
await mkdir(out,{recursive:true});
const {browser}=await openBrowser();
const page=await browser.newPage({viewport:{width:1600,height:1000}});
page.setDefaultTimeout(7500);
const report={base,issues:[],checks:{}};
page.on('pageerror',error=>report.issues.push(error.message));
const prefix=`R1 QA PVT ${Date.now()}`;
const modal=page.getByRole('dialog',{name:'导入工程 CSV',exact:true});
const label=name=>modal.getByLabel(name,{exact:true});
const submit=modal.getByRole('button',{name:'校验并导入',exact:true});
async function open() {
  await page.getByRole('button',{name:'导入工程表',exact:true}).click();
  await modal.waitFor();
  await label('资料用途').selectOption('pvt');
  await label('导入单位').selectOption('MPa,1,mPa.s');
}
async function response() {
  const [response]=await Promise.all([
    page.waitForResponse(item=>item.request().method()==='POST'&&new URL(item.url()).pathname==='/api/v1/projects/yingmai/assets'),
    submit.click()
  ]);
  return response;
}
try {
  await page.goto(`${base}/?project_id=yingmai#v3/06`);
  const login=page.getByRole('button',{name:/登\s*录/});
  if(await login.isVisible())await login.click();
  await page.getByLabel('当前模型版本',{exact:true}).selectOption('yingmai-static');
  await open();
  await label('资产名称（含 .csv）').fill(prefix+' v1.csv');
  await label('CSV 内容').fill('pressure,bo,mu\n20,0,1.5\n21,1.03,1.4');
  const rejected=await response();
  assert.equal(rejected.status(),422);
  await label('CSV 内容').fill('pressure,bo,mu\n20,1.04,1.5\n21,1.03,1.4');
  const stored=await response();
  assert.ok(stored.ok(),await stored.text());
  const first=await stored.json();
  await modal.waitFor({state:'hidden'});
  await open();
  await label('资产名称（含 .csv）').fill(prefix+' v2.csv');
  await label('CSV 内容').fill('pressure,bo,mu\n20,1.045,1.5\n21,1.03,1.4');
  const saved=await response();
  assert.ok(saved.ok(),await saved.text());
  const second=await saved.json();
  assert.notEqual(first.id,second.id);
  assert.notEqual(first.sha256,second.sha256);
  const projects=await page.request.get(`${base}/api/v1/projects/yingmai/assets`);
  const records=(await projects.json()).items.filter(item=>[first.id,second.id].includes(item.id));
  assert.equal(records.length,2);
  assert.equal(records.find(item=>item.id===first.id).sha256,first.sha256);
  await modal.waitFor({state:'hidden'});
  await page.getByLabel('筛选资产',{exact:true}).fill(prefix);
  await page.getByText(prefix+' v2.csv',{exact:true}).first().waitFor();
  await page.screenshot({path:path.join(out,'06_imported.png')});
  report.checks.data={rejection:rejected.status(),records:records.map(({id,sha256,unit})=>({id,sha256,unit}))};
  assert.deepEqual(report.issues,[]);
  report.passed=true;
} finally {
  await writeFile(path.join(out,'property-import.json'),JSON.stringify(report,null,2));
  await browser.close();
}
