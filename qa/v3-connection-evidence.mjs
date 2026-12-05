import assert from 'node:assert/strict';
import path from 'node:path';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { base, openBrowser, PNG } from './browser.mjs';

const output = process.argv[2] || 'evidence/v3-r1/connection-evidence';
await mkdir(output, {recursive:true});
const { browser } = await openBrowser();
const page = await browser.newPage({viewport:{width:1600,height:1000},acceptDownloads:true});
page.setDefaultTimeout(7500);
const report = {base, checks:{}, issues:[]};
page.on('pageerror',error=>report.issues.push(error.message));
const results = page.locator('.v3-results');
const body = page.locator('.v3-work-area');
const control = name=>page.getByRole('button',{name,exact:true});
const select = name=>page.getByLabel(name,{exact:true});
const tab = name=>results.getByRole('tab',{name,exact:true});
async function read(endpoint, params) {
  const url = new URL(`${base}/api/v1${endpoint}`);
  for(const [key,value] of Object.entries({project_id:'yingmai',...params})) url.searchParams.set(key,value);
  const response = await page.request.get(url.href);
  assert.ok(response.ok(), await response.text());
  return response.json();
}
async function download(name) {
  const [file]=await Promise.all([page.waitForEvent('download'),control('导出连接证据').click()]);
  const target=path.join(output,name);
  await file.saveAs(target);
  return JSON.parse(await readFile(target,'utf8'));
}
async function pickContactFace(canvas) {
  const raster = PNG.sync.read(await canvas.screenshot());
  const tiles = new Map();
  for(let y=1;y<raster.height-1;y++) for(let x=1;x<raster.width-1;x++) {
    const offset=4*(y*raster.width+x);
    const [red,green,blue]=raster.data.subarray(offset,offset+3);
    if(red<130||red-green<32||red-blue<40)continue;
    const score=Math.abs(red-230)+Math.abs(green-75)+Math.abs(blue-53);
    const tile=`${x>>4}:${y>>4}`;
    if(!tiles.has(tile)||score<tiles.get(tile).score)tiles.set(tile,{x,y,score});
  }
  const candidates=[...tiles.values()].sort((a,b)=>a.score-b.score).slice(0,12);
  for(const candidate of candidates) {
    const pending=page.waitForResponse(item=>item.ok()&&new URL(item.url()).pathname==='/api/v1/data/face',{timeout:450}).catch(()=>null);
    await canvas.click({position:{x:candidate.x,y:candidate.y}});
    const result=await pending;
    if(result)return result.json();
  }
  throw Error('Could not pick a shared face through the rendered canvas.');
}

try {
  await page.goto(`${base}/?project_id=yingmai#v3/15`);
  const login=page.getByRole('button',{name:/登\s*录/});
  if(await login.isVisible())await login.click();
  for(const [scene,kind,result] of [['15','flow','路径证据'],['16','exchange','接触证据']]) {
    await page.evaluate(id=>{location.hash=`#v3/${id}`;},scene);
    await control('查看归档连接证据').click();
    const selectedModel=await select('归档网络').inputValue();
    const selectedEdge=await select('归档连接').inputValue();
    assert.ok(selectedEdge.startsWith(kind+':'));
    const canvas=body.locator('canvas[data-role=webgl]');
    await canvas.waitFor();
    await page.screenshot({path:path.join(output,`${scene}_geometry.png`)});
    const layers=control('图层 / 剖切');
    await layers.click();
    await select('端点 A 可见').uncheck();
    await select('端点 B 可见').uncheck();
    await layers.click();
    const spatialPick=await pickContactFace(canvas);
    assert.equal(spatialPick.edge,selectedEdge);
    await tab(result).click();
    await results.getByText(spatialPick.id,{exact:true}).first().waitFor();
    const faceButton=results.getByRole('button',{name:'查询共享面',exact:true}).nth(1);
    const [response]=await Promise.all([
      page.waitForResponse(item=>item.ok()&&new URL(item.url()).pathname==='/api/v1/data/face'), faceButton.click()
    ]);
    const original=await response.json();
    const published=await read('/data/contact',{model:selectedModel,id:selectedEdge,limit:10});
    const selected=published.items.find(item=>item.id===original.id);
    assert.ok(selected);
    assert.deepEqual(original.src_voxel,selected.src_voxel);
    assert.deepEqual(original.dst_voxel,selected.dst_voxel);
    const exported=await download(`${scene}_evidence.json`);
    assert.equal(exported.model,selectedModel);
    assert.equal(exported.contact.id,selectedEdge);
    assert.equal(exported.contact.total,published.total);
    assert.deepEqual(exported.face,original);
    await results.locator('td').filter({hasText:original.id}).first().waitFor();
    await page.screenshot({path:path.join(output,`${scene}_sample.png`)});
    report.checks[kind]={model:selectedModel,id:selectedEdge,sharedFaces:published.total,face:original.id,
      sourceVoxel:original.src_voxel,targetVoxel:original.dst_voxel,spatialPick:spatialPick.id};
    await control('返回当前模型连接').click();
    await control('查看归档连接证据').waitFor();
  }
  assert.deepEqual(report.issues,[]);
  report.passed=true;
} finally {
  await writeFile(path.join(output,'connection-evidence.json'),JSON.stringify(report,null,2));
  await browser.close();
}
