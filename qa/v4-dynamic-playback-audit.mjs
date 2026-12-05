import assert from 'node:assert/strict';
import path from 'node:path';
import { mkdir } from 'node:fs/promises';
import { api, base, delay, instrument, memory, openBrowser, saveJSON, settle } from './browser.mjs';

const output = process.argv[2] || 'evidence/v4-r2/dynamic-playback';
await mkdir(output, { recursive: true });
const fieldJob = 'job-78825d56e3b749ce';
const target = `/api/v1/jobs/${fieldJob}/view`;
const initial = await api(`${target}?project_id=yingmai&scientific=dynamic&field=pressure&step=0`);
const fields = ['gas', 'oil', 'pressure', 'water'];
const count = 30;
const { browser, cdp, env } = await openBrowser();
const size = [1600, 1000];
const { context, page, events, requests, stage } = await instrument(browser, size);
const renderer = await context.newCDPSession(page);
const report = {base, environment: env, viewport: size, job: fieldJob, model: initial.model_id, events};
const area = page.locator('.v3-work-area');
const canvases = area.locator('canvas[data-role=webgl]');
const button = name => page.getByRole('button', {name, exact:true});
const control = page.getByLabel('计算时间步', {exact:true});

await page.addInitScript(() => {
  const counts = {};
  const prototype = globalThis.WebGL2RenderingContext?.prototype;
  if (!prototype) return;
  for (const name of ['Buffer','VertexArray','Texture','Framebuffer','Renderbuffer','Program','Shader']) {
    const create = prototype[`create${name}`];
    const remove = prototype[`delete${name}`];
    const tracked = new WeakSet();
    const counter = counts[name] = {created:0, deleted:0};
    prototype[`create${name}`] = function (...args) {
      const object = Reflect.apply(create, this, args);
      if (object) {
        tracked.add(object);
        counter.created++;
      }
      return object;
    };
    prototype[`delete${name}`] = function (object) {
      if (object && tracked.delete(object)) counter.deleted++;
      return Reflect.apply(remove, this, [object]);
    };
  }
  const updates = new WeakMap();
  const subData = prototype.bufferSubData;
  prototype.bufferSubData = function (...args) {
    const result = Reflect.apply(subData, this, args);
    if (args[2] instanceof Uint8Array) updates.set(this.canvas, (updates.get(this.canvas) ?? 0) + 1);
    return result;
  };
  globalThis.__nodsimPlaybackResources = counts;
  globalThis.__nodsimPlaybackUpdates = canvas => updates.get(canvas) ?? 0;
});

const heapUsage = async () => {
  await renderer.send('HeapProfiler.collectGarbage');
  return renderer.send('Runtime.getHeapUsage');
};
const readPlayback = () => page.evaluate(() => globalThis.__nodsimPlaybackSamples);
const requestsForFrames = stageName => requests.filter(entry => {
  const endpoint = new URL(entry.url, base);
  return entry.stage===stageName && endpoint.pathname===target &&
    endpoint.searchParams.get('scientific')==='dynamic';
});

