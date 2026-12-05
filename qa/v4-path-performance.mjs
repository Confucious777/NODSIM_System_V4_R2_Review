import assert from 'node:assert/strict';
import path from 'node:path';
import { mkdir } from 'node:fs/promises';
import { base, delay, evidencePNG, instrument, memory, openBrowser, saveJSON, settle } from './browser.mjs';
import { compareRasters } from './measures.mjs';
import { gpuCanvas } from './session.mjs';
import { byId } from '../web/v3-catalog.js';

const output = process.argv[2] || 'evidence/v4-r2/path-performance';
await mkdir(output, { recursive: true });
const { browser, cdp, env } = await openBrowser();
const size = [1600, 1000];
const { context, page, events, requests, stage } = await instrument(browser, size);
const renderer = await context.newCDPSession(page);
const report = { base, environment: env, viewport: size, scenes: {}, events };
const canvas = page.locator(`.v3-work-area ${gpuCanvas}`).first();

async function open(id, requiresDraw = true) {
  const start = await page.evaluate(id => {
    location.hash = `#v4/${id}`;
    return performance.now();
  }, id);
  await page.waitForFunction(title => {
    const content = document.querySelector('#content');
    return document.querySelector('#page-title')?.textContent === title &&
      content?.querySelector('.v3-frame') && content.getAttribute('aria-busy') !== 'true';
  }, byId[id].title, { timeout: 30000 });
  if (requiresDraw) {
    await canvas.waitFor();
    await page.waitForFunction(selector => {
      const target = document.querySelector(selector);
      return target && (globalThis.__nodsimBrowserQA.canvas(target)?.maxBatch ?? 0) >= 3;
    }, `.v3-work-area ${gpuCanvas}`, { timeout: 30000 });
  }
  await settle(page);
  const ready = await page.evaluate(() => performance.now());
  return { start, readyFromRouteMs: ready - start };
}

async function drag() {
  await canvas.scrollIntoViewIfNeeded();
  const r = await canvas.boundingBox();
  const x = r.x + r.width * .42;
  const y = r.y + r.height * .44;
  // The default engineering mouse preset orbits with the middle button.
  await page.mouse.move(x, y);
  await page.mouse.down({ button: 'middle' });
  await canvas.evaluate(el => globalThis.__nodsimBrowserQA.start(el));
  try {
    for (let i = 1; i <= 38; i++) {
      await page.mouse.move(x + i * r.width * .006, y + Math.sin(i / 8) * r.height * .055);
      await delay(12);
    }
  } finally {
    await page.mouse.up({ button: 'middle' });
  }
  await settle(page);
  return page.evaluate(() => globalThis.__nodsimBrowserQA.stop());
}

try {
  await page.goto(`${base}/?project_id=yingmai#v4/01`);
  const login = page.getByRole('button', { name: /登\s*录/ });
  if (await login.isVisible()) await login.click();
  await page.waitForFunction(() => document.querySelector('#content .v3-frame'));
  report.memoryBefore = await memory(cdp, true);

  for (const id of ['03', '49', '54']) {
    stage(id);
    await open('46', false);
    const entry = report.scenes[id] = { title: byId[id].title, draws: [] };
    const timing = await open(id);
    entry.readyFromRouteMs = timing.readyFromRouteMs;
    const observation = await canvas.evaluate(el => globalThis.__nodsimBrowserQA.canvas(el));
    entry.initialDraw = observation;
    assert.match(observation.glType, /^webgl/);
    assert.equal(observation.lost, false);
    assert.ok(observation.firstGeometryAt >= timing.start);
    entry.firstDrawFromRouteMs = observation.firstGeometryAt - timing.start;
    const before = await evidencePNG(canvas, path.join(output, `${id}-initial.png`));
    for (let sample = 0; sample < 3; sample++) {
      const result = await drag();
      entry.draws.push(result);
      assert.ok(result.framesWithDraw >= 3, JSON.stringify(result));
    }
    const rotated = await evidencePNG(canvas, path.join(output, `${id}-rotated.png`));
    entry.rotationPixelChange = compareRasters(before.raster, rotated.raster);
    assert.ok(entry.rotationPixelChange.changed >= 30 && entry.rotationPixelChange.occupiedCells >= 2);
    await renderer.send('HeapProfiler.collectGarbage');
    entry.jsMemory = await renderer.send('Runtime.getHeapUsage');
    entry.processMemory = await memory(cdp, id === '54');
  }

  stage('slice');
  const sliceTiming = await open('04', false);
  const inline = page.getByLabel('Inline', { exact: true });
  const sliceButton = page.getByRole('button', { name: '定位剖面', exact: true });
  await inline.waitFor();
  const startInline = Number(await inline.inputValue());
  assert.ok(Number.isInteger(startInline));
  const sliceSamples = [];
  for (const value of [startInline + 1, startInline + 2, startInline]) {
    await inline.fill(String(value));
    const start = performance.now();
    const [response] = await Promise.all([
      page.waitForResponse(item => item.ok() && new URL(item.url()).pathname === '/api/v1/data/slice'),
      sliceButton.click(),
    ]);
    await page.getByText(`Inline ${value}`, { exact: true }).waitFor();
    await settle(page);
    sliceSamples.push({ index: value, controlToPaintMs: performance.now() - start,
      firstSliceResponseBytes: (await response.body()).length });
  }
  report.slice = { readyFromRouteMs: sliceTiming.readyFromRouteMs, samples: sliceSamples };

  stage('release');
  await open('46', false);
  assert.equal(await page.locator(gpuCanvas).count(), 0);
  await renderer.send('HeapProfiler.collectGarbage');
  report.jsMemoryAfterRelease = await renderer.send('Runtime.getHeapUsage');
  report.memoryAfterRelease = await memory(cdp, true);
  assert.deepEqual(events.filter(event => ['page-exception', 'page-crash'].includes(event.kind)), []);
  report.functionalChecksPassed = true;
} catch (error) {
  report.failure = error.stack || error.message;
  throw error;
} finally {
  report.requests = requests.filter(request => /\/api\/v1\/.*(?:path-geometry|data\/scene|data\/slice)/.test(request.url));
  await saveJSON(path.join(output, 'path-performance.json'), report);
  await browser.close();
}
