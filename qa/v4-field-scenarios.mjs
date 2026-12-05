import assert from 'node:assert/strict';
import path from 'node:path';
import { mkdir, readFile } from 'node:fs/promises';
import { api, base, openBrowser, saveJSON } from './browser.mjs';

const output=process.argv[2]??'evidence/v4-r2/field-scenarios';
await mkdir(output,{recursive:true});
const model='yingmai-s04-prior-4ca3eaa0f98c';
const source=await api(`/api/v1/models/${model}/research?project_id=yingmai`);
const {browser}=await openBrowser();
const page=await browser.newPage({viewport:{width:1600,height:1000},acceptDownloads:true});
page.setDefaultTimeout(7500);
const report={base,model,job:source.job_id,scope:source.scope,checks:{},issues:[],passed:false};
page.on('pageerror',error=>report.issues.push(error.message));
const button=name=>page.getByRole('button',{name,exact:true});
const label=name=>page.getByLabel(name,{exact:true});
const dock=page.locator('.v3-results');
const charts=page.locator('.v3-work-area .chartcard');
async function exportComparison() {
  const [file]=await Promise.all([page.waitForEvent('download'),button('导出方案对比').click()]);
  return JSON.parse(await readFile(await file.path(),'utf8'));
}
try {
  await page.goto(`${base}/?project_id=yingmai#v4/43`);
  const login=page.getByRole('button',{name:/^登\s*录$/});
  await login.or(label('对比指标')).first().waitFor();
  if(await login.isVisible())await login.click();
  await page.getByRole('heading',{name:'累计产油趋势',exact:true}).waitFor();
  const comparison=await exportComparison();
  assert.equal(comparison.selection.rows[0].day,0,'Forecast days should start at the restart');
  assert.equal(comparison.selection.rows.at(-1).day,90);
  assert.deepEqual(comparison.selection.seriesIds,['A','B','C']);
  assert.equal(comparison.history_end_day,5645);
  report.checks.timeline={from:0,to:90,cutoff:comparison.history_end_day};
  const colors=await charts.first().locator('.legend i').evaluateAll(nodes=>nodes.map(node=>node.style.getPropertyValue('--series-color')));
  await label('对比指标').selectOption('water_cut');
  await page.getByRole('heading',{name:'含水率趋势',exact:true}).waitFor();
  assert.deepEqual(await charts.first().locator('.legend i').evaluateAll(nodes=>nodes.map(node=>node.style.getPropertyValue('--series-color'))),colors);
  for(const plot of await charts.all()) {
    assert.deepEqual(await plot.locator('svg [data-axis-tick="y"]').allTextContents(),['0','25','50','75','100']);
  }
  const cut=await exportComparison();
  assert.equal(cut.selection.unit,'%');
  assert.ok(cut.selection.rows.every(row=>['A','B','C'].every(id=>row[id]===0||row[id]===null)));
  assert.ok(cut.selection.rows.some(row=>row.A===0),'Zero observed at a positive liquid rate must remain numeric');
  assert.ok(cut.series.every(item=>/^[a-f0-9]{64}$/.test(item.source?.sha256)));
  report.checks.waterCut={values:cut.selection.rows.length,colors};
  await page.screenshot({path:path.join(output,'43_field_water_cut.png')});
  await label('对比指标').selectOption('oil_per_water');
  await page.getByText('所选时段累计注水为零，单位注水产油量留空。',{exact:true}).waitFor();
  const efficiency=await exportComparison();
  assert.ok(efficiency.selection.rows.every(row=>['A','B','C'].every(id=>row[id]===null)));
  assert.deepEqual(efficiency.selection.totals,{A:null,B:null,C:null});
  assert.equal(await charts.count(),0);
  await dock.getByRole('tab',{name:'方案指标',exact:true}).click();
  assert.ok((await dock.innerText()).includes('—'));
  report.checks.zeroInjection={status:'undefined',allMissing:true};
  assert.deepEqual(report.issues,[]);
  report.passed=true;
} finally {
  await saveJSON(path.join(output,'browser-report.json'),report);
  await browser.close();
}
