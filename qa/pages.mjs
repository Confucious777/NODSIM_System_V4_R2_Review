import assert from 'node:assert/strict';
import path from 'node:path';
import { api, delay, settle } from './browser.mjs';
import { crop, drawReady, gpuCanvas } from './session.mjs';
import { compareRasters } from './measures.mjs';
const btn = (page, name) => page.getByRole('button', { name, exact: true });
const tab = (page, name) => page.getByRole('tab', { name, exact: true });
const strip = ({ bytes, ...rest }) => rest;
const json = b => JSON.parse(b.toString('utf8').replace(/^\uFEFF/, ''));
const data = (name, params) => api('/api/v1/data/' + name + '?' + new URLSearchParams({ project_id: 'yingmai', ...params }));
const lastRequest = (s, name, where = () => true) => s.requests.findLast(r => { const u = new URL(r.url); return u.pathname === '/api/v1/data/' + name && r.status === 200 && where(u.searchParams); });
const norm = v => String(v).replaceAll(',', '').trim();
function withoutRequest({ request_id, ...obj }) { return obj; }
async function loaded(page, selector) {
    await page.waitForFunction(sel => !document.querySelector('#content[aria-busy="true"],#content .loading') && (!sel || document.querySelector(sel)), selector, { timeout: 22000 });
    await settle(page);
}
async function kv(page, label) {
    return page.locator('.kvrow').filter({ has: page.locator('dt', { hasText: new RegExp('^' + label.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '$') }) }).last().locator('dd').innerText();
}
async function exactFilters(s) {
    const p = s.page;
    await s.navigate('model');
    let checked = [];
    for (const [kind, id, category] of [['C', '', '节点'], ['F', '', '节点'], ['M_v', '', '节点'], ['flow', 'flow:1', '连接'], ['exchange', 'exchange:1', '连接']]) {
        await tab(p, category).click();
        await loaded(p, '[aria-label="对象 ID"]');
        const type = id ? 'edge' : 'node';
        const expectedID = id || String((await data('nodes', { model: 'full__block16', kind, limit: 1 })).items[0].id);
        await p.getByLabel('对象 ID', { exact: true }).fill(expectedID);
        await Promise.all([p.waitForResponse(r => new URL(r.url()).pathname === `/api/v1/data/${type}` && new URL(r.url()).searchParams.get('id') === expectedID), btn(p, '筛选').click()]);
        const exp = btn(p, '导出对象记录');
        await exp.waitFor();
        await p.waitForFunction(({ id, type }) => [...document.querySelectorAll('.kvrow')].some(row => row.querySelector('dt')?.textContent === (type === 'node' ? '节点 ID' : '边键') && row.querySelector('dd')?.textContent.replaceAll(',', '').trim() === id), { id: expectedID, type });
        const got = await s.download(`lookup-${kind}`, () => exp.click());
        const entity = json(got.bytes);
        const ref = await data(type, { model: 'full__block16', id: expectedID });
        assert.deepEqual(withoutRequest(entity), withoutRequest(ref));
        assert.equal(entity.kind, kind);
        if (type === 'edge') {
            assert.equal(Object.keys(entity.attributes).length, 8);
            assert.ok(entity.src && entity.dst);
        }
        else {
            assert.ok(entity.voxel_count > 0);
        }
        checked.push({ type, id: expectedID, kind, namespace: entity.model, voxelCount: entity.voxel_count, faces: entity.face_total, download: strip(got) });
    }
    return checked;
}
async function seismic(s) {
    const p = s.page;
    await s.navigate('seismic');
    const catalog = await data('catalog', {});
    const evidence = [];
    assert.equal(catalog.attributes.length, 8);
    for (const a of catalog.attributes) {
        const pick = p.locator('.picks button').filter({ has: p.locator('small', { hasText: new RegExp('^' + a.id + '$') }) });
        await pick.click();
        await loaded(p, 'figure.slice canvas');
        const canvases = p.locator('figure.slice canvas');
        assert.equal(await canvases.count(), 3);
        const source = await s.download('slices-' + a.id, () => btn(p, '导出显示采样').click());
        const slices = json(source.bytes);
        assert.equal(slices.length, 3);
        assert.ok(slices.every(v => v.attr === a.id && v.fixed && v.source && v.values.length > 0));
        assert.equal(new Set(slices.map(v => v.axis)).size, 3);
        const target = canvases.first();
        const rect = await target.boundingBox();
        const pos = { x: Math.floor(rect.width * .43), y: Math.floor(rect.height * .51) };
        await Promise.all([p.waitForResponse(r => new URL(r.url()).pathname === '/api/v1/data/point' && new URL(r.url()).searchParams.get('attr') === a.id), target.click({ position: pos })]);
        const sample = await s.download('sample-' + a.id, () => btn(p, '导出样点').click());
        const point = json(sample.bytes);
        const plane = slices.find(v => v.axis === 'inline');
        const coords = { IL: point.il, XL: point.xl, k: point.k };
        const row = plane.rows.indexOf(coords[plane.row_axis]), col = plane.cols.indexOf(coords[plane.col_axis]);
        assert.ok(row >= 0 && col >= 0);
        assert.equal(point.il, plane.index);
        assert.equal(plane.values[row][col], point.value);
        assert.equal(point.native_sha256, a.native_sha256);
        const histogram = lastRequest(s, 'histogram', q => q.get('attr') === a.id);
        assert.ok(histogram);
        assert.equal(await p.getByRole('spinbutton', { name: /原生索引/ }).isEnabled(), !!a.arbitrary);
        evidence.push({ attribute: a.id, axes: slices.map(v => [v.axis, v.index]), coordinates: coords, row, col, value: point.value, qc: point.qc, source: point.source, histogram: histogram.url, exportSHA: sample.sha256 });
    }
    await s.shot('seismic-point');
    return evidence;
}
async function units(s) {
    const p = s.page;
    await s.navigate('units');
    const records = [];
    for (const [kind, label] of [['C', /^C ·/], ['F', /^F ·/], ['M_v', /^Mᵥ ·/]]) {
        await p.getByRole('button', { name: label }).click();
        await loaded(p, gpuCanvas);
        await drawReady(p);
        const formats = [];
        for (const stage of ['原始属性', '候选掩膜', '分类', '标签与节点']) {
            await tab(p, stage).click();
            await loaded(p, gpuCanvas);
            formats.push([stage, await btn(p, '导出体素证据').isVisible()]);
        }
        const raw = await s.download('voxel-' + kind, () => btn(p, '导出体素证据').click()), v = json(raw.bytes);
        const node = await s.download('local-node-' + kind, () => btn(p, '导出对象记录').click()), n = json(node.bytes);
        assert.equal(n.kind, kind);
        assert.equal(n.id, Number(v.owner));
        assert.ok(n.voxel_count > 0);
        assert.equal(v.model, n.model);
        assert.equal(Number(v.label), n.id);
        assert.equal(Object.keys(v.raw).length, 8);
        records.push({ kind, node: n.id, namespace: n.model, voxels: n.voxel_count, rawILXLK: [v.il, v.xl, v.k], label: v.label, stages: formats });
    }
    await p.getByRole('button', { name: /^W ·/ }).click();
    await loaded(p);
    assert.ok((await p.locator('#content').innerText()).includes('资料阻塞'));
    assert.equal(await p.locator(gpuCanvas).count(), 0);
    await s.shot('missing-well-unit');
    return records;
}
async function ownershipPages(s) {
    const page = s.page;
    await s.navigate('units');
    await page.getByRole('button', { name: /^C ·/ }).click();
    await loaded(page, gpuCanvas);
    const details = page.locator('details').filter({ has: page.locator('summary', { hasText: '精确体素归属' }) });
    await details.locator('summary').click();
    const exportButton = details.getByRole('button', { name: '导出当前归属页' });
    await exportButton.waitFor({ timeout: 8000 });
    const source = json((await s.download('ownership-node', () => btn(page, '导出对象记录').click())).bytes);
    const seen = new Set(), pages = [];
    for (let pageNumber = 0; pageNumber < 2; pageNumber++) {
        const saved = await s.download('ownership-page-' + pageNumber, () => exportButton.click());
        const coordinates = json(saved.bytes);
        assert.deepEqual(coordinates.coordinate_order, ['IL', 'XL', 'k']);
        assert.equal(coordinates.id, source.id);
        assert.equal(coordinates.model, source.model);
        assert.equal(coordinates.total, source.voxel_count);
        assert.equal(coordinates.offset, seen.size);
        const list = coordinates.items;
        assert.ok(list.length > 0);
        for (const point of list) {
            const key = point.join(',');
            assert.ok(!seen.has(key));
            seen.add(key);
        }
        for (const [il, xl, k] of [list[0], list.at(-1)]) {
            const voxel = await data('voxel', { model: source.model, il, xl, k });
            assert.equal(voxel.label, source.id);
            assert.equal(voxel.owner, source.id);
        }
        pages.push({ offset: coordinates.offset, count: list.length, first: list[0], last: list.at(-1), sha256: saved.sha256 });
        const next = details.getByRole('button', { name: '下一页' });
        if (pageNumber === 0 && await next.isEnabled()) {
            await Promise.all([page.waitForResponse(r => new URL(r.url()).pathname === '/api/v1/data/ownership' && new URL(r.url()).searchParams.get('offset') === String(seen.size)), next.click()]);
            await loaded(page, gpuCanvas);
        }
        else
            break;
    }
    await exportButton.scrollIntoViewIfNeeded();
    await s.shot('local-ownership-pages');
    return { model: source.model, id: source.id, total: source.voxel_count, verifiedCoordinates: seen.size, pages };
}
async function contacts(s) {
    const p = s.page;
    await s.navigate('contacts');
    const records = [];
    for (const [kind, label] of [['flow', /主流动连接/], ['exchange', /介质交换/]]) {
        await p.locator('.picks button').filter({ hasText: label }).click();
        await loaded(p, gpuCanvas);
        await drawReady(p);
        const d = await s.download('contact-' + kind, () => btn(p, '导出对象记录').click());
        const e = json(d.bytes);
        assert.equal(e.kind, kind);
        assert.equal(Object.keys(e.attributes).length, 8);
        assert.deepEqual(e.faces, e.face_counts);
        assert.equal(e.face_total, e.faces.reduce((a, b) => a + b, 0));
        assert.equal(e.total, e.face_total);
        const ref = await data('edge', { model: e.model, id: e.id });
        assert.deepEqual(ref.faces, e.faces);
        assert.equal(ref.src, e.src);
        assert.equal(ref.dst, e.dst);
        const changes = [];
        const ctrls = p.locator('.layer-control input[type=checkbox]');
        assert.ok(await ctrls.count() >= 3);
        for (const t of await ctrls.all()) {
            const label = await t.getAttribute('aria-label');
            await t.uncheck();
            changes.push({ label, checked: await t.isChecked() });
        }
        const canvas = p.locator(gpuCanvas).first(), blank = await crop(canvas, path.join(s.folder, `contact-${kind}-hidden.png`));
        for (const [i, t] of (await ctrls.all()).entries()) {
            await t.check();
            await settle(p);
            const shot = await crop(canvas, path.join(s.folder, `contact-${kind}-layer-${i}.png`));
            const change = compareRasters(blank.raster, shot.raster);
            assert.ok(change.changed >= 2, `Contact layer ${changes[i].label} produced no visible faces`);
            changes[i].changedPixels = change.changed;
            await t.uncheck();
        }
        for (const t of await ctrls.all())
            await t.check();
        records.push({ id: e.id, model: e.model, faces: e.faces, contactCount: e.total, endpoints: [e.src, e.dst], attributes: Object.keys(e.attributes), layers: changes });
    }
    return records;
}
async function comparison(s) {
    const p = s.page;
    await s.navigate('reduction');
    await drawReady(p);
    const canvas = p.locator(gpuCanvas).first();
    const mode = p.locator('[data-action="compare"]');
    assert.equal(await mode.getAttribute('aria-pressed'), 'true');
    const sources = await p.locator('.nsv-source').allInnerTexts();
    const roi = await p.getByLabel('同域 ROI').inputValue();
    assert.equal(sources.length, 2);
    assert.ok(sources.every(src => src.includes(roi)));
    const before = await crop(canvas, path.join(s.folder, 'comparison-oblique.png'));
    await p.getByLabel('视角', { exact: true }).selectOption('top');
    await settle(p);
    const after = await crop(canvas, path.join(s.folder, 'comparison-top.png'));
    const half = (r, side) => { const w = Math.floor(r.width / 2), data = Buffer.alloc(w * r.height * 4); for (let y = 0; y < r.height; y++)
        r.data.copy(data, y * w * 4, (y * r.width + side * w) * 4, (y * r.width + side * w + w) * 4); return { width: w, height: r.height, data }; };
    const deltas = [0, 1].map(side => compareRasters(half(before.raster, side), half(after.raster, side)));
    assert.ok(deltas.every(d => d.changed > 25));
    return { roi, sources, changes: deltas };
}
async function dynamic(s) {
    const p = s.page;
    await s.navigate('dynamic');
    await drawReady(p);
    const canvas = p.locator(gpuCanvas).first();
    const slider = p.getByLabel('实际时间步');
    const original = Number(await slider.inputValue());
    const last = Number(await slider.getAttribute('max'));
    assert.ok(last > original);
    const request = lastRequest(s, 'dynamic', q => q.has('step'));
    assert.ok(request);
    const vars = new URL(request.url).searchParams;
    const startFrame = await data('dynamic', { roi: vars.get('roi'), case: vars.get('case'), step: original }), endFrame = await data('dynamic', { roi: vars.get('roi'), case: vars.get('case'), step: last });
    const index = startFrame.node_pressure_star.findIndex((v, i) => v !== null && endFrame.node_pressure_star[i] !== null && Math.abs(v - endFrame.node_pressure_star[i]) > .0001);
    assert.ok(index >= 0, 'No changing source node');
    const id = index + 1;
    await p.getByLabel('动态对象编号').fill(String(id));
    await btn(p, '查询').click();
    await btn(p, '导出对象时序').waitFor();
    const before = await crop(canvas, path.join(s.folder, 'dynamic-start.png'));
    const visual1 = await kv(p, '压力 p*');
    const start = performance.now();
    await slider.focus();
    await slider.press('End');
    await p.waitForFunction(({ expected }) => [...document.querySelectorAll('.kvrow')].some(el => el.querySelector('dt')?.textContent === '时刻 t*' && Number(el.querySelector('dd')?.textContent.replaceAll(',', '')) === expected), { expected: endFrame.times[last] });
    await settle(p);
    const elapsedMs = performance.now() - start;
    await p.waitForFunction(i => document.querySelector('[aria-label="实际时间步"]')?.value === String(i), last);
    const after = await crop(canvas, path.join(s.folder, 'dynamic-end.png'));
    const visual2 = await kv(p, '压力 p*');
    const downloaded = await s.download('dynamic-node-series', () => btn(p, '导出对象时序').click());
    const series = json(downloaded.bytes);
    assert.equal(series.node_pressure_star[original], startFrame.node_pressure_star[index]);
    assert.equal(series.node_pressure_star[last], endFrame.node_pressure_star[index]);
    for (const [shown, expected] of [[visual1, startFrame.node_pressure_star[index]], [visual2, endFrame.node_pressure_star[index]]])
        assert.ok(Math.abs(Number(norm(shown)) - expected) < .001, `UI p* ${shown}, array p* ${expected}`);
    const change = compareRasters(before.raster, after.raster);
    assert.ok(change.changed > 10, 'No visible time-dependent color change');
    await s.shot('dynamic-time-query');
    return { id, startStep: original, endStep: last, times: [startFrame.times[original], endFrame.times[last]], values: [visual1, visual2], exact: [startFrame.node_pressure_star[index], endFrame.node_pressure_star[index]], change, elapsedMs };
}
async function lifecycle(s) {
    const page = s.page;
    await s.navigate('model');
    await tab(page, '节点').click();
    await loaded(page, '[aria-label="对象 ID"]');
    await page.getByLabel('对象 ID', { exact: true }).fill('3');
    await btn(page, '筛选').click();
    await btn(page, '导出对象记录').waitFor();
    const namespace = page.getByLabel('网络命名空间');
    const original = await namespace.inputValue();
    const next = await namespace.locator('option').evaluateAll(options => options.find(o => o.value !== 'full__block16' && o.value !== o.parentElement.value)?.value);
    assert.ok(next, 'Need a second real model namespace');
    await namespace.selectOption(next);
    await loaded(page, gpuCanvas);
    assert.equal(await page.getByLabel('对象 ID', { exact: true }).inputValue(), '');
    assert.equal(await btn(page, '导出对象记录').count(), 0, 'Previous selection survived the namespace switch');
    assert.ok((await page.locator('.viewer-meta').innerText()).includes(next));
    await s.navigate('jobs');
    await page.getByLabel('筛选任务').waitFor();
    await s.navigate('history');
    const offset = s.requests.length;
    await delay(2400); // exceeds the published 2.2-second jobs polling interval
    const residualPolls = s.requests.slice(offset).filter(r => new URL(r.url).pathname.startsWith('/api/v1/jobs'));
    assert.equal(residualPolls.length, 0, 'Jobs page continued polling after navigation');
    await page.goBack();
    await loaded(page, '[aria-label="筛选任务"]');
    assert.equal(new URL(page.url()).hash, '#jobs');
    await page.goForward();
    await loaded(page, '[aria-label="评价时段"]');
    assert.equal(new URL(page.url()).hash, '#history');
    return { originalNamespace: original, nextNamespace: next, selectionCleared: true, pollObservationMs: 2400, residualPolls: 0, back: '#jobs', forward: '#history' };
}
export async function verifyPages(s) {
    const p = s.page;
    await s.check('full-object-query', ['S05', 'S06', 'S08'], () => exactFilters(s));
    await s.check('seismic-eight-native-slices', ['S03', 'S27'], () => seismic(s));
    await s.check('units-ownership-and-stages', ['S07', 'S19', 'S28'], () => units(s));
    await s.check('exact-local-ownership-pages', ['S07', 'S28'], () => ownershipPages(s));
    await s.check('contact-faces-and-layers', ['S08', 'S28'], () => contacts(s));
    await s.check('same-ROI-split-camera', ['S11', 'S29'], () => comparison(s));
    await s.check('dynamic-timestep-and-node', ['S27', 'S29'], () => dynamic(s));
    await s.check('history-filter-and-tooltip', ['S18', 'S27'], async () => {
        await s.navigate('history');
        const filter = p.getByLabel('评价时段');
        await filter.selectOption('holdout');
        await loaded(p, '.chartbox svg');
        const rows = p.locator('.panel').filter({ has: p.getByRole('heading', { name: '评价记录' }) }).locator('tbody tr');
        assert.ok(await rows.count() > 0);
        assert.ok((await rows.allTextContents()).every(t => t.includes('留出')));
        const chart = p.locator('.chartbox svg').first();
        await chart.hover();
        const tip = await p.locator('.charttip').first().innerText();
        assert.ok(tip.includes('·'), tip);
        return { phase: 'holdout', rows: await rows.count(), tooltip: tip };
    });
    await s.check('view-and-navigation-lifecycle', ['S02', 'S12', 'S29'], () => lifecycle(s));
    await s.check('simulation-field-gate', ['S14', 'S17', 'S21'], async () => {
        await s.navigate('simulation');
        const synthetic = await s.download('synthetic-wells', () => btn(p, '原始 CSV').click());
        const csv = synthetic.bytes.toString('utf8');
        assert.ok(csv.includes('bhp_mpa') && csv.includes('end_day'));
        await tab(p, '现场门禁').click();
        await loaded(p, '.kvrow');
        const body = await p.locator('#content').innerText();
        assert.match(body, /现场计算阻塞/);
        assert.match(body, /PV/);
        await s.shot('field-gate');
        return { syntheticCSV: strip(synthetic), gate: body.slice(0, 1200) };
    });
}
