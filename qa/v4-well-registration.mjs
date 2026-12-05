import assert from 'node:assert/strict';
import path from 'node:path';
import { mkdir } from 'node:fs/promises';
import { api, base, openBrowser, saveJSON } from './browser.mjs';

const output = process.argv[2] || 'evidence/v4-r2/well-registration';
await mkdir(output, {recursive:true});
const model = 'yingmai-s04-prior-4ca3eaa0f98c';
const route = `/api/v1/models/${model}/field-files/network?project_id=yingmai`;
const network = await api(route);
const { browser } = await openBrowser();
const page = await browser.newPage({viewport:{width:1600,height:1000}});
const report = {base, model, coordinateStatus:network.coordinate_status, wells:[], issues:[]};
page.on('pageerror',error=>report.issues.push(error.message));
const button = name => page.getByRole('button',{name,exact:true});
const label = name => page.getByLabel(name,{exact:true});
const well = label('查看井位');
const completion = label('选择完井段');
const mode = label('井位坐标模式');
const canvas = page.locator('.v3-work-area canvas[data-role=webgl]');
const plan = page.locator('.v3-well-index-view canvas[data-overlay-paths]');
const inspector = page.locator('.v3-well-selection');

async function selectWell(name, expected) {
  await well.selectOption(name);
  await page.waitForFunction(({name,expected})=>{
    const well=document.querySelector('[aria-label="查看井位"]');
    const completions=document.querySelector('[aria-label="选择完井段"]');
    if(well?.value!==name || !completions)return false;
    return JSON.stringify([...completions.options].map(option=>option.value).filter(Boolean))===JSON.stringify(expected);
  },{name,expected});
}
try {
  await page.goto(`${base}/?project_id=yingmai#v4/05`);
  const login=page.getByRole('button',{name:/^登\s*录$/});
  await login.or(well).first().waitFor();
  if(await login.isVisible())await login.click();
  await well.waitFor();
  assert.equal(await label('当前模型版本').inputValue(),model);
  assert.deepEqual(new Set(await well.locator('option').evaluateAll(options=>options.map(item=>item.value).filter(Boolean))),new Set(network.wells));
  for(const [index,name] of network.wells.entries()) {
    const ids=network.completions.filter(item=>item.well===name).map(item=>item.id);
    assert.ok(ids.length>0);
    await selectWell(name,ids);
    await canvas.waitFor();
    for(const id of ids) {
      await completion.selectOption(id);
      assert.equal(await inspector.getAttribute('data-completion'),id);
      assert.equal(await page.locator('.v3-scene-cell').first().getAttribute('data-selected-members'),'1');
    }
    assert.ok(await button('查看原生体素证据').isEnabled());
    if(index===0)await page.screenshot({path:path.join(output,'05_工程完井图层.png')});
    await mode.selectOption('index');
    await plan.waitFor();
    assert.equal(await plan.getAttribute('data-overlay-paths'),'1');
    await page.getByText('井迹按已登记的 IL／XL 平面坐标显示。垂向基准待核定。',{exact:true}).waitFor();
    if(index===0)await page.screenshot({path:path.join(output,'05_井震平面核对.png')});
    await mode.selectOption('engineering');
    await canvas.waitFor();
    report.wells.push({well:name,completions:ids.length,plan:true});
  }
  await page.evaluate(()=>{location.hash='#v4/11';});
  await page.locator('#page-title').getByText('井节点 W',{exact:true}).waitFor();
  const sample=network.completions[0];
  await selectWell(sample.well,network.completions.filter(item=>item.well===sample.well).map(item=>item.id));
  await completion.selectOption(sample.id);
  await button('查看原生体素证据').click();
  await page.waitForURL(/#v3\/47$/);
  await page.getByRole('button',{name:'返回井节点',exact:true}).click();
  await page.waitForURL(/#v3\/11$/);
  await page.waitForFunction(id=>document.querySelector('[aria-label="选择完井段"]')?.value===id,sample.id);
  assert.equal(report.wells.length,network.wells.length);
  assert.equal(report.wells.reduce((sum,row)=>sum+row.completions,0),network.completions.length);
  report.nativeTrace={completion:sample.id,well:sample.well,roundTrip:true};
  assert.deepEqual(report.issues,[]);
  report.passed=true;
} finally {
  await saveJSON(path.join(output,'well-registration-browser.json'),report);
  await browser.close();
}
