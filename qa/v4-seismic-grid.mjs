import assert from 'node:assert/strict';
import path from 'node:path';
import { mkdir, readFile } from 'node:fs/promises';
import { api, base, instrument, openBrowser, saveJSON } from './browser.mjs';
import { byId } from '../web/v3-catalog.js';

const output = process.argv[2] || 'evidence/v4-r2/seismic-grid';
await mkdir(output, {recursive:true});
const fieldIds = 'DFCVPMIR'.split('');
const data = (resource,params={}) => api(`/api/v1/data/${resource}?${new URLSearchParams({project_id:'yingmai',...params})}`);
const headers = new Map(await Promise.all(fieldIds.map(async id => [id,await data('attribute',{attr:id})])));
const { browser, env } = await openBrowser();
const { page, events, requests, stage } = await instrument(browser,[1600,1000]);
const report = {base,environment:env,checks:{'03':[],'04':[],'08':[]}};
const label = name=>page.getByLabel(name,{exact:true});
const button = name=>page.getByRole('button',{name,exact:true});
const area = page.locator('.v3-work-area');

async function ready() {
  await page.waitForFunction(()=>document.querySelector('#content .v3-frame') &&
    document.querySelector('#content').getAttribute('aria-busy')!=='true',undefined,{timeout:30000});
}
async function open(id) {
  await page.evaluate(id=>{location.hash=`#v4/${id}`;},id);
  await page.locator('#page-title').getByText(byId[id].title,{exact:true}).waitFor();
  await ready();
}
async function attribute(control, id) {
  await label(control).selectOption(id);
  await ready();
  assert.equal(await label(control).inputValue(),id);
}
async function capture(name) {await page.screenshot({path:path.join(output,name+'.png')});}
async function exported(name) {
  const [file]=await Promise.all([page.waitForEvent('download'),button(name).click()]);
  return JSON.parse(await readFile(await file.path(),'utf8'));
}

try {
  await page.goto(`${base}/?project_id=yingmai#v4/03`);
  const login=page.getByRole('button',{name:/^登\s*录$/});
  await login.or(label('属性体')).first().waitFor();
  if(await login.isVisible())await login.click();
  await label('属性体').waitFor();
  for(const id of fieldIds) {
    stage('03-'+id);
    await attribute('属性体',id);
    const canvas=area.locator('canvas[data-role=webgl]');
    await canvas.waitFor();
    await page.waitForFunction(()=>{
      const target=document.querySelector('.v3-work-area canvas[data-role=webgl]');
      const stats=target&&globalThis.__nodsimBrowserQA.canvas(target);
      return stats?.glType==='webgl2'&&!stats.lost&&stats.firstGeometryAt!==null;
    });
    const meta=headers.get(id);
    const expected=[meta.fixed.inline,meta.fixed.crossline,meta.fixed.horizontal];
    assert.deepEqual(await Promise.all(['Inline','Crossline','水平'].map(async name=>Number(await label(name).inputValue()))),expected);
    report.checks['03'].push({id,indices:expected,webgl2:true});
    if(id==='D')await capture('03_D原生切片');
  }
  await open('04');
  for(const id of fieldIds) {
    stage('04-'+id);
    await attribute('属性体',id);
    const meta=headers.get(id);
    const fixed=[meta.fixed.inline,meta.fixed.crossline,meta.fixed.horizontal];
    const views=area.locator('.v3-slice-grid canvas[data-focus]');
    await views.nth(2).waitFor();
    assert.equal(await views.count(),3);
    const state=await exported('保存剖面视图');
    assert.equal(state.attr,id);
    assert.deepEqual(state.point,fixed);
    assert.deepEqual(state.sections.map(item=>item.index),fixed);
    const sample=await data('point',{attr:id,il:fixed[0],xl:fixed[1],k:fixed[2]});
    const focus={IL:fixed[0],XL:fixed[1],k:fixed[2]};
    for(const entry of await views.evaluateAll(nodes=>nodes.map(node=>JSON.parse(node.dataset.focus)))) {
      assert.equal(entry.row,focus[entry.rowAxis]);
      assert.equal(entry.col,focus[entry.colAxis]);
      assert.equal(entry.value,sample.value);
    }
    report.checks['04'].push({id,indices:fixed,panels:3,sampleSource:sample.source});
    if(id==='D')await capture('04_D原生三向剖面');
  }
  stage('04-repeat');
  const original=await exported('保存剖面视图');
  await button('定位剖面').click();
  await page.waitForTimeout(300);
  await ready();
  const repeated=requests.filter(item=>item.stage==='04-repeat'&&item.url.includes('/api/v1/data/'));
  assert.equal(repeated.length,0,repeated.map(item=>new URL(item.url).pathname).join(', '));
  assert.deepEqual((await exported('保存剖面视图')).point,original.point);
  stage('04-move');
  await label('Inline').fill(String(original.point[0]+1));
  await button('定位剖面').click();
  await ready();
  await page.getByText(`Inline ${original.point[0]+1}`,{exact:true}).waitFor();
  const moved=await exported('保存剖面视图');
  assert.deepEqual(moved.point,[original.point[0]+1,...original.point.slice(1)]);
  const movedSlices=requests.filter(item=>item.stage==='04-move'&&item.url.includes('/api/v1/data/slice'));
  assert.equal(movedSlices.length,3);
  report.samePosition={attr:original.attr,point:original.point,repeatRequests:repeated.length,
    movedPoint:moved.point,movedSliceRequests:movedSlices.length};
  await open('08');
  for(const id of fieldIds) {
    stage('08-'+id);
    await attribute('质控属性',id);
    await button('执行检查').click();
    await page.getByText('原生样点复核完成',{exact:true}).waitFor({timeout:30000});
    const evidence=await exported('导出质控记录');
    const meta=headers.get(id).metadata;
    assert.equal(evidence.metadata.file_sha256,meta.file_sha256);
    assert.equal(evidence.verification.length,2);
    for(const sample of evidence.verification) {
      assert.equal(sample.expected,meta.stats[sample.kind]);
      assert.equal(sample.point.native_sha256,meta.file_sha256);
      assert.equal(sample.status,'一致');
    }
    report.checks['08'].push({id,verifiedExtrema:evidence.verification.length,source:evidence.verification[0].point.source});
    if(id==='M')await capture('08_M极值质控');
  }
  assert.deepEqual(events.filter(event=>['page-exception','page-crash','http-error'].includes(event.kind)),[]);
  report.passed=true;
} catch(error) {
  report.failure=error.stack||error.message;
  throw error;
} finally {
  report.requests=requests.filter(item=>item.url.includes('/api/v1/data/')&&/^\d\d-/.test(item.stage));
  await saveJSON(path.join(output,'seismic-grid-browser.json'),report);
  await browser.close();
}
