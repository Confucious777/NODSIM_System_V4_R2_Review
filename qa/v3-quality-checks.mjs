import assert from 'node:assert/strict';
import path from 'node:path';
import { mkdir, writeFile } from 'node:fs/promises';
import { base, openBrowser } from './browser.mjs';

const output = process.argv[2] || 'evidence/v3-r1/quality-checks';
await mkdir(output,{recursive:true});
const { browser } = await openBrowser();
const page = await browser.newPage({viewport:{width:1600,height:1000}});
page.setDefaultTimeout(7500);
const report = {base, checks:{}, issues:[]};
page.on('pageerror',error=>report.issues.push(error.message));
const dock=page.locator('.v3-results');
async function read(endpoint, params) {
  const url = new URL(`${base}/api/v1${endpoint}`);
  for(const [key,value] of Object.entries({project_id:'yingmai',...params})) url.searchParams.set(key,value);
  const response = await page.request.get(url.href);
  assert.ok(response.ok(), await response.text());
  return response.json();
}
try {
  await page.goto(`${base}/?project_id=yingmai#v3/08`);
  const login=page.getByRole('button',{name:/登\s*录/});
  if(await login.isVisible())await login.click();
  await page.getByLabel('质控属性',{exact:true}).selectOption('M');
  const header=await read('/data/attribute',{attr:'M'});
  const point=page.waitForResponse(item=>item.ok()&&new URL(item.url()).pathname==='/api/v1/data/point'
    &&new URL(item.url()).searchParams.get('attr')==='M');
  await dock.getByRole('tab',{name:'异常样本',exact:true}).click();
  const sample=await (await point).json();
  assert.equal(sample.value,header.metadata.stats.min);
  await dock.getByText('原始样值',{exact:true}).waitFor();
  assert.ok((await dock.innerText()).includes(sample.source));
  await page.screenshot({path:path.join(output,'08_anomaly.png')});
  report.checks.anomaly={attr:sample.attr,value:sample.value,source:sample.source,index:[sample.il,sample.xl,sample.k]};

  await page.evaluate(()=>{location.hash='#v3/06';});
  const interpolation=page.getByLabel('物性插值坐标',{exact:true});
  await interpolation.waitFor();
  const range=await interpolation.evaluate(element=>[Number(element.min),Number(element.max)]);
  assert.ok(range[1]>range[0]);
  await interpolation.fill(String((range[0]+range[1])/2));
  await page.getByRole('button',{name:'查询物性',exact:true}).click();
  const probe=page.locator('.v3-property-probe');
  await probe.getByText('线性插值',{exact:true}).waitFor();
  const propertyResult=JSON.parse(await probe.getAttribute('data-result'));
  assert.ok(propertyResult.values.some(record=>Number.isFinite(record.value)&&record.value>0));
  await page.getByRole('button',{name:'导入物性',exact:true}).click();
  const importer=page.getByRole('dialog',{name:'导入工程 CSV',exact:true});
  await importer.waitFor();
  assert.equal(await importer.getByLabel('资料用途',{exact:true}).inputValue(),'pvt');
  await importer.getByRole('button',{name:'取消',exact:true}).click();
  await page.screenshot({path:path.join(output,'06_interpolation.png')});
  report.checks.property={range,query:propertyResult.x,values:propertyResult.values};

  await page.evaluate(()=>{location.hash='#v3/19';});
  await page.locator('.v3-work-area canvas[data-role=webgl]').waitFor();
  await dock.getByRole('tab',{name:'定位证据',exact:true}).click();
  const firstComponent=dock.getByRole('button',{name:'分量 1',exact:true});
  await firstComponent.click();
  const marked=Number(await page.locator('.v3-scene-cell').first().getAttribute('data-selected-members'));
  assert.ok(marked>0);
  const selectedModel=await page.getByLabel('当前模型版本',{exact:true}).inputValue();
  const network=await read(`/models/${selectedModel}/scientific`,{});
  const members=Object.values(network.objects).filter(record=>typeof record.id==='number');
  const parents=new Map(members.map(record=>[record.id,record.id]));
  function representative(id) {
    while(id!==parents.get(id))id=parents.get(id);
    return id;
  }
  for(const record of Object.values(network.objects)) {
    if(!['flow','exchange'].includes(record.type)||!parents.has(record.a)||!parents.has(record.b))continue;
    parents.set(representative(record.a),representative(record.b));
  }
  const grouping=new Map();
  for(const record of members) {
    const root=representative(record.id);
    grouping.set(root,(grouping.get(root)??0)+1);
  }
  assert.equal(marked,Math.max(...grouping.values()));
  await dock.getByRole('tab',{name:'检查日志',exact:true}).click();
  await dock.getByText(selectedModel,{exact:true}).first().waitFor();
  await page.screenshot({path:path.join(output,'19_topology.png')});
  report.checks.topology={model:selectedModel,registeredNodes:members.length,highlighted:marked};
  await page.evaluate(()=>{location.hash='#v3/46';});
  await page.getByLabel('三维背景',{exact:true}).selectOption('纯白');
  await page.getByLabel('鼠标方案',{exact:true}).selectOption('web');
  await page.getByRole('button',{name:'保存设置',exact:true}).click();
  await dock.getByRole('tab',{name:'配置预览',exact:true}).click();
  await dock.getByText('纯白',{exact:true}).waitFor();
  await page.evaluate(()=>{location.hash='#v3/02';});
  await page.locator('.v3-scene-grid[data-background="纯白"]').waitFor();
  assert.equal(await page.getByLabel('鼠标方案',{exact:true}).inputValue(),'web');
  await page.evaluate(()=>{location.hash='#v3/46';});
  await dock.getByRole('tab',{name:'快捷键',exact:true}).click();
  await dock.getByText('Ctrl + 左击',{exact:true}).first().waitFor();
  await dock.getByRole('tab',{name:'恢复默认',exact:true}).click();
  await dock.getByRole('button',{name:'恢复默认设置',exact:true}).click();
  await page.evaluate(()=>{location.hash='#v3/02';});
  await page.locator('.v3-scene-grid[data-background="浅灰蓝"]').waitFor();
  assert.equal(await page.getByLabel('鼠标方案',{exact:true}).inputValue(),'engineering');
  report.checks.preferences={saved:true,restored:true};
  assert.deepEqual(report.issues,[]);
  report.passed=true;
} finally {
  await writeFile(path.join(output,'quality-checks.json'),JSON.stringify(report,null,2));
  await browser.close();
}
