import assert from 'node:assert/strict';
import path from 'node:path';
import { mkdir, readFile } from 'node:fs/promises';
import { api, base, openBrowser, saveJSON } from './browser.mjs';
import { readCSV } from '../web/ui-tabular.js';

const output = process.argv[2] || 'evidence/v4-r2/equivalence';
await mkdir(output, {recursive:true});
const {browser} = await openBrowser();
const page = await browser.newPage({viewport:{width:1600,height:1000},acceptDownloads:true});
const report = {base, checks:[], issues:[]};
page.on('pageerror',error=>report.issues.push(error.message));
const label = name=>page.getByLabel(name,{exact:true});
const button = name=>page.getByRole('button',{name,exact:true});

async function checkExport(control, document, records, name) {
  const [file]=await Promise.all([page.waitForEvent('download'),control.click()]);
  await file.saveAs(path.join(output,name));
  const body=await readFile(await file.path(),'utf8');
  const parsed=readCSV(body);
  assert.deepEqual(parsed.columns,document.columns);
  assert.deepEqual(parsed.rows,records.map(row=>Object.fromEntries(
    document.columns.map(field=>[field,row[field]==null?null:String(row[field])]))));
  return parsed.rows.length;
}

try {
  await page.goto(`${base}/?project_id=yingmai#v4/23`);
  const login=page.getByRole('button',{name:/^登\s*录$/});
  await login.or(label('试验工况')).first().waitFor();
  if(await login.isVisible())await login.click();
  await page.locator('#page-title').getByText('等效模型验证',{exact:true}).waitFor();
  await label('同域 ROI').selectOption('fault_track');
  await label('试验轴').selectOption('k');
  for(const [index, condition] of [
    {roi:'fault_track',block:16,axis:'k',mode:'transient'},
    {roi:'fault_track',block:8,axis:'k',mode:'steady'},
  ].entries()) {
    await label('试验分块').selectOption(String(condition.block));
    await label('试验工况').selectOption(condition.mode);
    await label('交换试验比').waitFor();
    await page.getByText('有符号相对误差为 100 × (出口 q* − 基准 q*) / 基准 q*。基准 q* ≤ 1×10⁻⁸ 时留空。',{exact:true}).waitFor();
    const request = name=>api(`/api/v1/data/measurements?${new URLSearchParams({project_id:'yingmai',name,...condition,limit:2000})}`);
    const [schur,comparison] = await Promise.all([request('schur'),request('comparison')]);
    const options = await label('交换试验比').locator('option').all();
    assert.ok(options.length>=2);
    await label('交换试验比').selectOption({index:1});
    const ratio=Number(await label('交换试验比').inputValue());
    const filtered=doc=>doc.rows.filter(row=>row.exchange_trial_ratio===ratio);
    assert.ok(filtered(schur).length && filtered(comparison).length);
    const exportedFlux=await checkExport(button('导出原值'),comparison,filtered(comparison),`23_${index}_出口通量.csv`);
    const exportedTiming=await checkExport(button('CSV'),schur,filtered(schur),`23_${index}_Schur.csv`);
    await page.getByRole('tab',{name:'误差统计',exact:true}).click();
    const result=page.getByRole('tabpanel',{name:'误差统计'});
    await result.getByRole('columnheader',{name:'有符号相对误差 (%)',exact:true}).waitFor();
    assert.equal(await result.locator('tbody tr').count(),exportedFlux);
    report.checks.push({...condition,ratio,exportedFlux,exportedTiming,source:comparison.source});
  }
  await page.screenshot({path:path.join(output,'23_等效模型同工况对照.png')});
  assert.deepEqual(report.issues,[]);
  report.passed=true;
} finally {
  await saveJSON(path.join(output,'equivalence-browser.json'),report);
  await browser.close();
}
