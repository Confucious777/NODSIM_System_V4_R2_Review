import assert from 'node:assert/strict';
import path from 'node:path';
import { mkdir, writeFile } from 'node:fs/promises';
import { base, openBrowser } from './browser.mjs';
import { byId } from '../web/v3-catalog.js';

const output = process.argv[2] || 'evidence/v3-r1/spatial-resource';
await mkdir(output,{recursive:true});
const { browser } = await openBrowser();
const page = await browser.newPage({viewport:{width:1600,height:1000}});
page.setDefaultTimeout(7500);
await page.addInitScript(()=>{
  const counts={};
  for(const name of ['Buffer','VertexArray','Texture','Framebuffer','Renderbuffer','Program','Shader']) {
    const prototype=globalThis.WebGL2RenderingContext?.prototype;
    if(!prototype)break;
    const create=prototype[`create${name}`];
    const remove=prototype[`delete${name}`];
    const tracked=new WeakSet();
    const value=counts[name]={created:0,deleted:0};
    prototype[`create${name}`]=function(...args) {
      const object=Reflect.apply(create,this,args);
      if(object){tracked.add(object);value.created++;}
      return object;
    };
    prototype[`delete${name}`]=function(object) {
      if(object&&tracked.delete(object))value.deleted++;
      return Reflect.apply(remove,this,[object]);
    };
  }
  globalThis.__nodsimQAGpuResources=counts;
});
const cdp=await page.context().newCDPSession(page);
const report = {base, checks:{}, issues:[]};
page.on('pageerror',error=>report.issues.push(error.message));
const geometry=[];
page.on('response',response=>{
  const url=new URL(response.url());
  if(url.pathname==='/api/v1/data/scene') {
    const headers=response.headers();
    geometry.push({type:headers['content-type'],bytes:Number(headers['content-length']??0)});
  }
});
async function open(id,waitWebGL=false) {
  await page.evaluate(id=>{location.hash=`#v3/${id}`;},id);
  await page.waitForFunction(title=>document.querySelector('#page-title')?.textContent===title &&
    document.querySelector('#content .v3-frame') && document.querySelector('#content').getAttribute('aria-busy')!=='true',byId[id].title);
  if(waitWebGL)await page.locator('.v3-work-area canvas[data-role=webgl]').waitFor();
}
async function memory() {
  await cdp.send('HeapProfiler.collectGarbage');
  const {usedSize}=await cdp.send('Runtime.getHeapUsage');
  return usedSize;
}
try {
  await page.goto(`${base}/?project_id=yingmai#v3/01`);
  const login=page.getByRole('button',{name:/登\s*录/});
  if(await login.isVisible())await login.click();
  await open('46');
  let release, intercepted;
  const held=new Promise(resolve=>{intercepted=resolve;});
  const gate=new Promise(resolve=>{release=resolve;});
  const slices='**/api/v1/data/slice?*';
  await page.route(slices,async route=>{intercepted();await gate;await route.continue().catch(()=>{});});
  const cancelled=page.waitForEvent('requestfailed',{predicate:request=>request.url().includes('/data/slice?'),timeout:7500});
  try {
    await page.evaluate(()=>{location.hash='#v3/04';});
    await held;
    await open('46');
    const request=await cancelled;
    assert.match(request.failure()?.errorText??'',/ABORTED/i);
    report.checks.sliceCancelled=request.failure().errorText;
  } finally {release();}
  await page.unroute(slices);
  const heap=[];
  for(let i=0;i<6;i++) {
    await open('03',true);
    if(i===0)await page.locator('.v3-work-area canvas[data-role=webgl]').click();
    await open('46');
    assert.equal(await page.locator('canvas[data-role=webgl]').count(),0);
    heap.push(await memory());
  }
  assert.ok(geometry.length>=6);
  for(const sample of geometry) {
    assert.match(sample.type??'',/application\/vnd\.nodsim\.geometry/i);
    assert.ok(sample.bytes>0&&sample.bytes<2*1024*1024);
  }
  report.checks.geometry={count:geometry.length,maxBytes:Math.max(...geometry.map(sample=>sample.bytes)),encoding:geometry[0].type};
  report.checks.javascriptHeapBytesAfterGC=heap;
  report.checks.remainingVisibleWebGLCanvases=0;
  const gpuResources=await page.evaluate(()=>globalThis.__nodsimQAGpuResources);
  assert.ok(gpuResources.Buffer.created>0);
  for(const item of Object.values(gpuResources))assert.equal(item.created,item.deleted);
  report.checks.webglResources=gpuResources;
  assert.deepEqual(report.issues,[]);
  report.passed=true;
} finally {
  await writeFile(path.join(output,'spatial-resource.json'),JSON.stringify(report,null,2));
  await browser.close();
}
