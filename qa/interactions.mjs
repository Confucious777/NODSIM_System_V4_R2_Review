import path from 'node:path';
import assert from 'node:assert/strict';
import { api, base, delay, settle, PNG, saveJSON } from './browser.mjs';
import { compareRasters, shapePixels } from './measures.mjs';
import { gpuCanvas, viewer, drawReady, crop, blocked } from './session.mjs';
import { checkIDs } from './contract.mjs';
const stripBytes = ({ bytes, ...rest }) => rest;
const button = (root, action) => root.locator(`[data-action="${action}"]`);
async function openFilters(root, open) {
    const visible = await root.locator('.nsv-drawer').isVisible();
    if (visible !== open)
        await button(root, open ? 'filters' : 'close').click();
}
function visibleChange(a, b) {
    const d = compareRasters(a.raster, b.raster);
    assert.ok(d.changed >= 30 && d.occupiedCells >= 2, `Geometry change below evidence threshold (${d.changed} pixels, ${d.occupiedCells} cells)`);
    return d;
}
async function graphics(s) {
    const page = s.page;
    await s.navigate('model');
    const root = page.locator(viewer).first(), canvas = root.locator(gpuCanvas);
    const picture = name => crop(canvas, path.join(s.folder, name + '.png'));
    const ready = async () => { if (!await root.count())
        blocked('Model view unavailable. ' + (await page.locator('#content').innerText()).slice(0, 320)); await drawReady(page); await openFilters(root, false); };
    const exportControl = async (action, name) => { await button(root, 'export').click(); return s.download(name, () => button(root, action).click()); };
    await s.check('model-camera', checkIDs.camera, async () => {
        await ready();
        await button(root, 'reset').click();
        await settle(page);
        const before = await picture('model-oblique');
        const start = performance.now();
        await root.getByLabel('视角', { exact: true }).selectOption('top');
        await settle(page);
        const controlToPaintMs = performance.now() - start;
        const after = await picture('model-top');
        const changed = visibleChange(before, after);
        await button(root, 'reset').click();
        await settle(page);
        return { selected: 'top', controlToPaintMs, changed, obliqueSHA256: before.sha256, topSHA256: after.sha256 };
    });
    await s.check('model-scroll-without-zoom', checkIDs.camera, async () => {
        await ready();
        await button(root, 'reset').click();
        const before = await picture('scroll-before');
        const viewport = page.locator('#workspace');
        const initial = await viewport.evaluate(el => el.scrollTop);
        const bounds = await canvas.boundingBox();
        await page.mouse.move(bounds.x + bounds.width * .55, bounds.y + bounds.height * .45);
        await page.mouse.wheel(0, 330);
        await page.waitForFunction(scroll => document.getElementById('workspace').scrollTop > scroll, initial);
        const head = await page.locator('#page-title').boundingBox();
        const top = await page.locator('.top').boundingBox();
        assert.ok(head.y >= top.y + top.height, 'Page title slid under the top bar');
        await viewport.evaluate(el => el.scrollTo(0, 0));
        await settle(page);
        const after = await picture('scroll-after');
        assert.equal(before.sha256, after.sha256, 'Ordinary page scrolling changed the 3D camera');
    });
    await s.check('model-drag-zoom', checkIDs.camera, async () => {
        await ready();
        await button(root, 'reset').click();
        await settle(page);
        const before = await picture('drag-start');
        await canvas.scrollIntoViewIfNeeded();
        const r = await canvas.boundingBox(), x = r.x + r.width * .43, y = r.y + r.height * .54;
        await page.mouse.move(x, y);
        await page.mouse.down();
        await canvas.evaluate(c => window.__nodsimBrowserQA.start(c));
        try {
            for (let i = 1; i <= 38; i++) {
                await page.mouse.move(x + i * r.width * .006, y + Math.sin(i / 8) * r.height * .055);
                await delay(12);
            }
        }
        finally {
            await page.mouse.up();
        }
        await settle(page);
        const sample = await page.evaluate(() => window.__nodsimBrowserQA.stop());
        const after = await picture('drag-end');
        const dragDelta = visibleChange(before, after);
        const zoomWall = performance.now();
        await page.mouse.wheel(0, -340);
        await settle(page);
        const wheelToPaintMs = performance.now() - zoomWall;
        const zoom = await picture('after-wheel');
        const zoomDelta = visibleChange(after, zoom);
        assert.ok(sample.framesWithDraw >= 3, 'Insufficient rendered frames in drag');
        await button(root, 'reset').click();
        await settle(page);
        return { sample, dragDelta, zoomDelta, wheelToPaintMs, inputMoves: 38 };
    });
    await s.check('model-layer-visibility', checkIDs.layers, async () => {
        await ready();
        const baseline = await picture('layers-before');
        await openFilters(root, true);
        const toggles = root.locator('[data-view="primary"] input[data-field="visible"]');
        const names = [];
        for (const t of await toggles.all()) {
            if (await t.isChecked()) {
                names.push(await t.getAttribute('aria-label'));
                await t.uncheck();
            }
        }
        try {
            assert.ok(names.length > 0, 'No active category layers');
            await openFilters(root, false);
            await settle(page);
            const hidden = await picture('layers-all-hidden');
            const delta = visibleChange(baseline, hidden);
            const visibleShape = shapePixels(baseline.raster), hiddenShape = shapePixels(hidden.raster);
            assert.ok(hiddenShape.count < visibleShape.count * .1, `Canvas retained ${hiddenShape.count}/${visibleShape.count} colored pixels with all layers hidden`);
            return { layers: names, delta, beforePixels: visibleShape.count, hiddenPixels: hiddenShape.count };
        }
        finally {
            await openFilters(root, true);
            for (const n of names)
                await root.getByLabel(n, { exact: true }).check();
            await openFilters(root, false);
            await settle(page);
        }
    });
    await s.check('model-clip', checkIDs.clip, async () => {
        await ready();
        const baseline = await picture('clip-open');
        await openFilters(root, true);
        const lo = root.locator('input[data-axis="x"][data-side="0"]'), hi = root.locator('input[data-axis="x"][data-side="1"]');
        const loStr = await lo.getAttribute('placeholder'), hiStr = await hi.getAttribute('placeholder');
        const low = Number(loStr?.replaceAll(',', '')), high = Number(hiStr?.replaceAll(',', ''));
        assert.ok(Number.isFinite(low) && Number.isFinite(high) && high > low, `Invalid XL extent ${loStr} ${hiStr}`);
        const limit = low + (high - low) * .33;
        try {
            await hi.fill(String(limit));
            await hi.press('Tab');
            await openFilters(root, false);
            await settle(page);
            const clipped = await picture('clip-xl-upper');
            const delta = visibleChange(baseline, clipped);
            const saved = await exportControl('save', 'model-clipped-state');
            const config = JSON.parse(saved.bytes.toString());
            const val = config.state || config;
            assert.ok(Math.abs(val.clip.x[1] - limit) < 1e-5, `Exported filter differs from ${limit}`);
            return { axis: 'XL', low, high, limit, delta, camera: val.camera, export: stripBytes(saved) };
        }
        finally {
            await openFilters(root, true);
            await button(root, 'clear-clip').click();
            await openFilters(root, false);
            await settle(page);
        }
    });
    await s.check('model-pick-source', checkIDs.picking, async () => {
        await ready();
        await button(root, 'reset').click();
        await settle(page);
        const snap = await picture('pick-candidates');
        const candidates = shapePixels(snap.raster).candidates;
        const readout = root.locator('.nsv-readout');
        const attempts = [];
        let hit = null;
        const start = performance.now();
        const requestOffset = s.requests.length;
        for (const [x, y] of candidates) {
            await canvas.click({ position: { x, y } });
            await settle(page);
            const text = (await readout.textContent()) || '';
            attempts.push({ x, y, text });
            const m = text.match(/\bID\s+([^\s|]+)/);
            if (!m)
                continue;
            const id = m[1], model = text.split('|').at(-1).trim();
            const type = id.includes(':') ? 'edge' : 'node';
            const url = `/api/v1/data/${type}?${new URLSearchParams({ id, model, project_id: 'yingmai' })}`;
            const reference = await api(url);
            assert.equal(String(reference.id), id);
            assert.equal(reference.model, model);
            const inputs = s.requests.slice(requestOffset).filter(r => r.type === 'fetch' && r.url.includes(`/data/${type}?`) && new URL(r.url).searchParams.get('id') === id);
            assert.ok(inputs.length > 0, 'Viewer identifies a hit, but the app did not query its source record');
            const detail = page.locator('#content .rail').last();
            await page.waitForFunction(({ id, type }) => [...document.querySelectorAll('#content .kvrow')].some(row => row.querySelector('dt')?.textContent === (type === 'node' ? '节点 ID' : '边键') && row.querySelector('dd')?.textContent.trim().replaceAll(',', '') === id), { id, type }, { timeout: 6500 });
            const elapsedMs = performance.now() - start;
            const download = await s.download('picked-source-record', () => page.getByRole('button', { name: '导出对象记录' }).click());
            const shown = JSON.parse(download.bytes.toString());
            const { request_id: _r, ...refFields } = reference;
            const { request_id: _s, ...shownFields } = shown;
            assert.deepEqual(shownFields, refFields);
            hit = { id, type, model, readout: text, reference, detail: (await detail.innerText()).slice(0, 1400), sourceQuery: inputs.at(-1), elapsedMs, download: stripBytes(download) };
            break;
        }
        assert.ok(hit, `No picked ID from ${attempts.length} colored positions`);
        await s.shot('model-picked');
        return { attempts, hit };
    });
    await s.check('model-export-png', checkIDs.exports, async () => {
        await ready();
        const d = await exportControl('png', 'model-view-export');
        const raster = PNG.sync.read(d.bytes);
        const { count, occupiedCells } = shapePixels(raster);
        assert.ok(count > 30 && occupiedCells >= 2);
        return { ...stripBytes(d), width: raster.width, height: raster.height, chromaticPixels: count, occupiedCells };
    });
    await s.check('model-complete-vtp', checkIDs.exports, async () => {
        const link = page.locator('#content a[download]').filter({ hasText: /VTP/i }).first();
        if (!await link.count())
            blocked('Complete VTP download control unavailable');
        const d = await s.download('full-source-network', () => link.click());
        const header = d.bytes.subarray(0, 65536).toString('utf8');
        const num = name => Number(header.match(new RegExp(name + '="(\\d+)"'))?.[1]);
        assert.match(header, /<VTKFile[^>]+(?:type="PolyData")/);
        assert.equal(num('NumberOfPoints'), 355572);
        assert.equal(num('NumberOfLines'), 293491);
        return { ...stripBytes(d), points: num('NumberOfPoints'), lines: num('NumberOfLines') };
    });
}
export async function verifyInteractions(s) {
    await graphics(s);
    const { verifyPages } = await import('./pages.mjs');
    await verifyPages(s);
}
