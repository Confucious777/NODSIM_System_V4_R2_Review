import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import path from 'node:path';
import {mkdir, writeFile} from 'node:fs/promises';
import {api,base,openBrowser,root} from './browser.mjs';
import {scenes} from '../web/v3-catalog.js';

const output = process.argv[2] || 'evidence/v3-r1/browser';
const only = process.argv.slice(3);
const requestedViewport = process.env.NODSIM_V3_VIEWPORT ?? '1600x1000';
assert.match(requestedViewport,/^\d{3,4}x\d{3,4}$/);
const [width,height] = requestedViewport.split('x').map(Number);
const capture = process.env.NODSIM_V3_SCREENSHOTS !== '0';
const routePrefix = process.env.NODSIM_SCENE_ROUTE_PREFIX || 'v3';
assert.ok(['v3','v4'].includes(routePrefix));
const routeOf = id => `#${routePrefix}/${id}`;
const environment = await openBrowser();
const page = await environment.browser.newPage({viewport:{width,height}});
const incidents = [];
const initialRequests = [];
let activeRequests = initialRequests;
const tracked = new WeakMap();
page.on('request', request=>{
  const url = new URL(request.url());
  if(url.origin!==base||!url.pathname.startsWith('/api/v1/'))return;
  const entry={method:request.method(),path:url.pathname,queryFields:[...new Set(url.searchParams.keys())].sort()};
  tracked.set(request,entry);
  activeRequests.push(entry);
});
page.on('response', response=>{
  const info=tracked.get(response.request());
  if(info) {
    info.status=response.status();
    info.contentType=(response.headers()['content-type']||'').split(';')[0];
  }
});
page.on('requestfailed', request=>{
  const info=tracked.get(request);
  if(info)info.failure=request.failure()?.errorText??'request failed';
});
page.on('pageerror', e => incidents.push(String(e)));
await mkdir(output,{recursive:true});
async function open(scene) {
  const start = performance.now();
  await page.evaluate(route=>{location.hash=route;},routeOf(scene.id));
  await page.locator('#page-title').getByText(scene.title,{exact:true}).waitFor();
  await page.waitForFunction(()=>document.querySelector('#content .v3-frame') && document.querySelector('#content').getAttribute('aria-busy')!=='true');
  if (['02','03','05','09','10','11','12','13','14','15','16','17','20','21','22','27','30','31','47','48'].includes(scene.id)) {
    await page.waitForFunction(()=>document.querySelector('.v3-work-area canvas[data-role=webgl]') || document.querySelector('.v3-work-area .empty'),{}, {timeout:3000}).catch(()=>{});
  }
  return performance.now() - start;
}
try {
  const revision=process.env.NODSIM_QA_REVISION;
  let sourceBinding;
  if(revision) {
    assert.match(revision,/^[0-9a-f]{40}$/);
    const health=await api('/api/v1/health');
    assert.equal(path.resolve(health.project_root),path.resolve(root));
    const files={};
    for(const name of ['app.js','v3-workbench.js','v3-catalog.js','v3.css']) {
      const response=await page.request.get(new URL('/'+name,base).href);
      assert.ok(response.ok(),`Could not read delivered frontend asset ${name}`);
      const text=(await response.text()).replaceAll('\r\n','\n');
      files['web/'+name]=createHash('sha256').update(text,'utf8').digest('hex');
    }
    sourceBinding={revision,files};
  }
  await page.goto(`${base}/?project_id=yingmai${routeOf('01')}`);
  const login=page.getByRole('button',{name:/^登\s*录$/});
  const workbench=page.locator('.v3-frame');
  await login.or(workbench).first().waitFor();
  if(await login.isVisible())await login.click();
  await workbench.waitFor();
  const records = [];
  for(const scene of scenes.filter(s=>!only.length||only.includes(s.id))) {
    activeRequests=[];
    const elapsedMs = await open(scene);
    const audit = await page.evaluate(()=>{
      const area=document.querySelector('.v3-work-area');
      const width=document.documentElement.clientWidth;
      return {viewport:width,overflow:document.documentElement.scrollWidth>width, canvases:area.querySelectorAll('canvas[data-role=webgl]').length,
        chartCount:area.querySelectorAll('.chartcard').length, disabled:area.parentElement.parentElement.querySelectorAll('button:disabled').length,
        modelId:document.querySelector('[aria-label="当前模型版本"]')?.value??null,
        projectId:document.querySelector('[aria-label="当前项目"]')?.value??null,
        resultState:area.querySelector('[data-result-state]')?.dataset.resultState??null,
        workState:area.dataset.v3State??null,
        sample:area.innerText.slice(0,320), error:/资料读取失败|绘制失败|三维视窗不可用/.test(area.innerText)};
    });
    await page.waitForTimeout(100);
    const file = capture ? `${scene.id}_${scene.title}.png` : null;
    if(file)await page.screenshot({path:path.join(output,file),animations:'disabled'});
    records.push({id:scene.id,page:scene.title,route:routeOf(scene.id),file,elapsedMs:Math.round(elapsedMs),...audit,requests:activeRequests});
    console.log(JSON.stringify(records.at(-1)));
  }
  await writeFile(path.join(output,'browser-report.json'),JSON.stringify({environment:environment.env,sourceBinding,viewport:{width,height},initialRequests,records,incidents},null,2));
  assert.deepEqual(incidents,[]);
  assert.equal(records.filter(s=>s.overflow||s.error).length,0);
} finally { await environment.browser.close(); }
