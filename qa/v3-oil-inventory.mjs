import assert from 'node:assert/strict';
import path from 'node:path';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { base, openBrowser } from './browser.mjs';
import { readCSV } from '../web/ui-tabular.js';

const output = process.argv[2] || 'evidence/v3-r1/oil-inventory';
await mkdir(output, {recursive:true});
const {browser} = await openBrowser();
const page = await browser.newPage({viewport:{width:1600,height:1000},acceptDownloads:true});
page.setDefaultTimeout(7500);
const report = {base, checks:{}, issues:[]};
page.on('pageerror',error=>report.issues.push(error.message));
const legacy = JSON.parse(await readFile(process.env.NODSIM_QA_DIAGNOSTICS ??
  'evidence/v4-r2/regression/v3-published-diagnostics/published-diagnostics.json','utf8'));
const {job,model}=legacy.checks['40'];
const jobUrl=`/jobs/${job}/view`;
async function read(endpoint,query={}) {
  const target=new URL(`/api/v1${endpoint}`,base);
  for(const [key,val] of Object.entries({project_id:'yingmai',...query}))target.searchParams.set(key,val);
  const response=await page.request.get(target.href);
  assert.ok(response.ok(),await response.text());
  return response.json();
}
try {
  const ending=await read(jobUrl,{scientific:'oil_inventory'});
  const history=await read(jobUrl,{scientific:'engineering_history'});
  const initial=await read(jobUrl,{scientific:'initial_inventory'});
  const opening=await read(jobUrl,{scientific:'oil_inventory',step:0});
  assert.equal(ending.model_id,model);
  assert.equal(ending.day,history.final_day);
  assert.equal(ending.rows.length,48);
  assert.deepEqual(opening.ranges,ending.ranges);
  assert.equal(ending.ranges.oil_component_sm3[0],0);
  assert.ok(ending.ranges.oil_component_sm3[1]>Math.max(...ending.rows.map(item=>item.oil_component_sm3)));
  assert.deepEqual(ending.rows.map(item=>[item.id,item.oil_component_sm3]),history.node_inventory.map(item=>[item.node,item.final_oil_component_sm3]));
  assert.deepEqual(opening.rows.map(item=>[item.id,item.oil_component_sm3]),initial.rows.map(item=>[item.id,item.oil]));
  const saturated=await read(jobUrl,{scientific:'dynamic',field:'oil',step:0});
  assert.deepEqual(opening.rows.map(item=>item.oil_saturation),opening.rows.map(item=>saturated.objects[item.id].oil));
  const bad=await page.request.get(`${base}/api/v1${jobUrl}?project_id=yingmai&scientific=oil_inventory&step=-1`);
  assert.equal(bad.status(),422);
  report.checks.data={job,model,nodes:ending.rows.length,stepCount:ending.times.length,initialDay:opening.day,finalDay:ending.day};

  await page.goto(`${base}/?project_id=yingmai#v4/40`);
  const login=page.getByRole('button',{name:/登\s*录/});
  if(await login.isVisible())await login.click();
  const label=name=>page.getByLabel(name,{exact:true});
  const tab=name=>page.getByRole('tab',{name,exact:true});
  const button=name=>page.getByRole('button',{name,exact:true});
  const frame=page.locator('.v3-oil-inventory');
  await frame.waitFor();
  assert.equal(await frame.getAttribute('data-step'),String(ending.step));
  const stockRange=JSON.parse(await frame.getAttribute('data-color-range'));
  assert.deepEqual(stockRange,ending.ranges.oil_component_sm3);
  await page.locator('.v3-work-area canvas[data-role=webgl]').waitFor();
  await tab('剩余油统计').click();
  await page.getByRole('columnheader',{name:'油组分库存 (sm³)',exact:true}).waitFor();
  await page.screenshot({path:path.join(output,'40_final_inventory.png')});
  await label('剩余油时间步').fill('0');
  await label('剩余油时间步').press('Enter');
  await page.waitForFunction(()=>document.querySelector('.v3-oil-inventory')?.dataset.step==='0');
  assert.deepEqual(JSON.parse(await frame.getAttribute('data-color-range')),stockRange);
  report.checks.globalScale={range:stockRange,stableAcrossSteps:true};
  await label('剩余油指标').selectOption('oil_saturation');
  await page.waitForFunction(()=>document.querySelector('.v3-oil-inventory')?.dataset.metric==='oil_saturation');
  const maximum=Math.max(...opening.rows.map(item=>item.oil_saturation));
  await label('剩余油筛选下限').fill(String(maximum));
  await button('应用下限').click();
  await tab('富集区列表').click();
  const candidates=page.getByRole('tabpanel',{name:'富集区列表'});
  const matching=opening.rows.filter(item=>item.oil_saturation>=maximum);
  const expected=matching.map(item=>String(item.id)).sort();
  for(const id of expected)await candidates.getByRole('button',{name:id,exact:true}).waitFor();
  assert.deepEqual((await candidates.getByRole('button').allTextContents()).map(text=>text.trim()).sort(),expected);
  await candidates.getByRole('button',{name:expected[0],exact:true}).click();
  const inspector=page.locator('.v3-inspector');
  await inspector.getByText('所选节点',{exact:true}).waitFor();
  await page.screenshot({path:path.join(output,'40_saturation_filter.png')});
  const [file]=await Promise.all([page.waitForEvent('download'),button('导出当前时刻').click()]);
  const result=JSON.parse(await readFile(await file.path(),'utf8'));
  assert.equal(result.day,opening.day);
  assert.equal(result.metric,'oil_saturation');
  assert.equal(result.filter.minimum,maximum);
  assert.deepEqual(result.rows.map(item=>String(item.id)).sort(),expected);
  assert.equal(result.color_range_basis,'published_task');
  const [csvFile]=await Promise.all([page.waitForEvent('download'),button('导出剩余油 CSV').click()]);
  await csvFile.saveAs(path.join(output,'40_filtered.csv'));
  const csv=readCSV(await readFile(path.join(output,'40_filtered.csv'),'utf8')).rows;
  assert.deepEqual(csv.map(row=>row.node_id).sort(),expected);
  for(const row of csv) {
    const item=opening.rows.find(item=>String(item.id)===row.node_id);
    assert.deepEqual([Number(row.oil_component_sm3),Number(row.oil_saturation),Number(row.pv_m3)],
      [item.oil_component_sm3,item.oil_saturation,item.pv_m3]);
    assert.deepEqual([row.selected_metric,row.unit,row.network_sha256],['oil_saturation','1',opening.network_sha256]);
  }
  report.checks.browser={metric:result.metric,step:result.step,unit:result.unit,selected:expected[0],filtered:expected.length,csvVerified:true};
  await page.evaluate(()=>{location.hash='#v4/48';});
  const dynamic=page.locator('.v3-work-area [data-day]');
  await dynamic.waitFor();
  const middle=Math.floor(ending.times.length/2);
  await label('计算时间步').evaluate((slider,index)=>{slider.value=String(index);slider.dispatchEvent(new Event('change',{bubbles:true}));},middle);
  await page.waitForFunction(day=>document.querySelector('.v3-work-area [data-day]')?.dataset.day===String(day),ending.times[middle]);
  await button('查看同刻油组分库存').click();
  await page.waitForURL(/#v4\/40$/);
  await page.waitForFunction(step=>document.querySelector('.v3-oil-inventory')?.dataset.step===String(step),middle);
  assert.equal(await label('剩余油计算任务').inputValue(),job);
  assert.equal(await label('剩余油指标').inputValue(),'oil_component_sm3');
  report.checks.linked={step:middle,day:ending.times[middle]};
  const inventoryMatcher=url=>url.searchParams.get('scientific')==='oil_inventory';
  let corruption='missing';
  await page.route(inventoryMatcher,async intercepted=>{
    const response=await intercepted.fetch();
    const payload=await response.json();
    if(corruption==='missing') {
      payload.rows[0].oil_component_sm3=null;
      payload.total_oil_component_sm3=null;
    } else payload.rows[0].oil_component_sm3=-10;
    await intercepted.fulfill({response,json:payload});
  });
  await button('刷新').click();
  await frame.waitFor();
  await tab('剩余油统计').click();
  await page.getByText('库存有效节点',{exact:true}).waitFor();
  const summary=await page.getByRole('tabpanel',{name:'剩余油统计'}).innerText();
  assert.ok(summary.includes('47 / 48'));
  await tab('富集区列表').click();
  assert.equal(await page.getByRole('tabpanel',{name:'富集区列表'}).getByRole('button',{name:String(opening.rows[0].id),exact:true}).count(),0);
  corruption='negative';
  await button('刷新').click();
  await page.getByText(/油组分库存或饱和度无效/).waitFor();
  assert.equal(await frame.count(),0);
  await page.unroute(inventoryMatcher);
  report.checks.validation={missingNotZero:true,negativeRejected:true};
  assert.deepEqual(report.issues,[]);
  report.passed=true;
} finally {
  await writeFile(path.join(output,'oil-inventory.json'),JSON.stringify(report,null,2));
  await browser.close();
}