try {
  await page.goto(`${base}/?project_id=yingmai#v4/01`);
  const login = page.getByRole('button', {name:/^登\s*录$/});
  if (await login.isVisible()) await login.click();
  await page.locator('#content .v3-frame').waitFor();
  report.initialMemory = {page:await heapUsage(), processes:await memory(cdp, true)};
  stage('open-48');
  await page.evaluate(() => {location.hash='#v4/48';});
  await page.waitForFunction(() => {
    const panels = [...document.querySelectorAll('.v3-work-area canvas[data-role=webgl]')];
    return panels.length===4 && panels.every(canvas => {
      const stats=globalThis.__nodsimBrowserQA.canvas(canvas);
      return stats?.glType==='webgl2' && !stats.lost && stats.firstGeometryAt!==null;
    });
  }, undefined, {timeout:30000});
  assert.equal(await control.inputValue(), '0');
  report.startPanels = await canvases.evaluateAll(items => items.map(canvas => globalThis.__nodsimBrowserQA.canvas(canvas)));
  const staticResources=await page.evaluate(() => globalThis.__nodsimPlaybackResources);
  await page.screenshot({path:path.join(output,'48_播放起始.png')});

  await page.evaluate(() => {
    const surface = document.querySelector('.v3-work-area [data-day]');
    const panels = () => [...surface.querySelectorAll('canvas[data-role=webgl]')];
    const collect = () => panels().map(canvas => globalThis.__nodsimBrowserQA.canvas(canvas)?.drawCalls ?? 0);
    const collectUpdates = () => panels().map(canvas => globalThis.__nodsimPlaybackUpdates(canvas));
    const counter = {initial:collect(), initialUpdates:collectUpdates(), frames:[], requestedAt:performance.now()};
    const observer = new MutationObserver(() => {
      const step = Number(document.querySelector('[aria-label="计算时间步"]').value);
      const day = Number(surface.dataset.day);
      const at = performance.now();
      requestAnimationFrame(() => requestAnimationFrame(() => {
        counter.frames.push({step,day,at,paintedAt:performance.now(),drawCalls:collect(),colorUpdates:collectUpdates()});
      }));
    });
    observer.observe(surface, {attributes:true,attributeFilter:['data-day']});
    globalThis.__nodsimPlaybackSamples = counter;
    globalThis.__releasePlaybackAudit = () => observer.disconnect();
  });
  stage('playback');
  await button('播放').click();
  await page.waitForFunction(count => globalThis.__nodsimPlaybackSamples.frames.length >= count, count, {timeout:60000});
  await button('暂停').click();
  await settle(page);
  await page.evaluate(() => globalThis.__releasePlaybackAudit());
  const observed = await readPlayback();
  report.playback = observed;
  assert.ok(observed.frames.length >= count);
  assert.equal(await canvases.count(), 4);
  for (const [index, frame] of observed.frames.entries()) {
    assert.equal(frame.step, index + 1);
    assert.equal(frame.day, initial.times[frame.step]);
    const previous=index ? observed.frames[index-1].drawCalls : observed.initial;
    assert.equal(frame.drawCalls.length, 4);
    assert.ok(frame.drawCalls.every((draws,i) => draws > previous[i]), `A panel did not paint at step ${frame.step}`);
    const previousColors=index ? observed.frames[index-1].colorUpdates : observed.initialUpdates;
    assert.ok(frame.colorUpdates.every((updates,i)=>updates>previousColors[i]),`A panel did not update its color buffer at step ${frame.step}`);
  }
  const frameRequests = requestsForFrames('playback');
  const complete = observed.frames.at(-1).step;
  for (const frame of observed.frames) {
    const corresponding = frameRequests.filter(item => new URL(item.url).searchParams.get('step')===String(frame.step));
    assert.deepEqual(corresponding.map(item => new URL(item.url).searchParams.get('field')).sort(), fields);
    assert.ok(corresponding.every(item => item.status===200 && !item.failure));
  }
  const grouped = frameRequests.reduce((groups, entry) => {
    const index = Number(new URL(entry.url).searchParams.get('step'));
    groups[index] = (groups[index] ?? 0) + 1;
    return groups;
  }, {});
  assert.ok(Object.values(grouped).every(requestCount => requestCount <= 4));
  report.requestsByStep = grouped;
  const pausedResources=await page.evaluate(() => globalThis.__nodsimPlaybackResources);
  report.resourceReuse={start:staticResources,afterPlayback:pausedResources};
  for(const name of ['Buffer','VertexArray']) {
    assert.equal(pausedResources[name].created,staticResources[name].created,`Static ${name} buffer recreated during playback`);
  }

  const frameIntervals = observed.frames.slice(1).map((frame,i) => frame.paintedAt-observed.frames[i].paintedAt).sort((a,b)=>a-b);
  report.intervalsMs = {samples:frameIntervals.length, median:frameIntervals[Math.floor((frameIntervals.length-1)*.5)],
    p95:frameIntervals[Math.ceil(frameIntervals.length*.95)-1], maximum:frameIntervals.at(-1)};
  report.whilePausedMemory = {page:await heapUsage(), processes:await memory(cdp, true)};
  await page.screenshot({path:path.join(output,'48_四视窗连续播放.png')});

  stage('dispose');
  const heldPressure = url => url.pathname===target && url.searchParams.get('scientific')==='dynamic' &&
    url.searchParams.get('field')==='pressure' && Number(url.searchParams.get('step'))===complete+1;
  let release, enter;
  const gate = new Promise(resolve=>{release=resolve;});
  const intercepted = new Promise(resolve=>{enter=resolve;});
  const routeHandler = async route => {enter();await gate;await route.continue().catch(()=>{});};
  await page.route(heldPressure, routeHandler);
  try {
    const drop = page.waitForEvent('requestfailed',{predicate:req=>heldPressure(new URL(req.url())),timeout:12000});
    await button('播放').click();
    await intercepted;
    await page.evaluate(()=>{location.hash='#v4/46';});
    await page.getByRole('heading',{name:'系统设置',exact:true}).waitFor();
    const request = await drop;
    assert.match(request.failure().errorText,/ABORTED/i);
    report.abortedOnExit = {step:complete+1, error:request.failure().errorText};
  } finally {
    release();
    await page.unroute(heldPressure, routeHandler);
  }
  assert.equal(await canvases.count(), 0);
  const exits = requestsForFrames('dispose').length;
  await delay(1300);
  assert.equal(requestsForFrames('dispose').length, exits);
  report.release = {canvasCount:await canvases.count(), resources:await page.evaluate(() => globalThis.__nodsimPlaybackResources),
    memory:{page:await heapUsage(), processes:await memory(cdp, true)}};
  assert.ok(report.release.resources.Buffer.created > 0);
  for (const [name, counter] of Object.entries(report.release.resources)) {
    assert.equal(counter.created,counter.deleted,`WebGL ${name} leaked`);
  }
  assert.deepEqual(events.filter(event => ['page-exception','page-crash'].includes(event.kind)), []);
  report.passed = true;
} catch(error) {
  report.failure = error.stack || error.message;
  throw error;
} finally {
  report.frameRequests = [...requestsForFrames('playback'), ...requestsForFrames('dispose')];
  await saveJSON(path.join(output,'dynamic-playback-audit.json'), report);
  await browser.close();
}
