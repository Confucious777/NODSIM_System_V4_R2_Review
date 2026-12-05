import assert from 'node:assert/strict';
import path from 'node:path';
import { mkdir, readFile } from 'node:fs/promises';
import { base, openBrowser, saveJSON } from './browser.mjs';

const output=process.argv[2]??'evidence/v4-r2/history-iterations';
await mkdir(output,{recursive:true});
const audit=JSON.parse(await readFile(path.join(output,'source-audit.json'),'utf8'));
assert.equal(audit.scope,'synthetic');
const {browser}=await openBrowser();
const page=await browser.newPage({viewport:{width:1600,height:1000},acceptDownloads:true});
page.setDefaultTimeout(7500);
const report={base,task:audit.task,model:audit.model,scope:audit.scope,checks:[],issues:[],passed:false};
page.on('pageerror',error=>report.issues.push(error.message));
const label=name=>page.getByLabel(name,{exact:true});
const dock=page.locator('.v3-results');
const tab=dock.getByRole('tab',{name:'迭代分位',exact:true});
const windowPicker=label('同化观测窗口');
const exportButton=dock.getByRole('button',{name:'导出逐轮分位原值',exact:true});
const readNumber=(actual,expected)=>{
  if(expected===null)assert.equal(actual,null);
  else assert.ok(Number.isFinite(actual)&&Math.abs(actual-expected)<1e-12*Math.max(1,Math.abs(expected)));
};
async function exportWindow() {
  const [file]=await Promise.all([page.waitForEvent('download'),exportButton.click()]);
  return JSON.parse(await readFile(await file.path(),'utf8'));
}
try {
  await page.goto(`${base}/?project_id=yingmai#v4/35`);
  const login=page.getByRole('button',{name:/^登\s*录$/});
  await login.or(label('当前模型版本')).first().waitFor();
  if(await login.isVisible())await login.click();
  await label('当前模型版本').selectOption(audit.model);
  await label('拟合任务').selectOption(audit.task);
  await label('不确定性区间').selectOption('90');
  const well=audit.window_checks[0].well;
  await label('拟合井').selectOption(well);
  for(const variable of ['oil_rate','water_rate','gas_rate','water_cut']) {
    await label('不确定性指标').selectOption(variable);
    await tab.click();
    const candidates=audit.window_checks.filter(row=>row.well===well&&row.variable===variable);
    const sample=candidates[0];
    assert.ok(sample);
    await windowPicker.selectOption(String(sample.ids[0]));
    await exportButton.waitFor();
    await dock.getByText('合成算例',{exact:true}).waitFor();
    assert.equal(await dock.locator('svg [data-band="iteration"]').count(),1);
    const labels=await dock.locator('svg [data-axis-tick]').evaluateAll(nodes=>{
      const axes={x:[],y:[]};
      for(const node of nodes)axes[node.dataset.axisTick].push(node.textContent);
      return axes;
    });
    assert.deepEqual(labels.x,Array.from({length:audit.rounds},(_,i)=>String(i)));
    assert.equal(new Set(labels.y).size,5,'Numeric tick labels must distinguish narrow ranges');
    const payload=await exportWindow();
    assert.equal(payload.sourceJob,audit.task);
    assert.equal(payload.arraySha256,audit.sha256);
    assert.equal(payload.scope,'synthetic');
    assert.equal(payload.variable,variable);
    assert.equal(payload.unit,sample.unit);
    assert.equal(payload.memberCount,audit.members);
    assert.deepEqual(payload.observations.map(row=>row.row_id),sample.ids);
    assert.equal(payload.rows.length,audit.rounds);
    for(const [index,row] of payload.rows.entries()) {
      const expected=sample.rows[index];
      assert.deepEqual([row.iteration,row.count],[expected.iteration,expected.count]);
      for(const field of ['lower','median','upper','observation'])readNumber(row[field],expected[field]);
    }
    report.checks.push({variable,well,observations:sample.ids,rounds:audit.rounds});
  }
  const resize=page.getByRole('button',{name:'调整结果面板高度',exact:true});
  for(let i=0;i<13;i++)await resize.press('ArrowUp');
  await dock.locator('.chartcard').scrollIntoViewIfNeeded();
  await page.screenshot({path:path.join(output,'35_迭代分位.png')});
  assert.deepEqual(report.issues,[]);
  report.passed=true;
} finally {
  await saveJSON(path.join(output,'browser-report.json'),report);
  await browser.close();
}
