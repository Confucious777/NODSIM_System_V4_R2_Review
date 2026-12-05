import assert from 'node:assert/strict';
import path from 'node:path';
import { mkdir,readFile,writeFile } from 'node:fs/promises';
import { api,base,openBrowser } from './browser.mjs';
import { byId } from '../web/v3-catalog.js';
import { readCSV } from '../web/ui-tabular.js';

const output=process.argv[2]||'evidence/v4-r2/dynamic-contract';
await mkdir(output,{recursive:true});
const job='job-78825d56e3b749ce';
const url=`/api/v1/jobs/${job}/view`;
const {browser}=await openBrowser();
const page=await browser.newPage({viewport:{width:1600,height:1000},acceptDownloads:true});
page.setDefaultTimeout(7500);
const report={base,job,checks:{},issues:[]};
page.on('pageerror',error=>report.issues.push(error.message));
const label=name=>page.getByLabel(name,{exact:true});
const button=name=>page.getByRole('button',{name,exact:true});
const slider=label('计算时间步');
const state=()=>slider.inputValue();
const request=(field,step)=>urlObject=>urlObject.pathname===url&&urlObject.searchParams.get('scientific')==='dynamic'&&
  urlObject.searchParams.get('field')===field&&(step==null||urlObject.searchParams.get('step')===String(step));
const frame=(field,step)=>api(`${url}?project_id=yingmai&scientific=dynamic&field=${field}&step=${step}`);
const choose=step=>slider.evaluate((input,step)=>{input.value=String(step);input.dispatchEvent(new Event('change',{bubbles:true}));},step);
const waitStep=step=>page.waitForFunction(step=>document.querySelector('[aria-label="计算时间步"]')?.value===String(step),step);
const capture=name=>page.screenshot({path:path.join(output,`${name}.png`)});
const hasDay=day=>page.waitForFunction(day=>document.querySelector('.v3-work-area [data-day]')?.dataset.day===String(day),day);
const toast='动态场数值、色标或数组轴不符合登记契约。';

