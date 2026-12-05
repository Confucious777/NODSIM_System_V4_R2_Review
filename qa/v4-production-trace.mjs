import assert from 'node:assert/strict';
import path from 'node:path';
import { createHash } from 'node:crypto';
import { mkdir, readFile } from 'node:fs/promises';
import { api, base, openBrowser, saveJSON } from './browser.mjs';
import { readCSV } from '../web/ui-tabular.js';

const output = process.argv[2] || 'evidence/v4-r2/production-trace';
await mkdir(output, {recursive:true});
const model = 'yingmai-s04-prior-4ca3eaa0f98c';
const dataRoute = `/api/v1/models/${model}`;
const report = {base, model, passed:false, checks:[], issues:[]};
const { browser } = await openBrowser();
const page = await browser.newPage({viewport:{width:1600,height:1000},acceptDownloads:true});
page.on('pageerror',error=>report.issues.push(error.message));
const control = name=>page.getByLabel(name,{exact:true});
const button = name=>page.getByRole('button',{name,exact:true});
const dayMillis = 86400000;
const keys = {production:['oil','water','gas'], injection:['inject_water_rate','inject_gas_rate']};

async function select(name, value) {
  await control(name).selectOption(value);
  await page.waitForFunction(()=>document.querySelector('#content .v3-frame') &&
    document.querySelector('#content').getAttribute('aria-busy')!=='true');
  assert.equal(await control(name).inputValue(),value);
}
async function extract() {
  const [file]=await Promise.all([page.waitForEvent('download'),button('导出当前动态').click()]);
  return JSON.parse(await readFile(await file.path(),'utf8'));
}

function decode(value) {
  return value == null || value.trim()==='' ? null : Number(value);
}

function verify(data, expected, role, wells, scope) {
  assert.equal(data.role,role);
  assert.equal(data.scope,scope);
  assert.equal(data.unit,'sm³/d');
  assert.deepEqual(data.wells,wells);
  const dates=[...new Set(expected.map(row=>row.date))].sort();
  assert.deepEqual(data.range,[dates[0],dates.at(-1)]);
  assert.deepEqual(data.records,expected.map(row=>({line:row.line,well:row.well,time:row.date,
    state:row.state.trim().toUpperCase()||null,mode:row.mode,values:Object.fromEntries(keys[role].map(key=>[
      key,role==='production'?decode(row[key]):row.mode===key?decode(row.target):null
    ]))})));
  const validByMetric={};
  for(const key of keys[role]) {
    const byDate=new Map();
    for(const row of expected) {
      if(role==='injection' && row.mode!==key)continue;
      if(!byDate.has(row.date))byDate.set(row.date,[]);
      byDate.get(row.date).push(row);
    }
    let complete=0;
    const comparison=[...byDate].sort(([a],[b])=>a.localeCompare(b)).map(([date,runs])=>{
      const usable=runs.filter(row=>runs.filter(other=>other.well===row.well).length===1)
        .map(row=>decode(role==='production'?row[key]:row.target)).filter(Number.isFinite);
      const aligned = usable.length===wells.length;
      complete+=Number(aligned);
      return {time:date,x:(Date.parse(date)-Date.parse(dates[0]))/dayMillis,count:usable.length,total:wells.length,
        value:aligned?usable.reduce((sum,value)=>sum+value,0):null};
    });
    assert.deepEqual(data.points[key],comparison);
    validByMetric[key]=complete;
  }
  report.checks.push({role,scope,wells,records:expected.length,dateSpan:data.range,validByMetric});
}

try {
  const {model:current}=await api(`${dataRoute}/scientific?project_id=yingmai`);
  const pin=current.artifact_bindings.engineering_control_trace;
  const response=await fetch(`${base}${dataRoute}/field-files/engineering_control_trace?project_id=yingmai`);
  assert.ok(response.ok);
  const raw=Buffer.from(await response.arrayBuffer());
  assert.equal(raw.length,pin.size_bytes);
  assert.equal(createHash('sha256').update(raw).digest('hex'),pin.sha256);
  const rows=readCSV(raw.toString('utf8')).rows;
  assert.ok(rows.every(row=>row.line&&/^\d{4}-\d{2}-\d{2}$/.test(row.date)&&row.well&&row.state));
  report.source={file:pin.relative_path,sha256:pin.sha256,records:rows.length};
  await page.goto(`${base}/?project_id=yingmai#v4/07`);
  const login=page.getByRole('button',{name:/^登\s*录$/});
  await login.or(control('动态汇总范围')).first().waitFor();
  if(await login.isVisible())await login.click();
  await control('工程动态类别').waitFor();
  await select('当前模型版本',model);
  for(const role of Object.keys(keys)) {
    await select('工程动态类别',role);
    const relevant=rows.filter(row=>row.role===role);
    const wells=[...new Set(relevant.map(row=>row.well))].sort();
    await select('动态汇总范围','field');
    const full=await extract();
    assert.equal(full.source.sha256,pin.sha256);
    verify(full,relevant,role,wells,'field');
    await page.getByText('所选范围内无同一时刻覆盖全部井的有效记录。',{exact:true}).first().waitFor({timeout:4000});
    await page.screenshot({path:path.join(output,role==='production'?'07_全区生产缺测.png':'07_全区注入缺测.png')});
    await select('动态汇总范围','single');
    for(const name of wells) {
      await select('筛选井',name);
      const single=await extract();
      assert.equal(single.source.sha256,pin.sha256);
      verify(single,relevant.filter(row=>row.well===name),role,[name],'single');
    }
  }
  assert.equal(report.checks.filter(row=>row.scope==='field').reduce((n,row)=>n+row.records,0),rows.length);
  assert.equal(report.checks.filter(row=>row.scope==='single').reduce((n,row)=>n+row.records,0),rows.length);
  assert.deepEqual(report.issues,[]);
  report.passed=true;
} finally {
  await saveJSON(path.join(output,'production-trace-browser.json'),report);
  await browser.close();
}