try {
  const [basePressure,stepPressure,stepWater]=await Promise.all([frame('pressure',0),frame('pressure',1),frame('water',1)]);
  assert.equal(basePressure.missing_count,0);
  assert.ok(basePressure.times.length>5000);
  assert.deepEqual(stepWater.range,[0,1]);
  await page.goto(`${base}/?project_id=yingmai#v4/48`);
  const login=page.getByRole('button',{name:/登\s*录/});
  if(await login.isVisible())await login.click();
  await slider.waitFor();
  assert.equal(await state(),'0');
  for(const sample of [
    {field:'water',trace:stepWater,patch:trace=>{trace.objects['0'].water=2;}},
    {field:'pressure',trace:stepPressure,patch:trace=>{trace.objects['0'].pressure=String(trace.objects['0'].pressure);}},
    {field:'pressure',trace:stepPressure,patch:trace=>{trace.scene.legend.max+=1;}},
    {field:'pressure',trace:stepPressure,patch:trace=>{trace.range[1]+=1;trace.scene.legend.max=trace.range[1];},
      name:'changedRange'},
    {field:'pressure',trace:stepPressure,patch:trace=>{trace.scene.axes=['IL','XL','k'];trace.scene.domain='native_index';},
      name:'mixedCoordinates'},
    {field:'pressure',trace:stepPressure,patch:trace=>{trace.scene.layers[0].xyz[0]+=1;},name:'shiftedGeometry'},
    {field:'pressure',trace:stepPressure,patch:trace=>{
      const target=trace.scene.layers.find(layer=>layer.ids.length>=2);
      target.ids[1]=target.ids[0];
    },name:'duplicateObject'},
    {field:'water',trace:stepWater,patch:trace=>{
      const original=trace.objects['0'].water;
      trace.objects['0'].water=original>.5?0:1;
    },name:'saturationClosure'},
  ]) {
    const test=structuredClone(sample.trace);
    sample.patch(test);
    const match=request(sample.field,1);
    await page.route(match,route=>route.fulfill({status:200,json:test}));
    const bad=page.waitForResponse(item=>match(new URL(item.url())));
    await choose(1);
    await bad;
    await page.getByText(toast,{exact:true}).first().waitFor();
    await waitStep(0);
    await hasDay(basePressure.times[0]);
    await page.unroute(match);
    if(sample.name)(report.checks.extendedFrameCases??=[]).push(sample.name);
  }
  assert.equal(report.checks.extendedFrameCases.length,5);
  report.checks.invalidFrame={waterAboveOne:'rejected',stringPressure:'rejected',legendMismatch:'rejected',displayedStep:0};
  const missing=structuredClone(stepPressure);
  missing.objects['0'].pressure=null;
  missing.missing_count=1;
  missing.scene.legend.missing_count=1;
  const match=request('pressure',1);
  await page.route(match,route=>route.fulfill({status:200,json:missing}));
  await choose(1);
  await hasDay(stepPressure.times[1]);
  await label('动态储集单元').selectOption('0');
  await page.getByRole('tab',{name:'单元状态',exact:true}).click();
  await page.locator('.v3-results').getByText('无有效值',{exact:true}).waitFor();
  const [settings]=await Promise.all([page.waitForEvent('download'),button('导出视窗配置').click()]);
  const metadata=JSON.parse(await readFile(await settings.path(),'utf8'));
  assert.equal(metadata.fields.find(field=>field.key==='pressure').missing_count,1);
  assert.deepEqual(metadata.fields.find(field=>field.key==='pressure').range,basePressure.range);
  assert.equal(metadata.day,stepPressure.times[1]);
  async function checkNodeCSV(step, pressure, outputName) {
    const [download]=await Promise.all([page.waitForEvent('download'),button('导出当前帧节点 CSV').click({timeout:4000})]);
    const raw=await readFile(await download.path(),'utf8');
    const {rows}=readCSV(raw);
    const phases=await Promise.all(['water','oil','gas'].map(key=>frame(key,step)));
    const known=Object.values(pressure.objects).filter(record=>Number.isSafeInteger(record.id));
    const expected=new Map(known.map(record=>[record.id,record]));
    assert.equal(rows.length,expected.size);
    for(const row of rows) {
      const id=Number(row.节点ID);
      const record=expected.get(id);
      assert.ok(record);
      assert.equal(row.来源任务,job);
      assert.equal(row.模型版本,pressure.model_id);
      assert.equal(row.网络SHA256,pressure.network_sha256);
      assert.equal(row.坐标域,pressure.scene.domain);
      assert.equal(Number(row.步序),step);
      assert.equal(Number(row.时间_d),pressure.times[step]);
      assert.deepEqual(['X (m)','Y (m)','Z (m)'].map(axis=>Number(row[axis])),record.xyz);
      for(const [key,column,object] of [['pressure','pressure_MPa',pressure],...phases.map(record=>[record.field,`${record.field}_1`,record])]) {
        assert.equal(row[column]===null?null:Number(row[column]),object.objects[id][key]);
      }
      expected.delete(id);
    }
    assert.equal(expected.size,0);
    if(outputName)await writeFile(path.join(output,outputName),raw);
    return rows.length;
  }
  report.checks.missingNodeCsv={step:1,rows:await checkNodeCSV(1,missing),testedWithControlledMissingData:true};
  await capture('48_单点缺失标识');
  await page.unroute(match);
  report.checks.missingNode={field:'pressure',id:0,missing:1,range:basePressure.range,day:metadata.day};

  const seriesRoute=urlObject=>urlObject.pathname===url&&urlObject.searchParams.get('scientific')==='node_series'&&
    urlObject.searchParams.get('field')==='pressure'&&urlObject.searchParams.get('node')==='1';
  const sourceSeries=await api(`${url}?project_id=yingmai&scientific=node_series&field=pressure&node=1`);
  assert.ok(sourceSeries.rows.length>3);
  const malformed=structuredClone(sourceSeries);
  malformed.rows[1]=malformed.rows[0];
  await page.route(seriesRoute,route=>route.fulfill({status:200,json:malformed}));
  await page.getByRole('tab',{name:'时间曲线',exact:true}).click();
  await label('动态储集单元').selectOption('1');
  await page.getByText('节点曲线与当前模型、任务或变量不一致。',{exact:true}).waitFor();
  assert.equal(await page.locator('.v3-dynamic-series .chartcard').count(),0);
  await page.unroute(seriesRoute);
  report.checks.seriesDuplicateRejected=true;

  const gate=request('pressure',2);
  let release;
  let requested=0;
  const hold=new Promise(resolve=>{release=resolve;});
  await page.route(gate,async route=>{requested++;await hold;await route.continue().catch(()=>{});});
  try {
    const pending=page.waitForRequest(item=>gate(new URL(item.url())));
    await choose(2);
    await pending;
    const canceled=page.waitForEvent('requestfailed',{predicate:item=>gate(new URL(item.url()))});
    await choose(3);
    await canceled;
    await hasDay(basePressure.times[3]);
  } finally {release();await page.unroute(gate);}
  report.checks.samePageSeek={held:2,displayed:3,obsoleteRequestAborted:true};

  const slow=request('pressure',4);
  let continuePlayback;
  const waitSlow=new Promise(resolve=>{continuePlayback=resolve;});
  await page.route(slow,async route=>{requested++;await waitSlow;await route.continue().catch(()=>{});});
  try {
    const pending=page.waitForRequest(item=>slow(new URL(item.url())));
    await button('播放').click();
    await pending;
    await page.waitForTimeout(1250);
    assert.equal(requested,2);
    assert.equal(await state(),'3');
    continuePlayback();
    await hasDay(basePressure.times[4]);
    await button('暂停').click();
  } finally {continuePlayback();await page.unroute(slow);}
  report.checks.slowPlayback={first:3,displayed:4,requestsForSlowFrame:requested-1};
  report.checks.verifiedFrameCsv={step:4,rows:await checkNodeCSV(4,await frame('pressure',4),'48_实测节点帧.csv'),fields:4};

  await page.evaluate(()=>{location.hash='#v4/31';});
  await page.locator('#page-title').getByText(byId['31'].title,{exact:true}).waitFor();
  const variable=label('饱和度变量');
  await variable.waitFor();
  assert.deepEqual(await variable.locator('option').evaluateAll(nodes=>nodes.map(option=>option.value)),['water','oil','gas']);
  const gasMissing=request('gas');
  await page.route(gasMissing,route=>route.fulfill({status:404,json:{code:'SCIENTIFIC_FIELD_MISSING',message:'任务未发布该变量'}}));
  await variable.selectOption('gas');
  await page.getByText('所选变量缺失',{exact:true}).waitFor();
  await variable.selectOption('water');
  await page.locator('.v3-work-area canvas[data-role=webgl]').waitFor();
  assert.equal(await variable.inputValue(),'water');
  await page.unroute(gasMissing);
  await capture('31_缺失变量后切换有效相态');
  report.checks.saturationRecovery={gas:'missing',water:'loaded',pressureInSelector:false};

  await page.evaluate(()=>{location.hash='#v4/30';});
  await page.locator('#page-title').getByText(byId['30'].title,{exact:true}).waitFor();
  await page.locator('.v3-well-series .chartcard').waitFor();
  const well=label('结果井');
  const targetWell=await well.locator('option').nth(1).getAttribute('value');
  const forwardRoute=address=>address.pathname===url&&address.searchParams.get('scientific')==='forward'&&
    address.searchParams.get('well')===targetWell;
  const actualWell=await api(`${url}?project_id=yingmai&scientific=forward&well=${encodeURIComponent(targetWell)}`);
  const otherName=await well.locator('option').first().getAttribute('value');
  const otherWell=await api(`${url}?project_id=yingmai&scientific=forward&well=${encodeURIComponent(otherName)}`);
  for(const payload of [{...actualWell,rows:'malformed'}, {...actualWell,job_id:'wrong-task'},{...otherWell,well:otherName}]) {
    await page.route(forwardRoute,route=>route.fulfill({status:200,json:payload}));
    await well.selectOption(targetWell);
    await page.locator('.v3-well-series').getByText('井曲线与当前模型、任务或时间轴不一致。',{exact:true}).waitFor();
    assert.equal(await page.locator('.v3-well-series .chartcard').count(),0);
    await page.unroute(forwardRoute);
    await well.selectOption({index:0});
    await page.locator('.v3-well-series .chartcard').waitFor();
  }
  await well.selectOption(targetWell);
  await page.locator('.v3-well-series .chartcard').getByRole('heading',{name:`${targetWell} · 逐井相量`,exact:true}).waitFor();
  const fullExport=page.locator('.v3-well-series').getByRole('button',{name:'导出逐井全量 CSV',exact:true});
  const [file]=await Promise.all([page.waitForEvent('download'),fullExport.click()]);
  const raw=await readFile(await file.path(),'utf8');
  const {rows}=readCSV(raw);
  assert.equal(rows.length,actualWell.step_count);
  for(const [index,row] of rows.entries()) {
    assert.equal(row.井名,targetWell);
    assert.equal(row.来源任务,job);
    assert.equal(row.模型版本,actualWell.model_id);
    assert.equal(row.网络SHA256,actualWell.axes.network_sha256);
    assert.equal(row.井控模式,actualWell.rows[index].mode);
    const quantities=[['时间_d','day'],['井底压力_MPa','bhp'],['油相_sm3_d','oil'],['水相_sm3_d','water'],['气相_sm3_d','gas'],
      ['累计产油_sm3','oil_produced'],['累计产水_sm3','water_produced'],['累计产气_sm3','gas_produced'],
      ['累计注油_sm3','oil_injected'],['累计注水_sm3','water_injected'],['累计注气_sm3','gas_injected']];
    for(const [column,key] of quantities) {
      assert.equal(row[column]===''?null:Number(row[column]),actualWell.rows[index][key]);
    }
  }
  await writeFile(path.join(output,'30_逐井全量CSV.csv'),raw);
  report.checks.wellSeries={well:targetWell,rejected:['invalid_rows','wrong_task','wrong_well'],recovered:true,
    fullExportRows:rows.length,networkSha256:actualWell.axes.network_sha256};
  const chartCard=page.locator('.v3-well-series .chartcard');
  const [svgDownload]=await Promise.all([page.waitForEvent('download'),chartCard.getByRole('button',{name:'SVG',exact:true}).click()]);
  const svg=await readFile(await svgDownload.path(),'utf8');
  const figureData=await page.evaluate(text=>{
    const doc=new DOMParser().parseFromString(text,'image/svg+xml');
    return {metadata:JSON.parse(doc.querySelector('metadata').textContent),paths:doc.querySelectorAll('path').length};
  },svg);
  assert.ok(figureData.paths>=3);
  assert.equal(figureData.metadata.source.源任务,job);
  assert.equal(figureData.metadata.source.井名,targetWell);
  assert.equal(figureData.metadata.source.网络SHA256,actualWell.axes.network_sha256);
  assert.equal(figureData.metadata.source.全量时间步,actualWell.step_count);
  await writeFile(path.join(output,'30_逐井相量.svg'),svg);
  const [preview]=await Promise.all([page.waitForEvent('popup'),chartCard.getByRole('button',{name:'PDF',exact:true}).click()]);
  await preview.getByRole('button',{name:'打印／另存为 PDF',exact:true}).waitFor();
  assert.equal(JSON.parse(await preview.locator('svg > metadata').textContent()).source.源任务,job);
  const pdf=await preview.pdf({path:path.join(output,'30_逐井相量.pdf'),preferCSSPageSize:true,printBackground:true});
  assert.equal(pdf.subarray(0,5).toString(),'%PDF-');
  await preview.close();
  report.checks.wellFigures={task:job,well:targetWell,curveCount:figureData.metadata.series.length,svg:true,pdf:true};

  await page.evaluate(()=>{location.hash='#v4/27';});
  await page.locator('#page-title').getByText(byId['27'].title,{exact:true}).waitFor();
  const closureTab=page.getByRole('tab',{name:'饱和度检查',exact:true});
  const altered=request('oil',0);
  const alteredFrame=await frame('oil',0);
  alteredFrame.objects['0'].oil=alteredFrame.objects['0'].oil>.5?0:1;
  await page.route(altered,route=>route.fulfill({status:200,json:alteredFrame}));
  await closureTab.click();
  await page.locator('.v3-results').getByText('初始饱和度与当前任务的相态或数组轴不一致。',{exact:true}).waitFor();
  await page.unroute(altered);
  await page.getByRole('tab',{name:'初始状态表',exact:true}).click();
  await closureTab.click();
  const table=page.getByRole('tabpanel', {name:'饱和度检查'});
  await table.getByRole('columnheader',{name:'闭合差',exact:true}).waitFor();
  assert.equal(await table.locator('tbody tr').count(),basePressure.scene.counts.nodes);
  report.checks.initialClosure={invalidRejected:true,nodes:basePressure.scene.counts.nodes};
  assert.deepEqual(report.issues,[]);
  report.passed=true;
} finally {
  await writeFile(path.join(output,'dynamic-contract-report.json'),JSON.stringify(report,null,2));
  await browser.close();
}
