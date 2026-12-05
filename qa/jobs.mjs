import assert from 'node:assert/strict';
import fsp from 'node:fs/promises';
import path from 'node:path';
import { api, base, root, delay, saveJSON, sha } from './browser.mjs';
import { blocked, crop, drawReady, gpuCanvas } from './session.mjs';
import { shapePixels } from './measures.mjs';
const terminal = new Set(['succeeded', 'failed', 'blocked', 'cancelled', 'interrupted']);
const jobUrl = id => '/api/v1/jobs/' + encodeURIComponent(id);
const withoutBytes = ({ bytes, ...rest }) => rest;
async function postViaUI(page, uri, click) {
    const [response] = await Promise.all([page.waitForResponse(r => new URL(r.url()).pathname === uri && r.request().method() === 'POST', { timeout: 15000 }), click()]);
    const payload = await response.json();
    assert.ok(response.ok(), `POST ${uri} HTTP ${response.status()}: ${JSON.stringify(payload)}`);
    return { payload, status: response.status(), url: response.url(), request: response.request().postDataJSON() };
}
async function submit(s, engine) {
    const page = s.page;
    await s.navigate('jobs');
    if (await page.getByRole('tab', { name: '后台任务' }).getAttribute('aria-selected') !== 'true')
        await page.getByRole('tab', { name: '后台任务' }).click();
    const open = page.getByRole('button', { name: '提交计算任务', exact: true });
    await open.waitFor();
    if (!await open.isEnabled())
        blocked('Job submission disabled: ' + await open.getAttribute('title'));
    await open.click();
    const dlg = page.getByRole('dialog', { name: '提交计算任务' });
    const input = dlg.getByLabel('计算引擎', { exact: true });
    const list = await input.locator('option').evaluateAll(opts => opts.map(o => o.value));
    if (!list.includes(engine)) {
        await dlg.getByRole('button', { name: '取消', exact: true }).click();
        blocked(`Unavailable engine ${engine}, registered choices: ${list.join(', ')}`);
    }
    await input.selectOption(engine);
    const posted = await postViaUI(page, '/api/v1/jobs', () => dlg.getByRole('button', { name: '提交到后台' }).click());
    assert.equal(posted.status, 202);
    assert.equal(posted.request.engine_id, engine);
    assert.equal(posted.request.project_id, 'yingmai');
    const id = posted.payload.job_id || posted.payload.id;
    assert.ok(id);
    return { id, posted };
}
async function finish(id, deadline = 90000) {
    const trail = [];
    const start = performance.now();
    while (performance.now() - start < deadline) {
        const j = await api(jobUrl(id));
        if (!trail.length || trail.at(-1).status !== j.status || trail.at(-1).phase !== j.phase)
            trail.push({ elapsedMs: performance.now() - start, status: j.status, phase: j.phase, progress: j.progress });
        if (terminal.has(j.status))
            return { trail, job: j, observedWaitMs: performance.now() - start };
        await delay(400);
    }
    throw Error(`Polling timed out for ${id}: ${JSON.stringify(trail)}`);
}
async function showOwn(s, id) {
    const p = s.page;
    await s.navigate('jobs');
    const tab = p.getByRole('tab', { name: '后台任务' });
    if (await tab.getAttribute('aria-selected') !== 'true')
        await tab.click();
    await p.getByLabel('筛选任务').fill(id);
    await p.waitForFunction(job => [...document.querySelectorAll('.panel')].find(x => x.querySelector('h2')?.innerText === '任务详情')?.innerText.includes(job), id, { timeout: 10000 });
}
// These two published engine CSVs contain simple numeric/type fields. Use column
// names from the checked bytes, independent of the popup's representation.
async function readPublishedRows(artifact) {
    const url = new URL(artifact.download_url, base);
    assert.equal(url.origin, base);
    const response = await fetch(url, { redirect: 'error', signal: AbortSignal.timeout(10000) });
    assert.equal(response.status, 200);
    const bytes = Buffer.from(await response.arrayBuffer());
    assert.equal(sha(bytes), artifact.sha256);
    const lines = bytes.toString('utf8').replace(/^\uFEFF/, '').trim().split(/\r?\n/);
    const names = lines.shift().split(',');
    return lines.map(line => Object.fromEntries(line.split(',').map((value, i) => [names[i], value])));
}
async function verifyResult(s, id, engine, relativeReference) {
    const outcome = await finish(id), dir = path.join(s.folder, 'jobs');
    await fsp.mkdir(dir, { recursive: true });
    const events = (await api(jobUrl(id) + '/events?after_seq=0')).items;
    await saveJSON(path.join(dir, id + '.json'), { ...outcome, events });
    assert.equal(outcome.job.status, 'succeeded', JSON.stringify(outcome.job.error));
    assert.ok(events.length > 1 && events.every((e, i) => e.job_id === id && (!i || e.seq > events[i - 1].seq)), 'No ordered events for the submitted task');
    const manifest = await api(jobUrl(id) + '/manifest');
    await saveJSON(path.join(dir, id + '-manifest.json'), manifest);
    assert.equal(manifest.status, 'succeeded');
    assert.equal(manifest.job_id, id);
    assert.equal(outcome.job.engine_id, engine);
    assert.equal(manifest.engine_version, outcome.job.request.engine_version);
    if (relativeReference) {
        const reference = JSON.parse((await fsp.readFile(path.join(root, relativeReference), 'utf8')).replace(/^\uFEFF/, ''));
        if (engine === 'yingmai.full_graph')
            for (const [k, v] of Object.entries(reference.metrics)) {
                if (k !== 'elapsed_s')
                    assert.deepEqual(manifest.metrics[k], v, `Reference mismatch ${k}`);
            }
        else
            for (const k of ['node_counts', 'edge_counts', 'assigned_voxels', 'unassigned_voxels'])
                assert.deepEqual(manifest.metrics[k], reference[k], `Reference mismatch ${k}`);
    }
    await showOwn(s, id);
    const page = s.page;
    const fromUI = page.getByRole('button', { name: '导出清单 JSON' });
    await fromUI.waitFor({ timeout: 15000 });
    const exported = await s.download(engine + '-manifest', () => fromUI.click());
    const m = JSON.parse(exported.bytes.toString().replace(/^\uFEFF/, ''));
    assert.equal(m.job_id, id);
    assert.deepEqual(m.metrics, manifest.metrics);
    const arts = (await api(jobUrl(id) + '/artifacts')).items;
    assert.ok(arts.length);
    const art = arts.find(x => x.relative_path?.includes('metrics.json')) || arts.find(x => x.relative_path?.endsWith('.json')) || arts[0];
    const href = art.download_url || '/api/v1/artifacts/' + art.id + '/download';
    const link = page.locator(`a[href$="${href}"]`).first();
    assert.ok(await link.count());
    const data = await s.download(engine + '-result', () => link.click());
    assert.equal(data.sha256, art.sha256);
    assert.equal(data.size, art.size_bytes);
    const dlog = await s.download(engine + '-events', () => page.getByRole('button', { name: '导出日志' }).click());
    assert.ok(dlog.bytes.toString('utf8').includes(String(events[0].message)), 'First backend log message missing from the downloaded UI log');
    await s.shot(engine + '-completed');
    const resultLink = page.getByRole('link', { name: '打开计算结果' });
    const popupRequestStart = s.requests.length;
    const [detail] = await Promise.all([page.waitForEvent('popup'), resultLink.click()]);
    let resultView;
    try {
        await detail.waitForFunction(engine => document.querySelector('#resHead')?.textContent === engine, engine, { timeout: 16000 });
        assert.equal(new URL(detail.url()).searchParams.get('job'), id);
        const resultMetrics = JSON.parse(await detail.locator('#metrics').textContent());
        assert.deepEqual(resultMetrics, manifest.metrics);
        await detail.locator('#downloads a').first().waitFor();
        const popupRequests = s.requests.slice(popupRequestStart);
        const viewRequest = popupRequests.find(r => new URL(r.url).pathname === jobUrl(id) + '/view' && r.status === 200);
        const view = viewRequest ? await api(viewRequest.url) : null;
        if (view) {
            assert.equal(view.engine_id, engine);
            assert.equal(view.job_id, id);
        }
        resultView = { kind: engine === 'yingmai.full_graph' ? 'topology' : 'geometry', url: detail.url(),
            transport: view ? 'view API' : 'published artifacts', registeredDownloads: await detail.locator('#downloads a').count(),
            observedRequests: popupRequests.map(({ url, status }) => ({ url, status })) };
        assert.equal(resultView.registeredDownloads, arts.length);
        if (engine === 'yingmai.full_graph') {
            assert.ok((await detail.locator('#chartArea').innerText()).replaceAll(',', '').includes('355572'));
        }
        else {
            await drawReady(detail);
            const nodes = await readPublishedRows(arts.find(a => a.role === 'nodes'));
            const edges = await readPublishedRows(arts.find(a => a.role === 'edges'));
            assert.equal(nodes.length, 16);
            assert.equal(edges.length, 22);
            const canvas = detail.locator(gpuCanvas).first(), screenshot = await crop(canvas, path.join(s.folder, engine + '-result-canvas.png'));
            const pixels = shapePixels(screenshot.raster);
            assert.ok(pixels.count > 30 && pixels.occupiedCells >= 2);
            for (const [x, y] of pixels.candidates) {
                await canvas.click({ position: { x, y } });
                const selection = detail.locator('#selection pre');
                if (await selection.count()) {
                    const picked = JSON.parse(await selection.textContent());
                    const readout = await detail.locator('.nsv-readout').innerText();
                    const key = picked['节点 ID'] ?? picked['边键'] ?? picked.node_id ?? readout.match(/\bID\s+([^\s|]+)/)?.[1];
                    assert.ok(key !== undefined, 'Selected result must expose an original ID');
                    if (view)
                        assert.deepEqual(picked, view.details[String(key)]);
                    if (String(key).includes(':')) {
                        const [kind, ordinal] = String(key).split(':');
                        const edge = edges.filter(e => e.edge_type === kind)[Number(ordinal) - 1];
                        assert.equal(Number(picked.src ?? picked.src_id), Number(edge.src_id));
                        assert.equal(Number(picked.dst ?? picked.dst_id), Number(edge.dst_id));
                    }
                    else {
                        const node = nodes.find(n => Number(n.node_id) === Number(key));
                        assert.ok(node);
                        for (const [label, col] of [['XL', 'xl_mean'], ['IL', 'il_mean'], ['k', 'k_mean']])
                            assert.equal(Number(picked[label] ?? picked[col]), Number(node[col]));
                    }
                    resultView.picked = { key, data: picked };
                    break;
                }
            }
            assert.ok(resultView.picked, 'No source-bound result geometry pick');
            resultView.geometry = { visiblePixels: pixels.count, occupiedCells: pixels.occupiedCells, counts: { nodes: nodes.length, edges: edges.length } };
        }
        await detail.screenshot({ path: path.join(s.folder, engine + '-opened-result.png') });
    }
    finally {
        await detail.close();
    }
    return { id, resultView, status: outcome.job.status, trail: outcome.trail, observedWaitMs: outcome.observedWaitMs, elapsedEngineSec: manifest.metrics.elapsed_s,
        metrics: manifest.metrics, events: events.length, artifactCount: arts.length, result: withoutBytes(data), manifest: withoutBytes(exported), log: withoutBytes(dlog) };
}
export async function verifyJobs(s) {
    const page = s.page;
    for (const [engine, ref, acceptance] of [
        ['yingmai.full_graph', 'handoff/04_参考程序/example_result/topology_metrics.json', ['S09', 'S12', 'S13']],
        ['yingmai.static24', 'handoff/08_历史规范/fixtures/expected_summary.json', ['S10', 'S12', 'S13']]
    ]) {
        await s.check('job-' + engine, acceptance, async () => {
            const { id, posted } = await submit(s, engine);
            const beforeLeave = await api(jobUrl(id));
            await s.navigate('history');
            await page.reload({ waitUntil: 'domcontentloaded' });
            await s.navigate('jobs');
            const result = await verifyResult(s, id, engine, ref);
            return { http: posted.status, request: posted.request, statusBeforeLeaving: beforeLeave.status, ...result };
        });
    }
    await s.check('job-cancel-retry', ['S12', 'S13'], async () => {
        const engine = 'yingmai.full_graph';
        const { id } = await submit(s, engine);
        // Only operate on the ID returned by this invocation's submit button.
        await showOwn(s, id);
        const stop = page.getByRole('button', { name: '取消任务', exact: true });
        if (!await stop.isEnabled()) {
            const j = await api(jobUrl(id));
            blocked(`Task ${id} already ${j.status} before cancellation`);
        }
        await stop.click();
        const modal = page.getByRole('dialog', { name: '取消任务' });
        assert.ok((await modal.innerText()).includes(id));
        await postViaUI(page, jobUrl(id) + '/cancel', () => modal.getByRole('button', { name: '确认取消' }).click());
        const cancelled = await finish(id);
        assert.equal(cancelled.job.status, 'cancelled');
        const noArtifacts = await api(jobUrl(id) + '/artifacts');
        assert.equal(noArtifacts.items.length, 0);
        await saveJSON(path.join(s.folder, 'jobs', id + '-cancelled.json'), { ...cancelled, events: await api(jobUrl(id) + '/events'), artifacts: noArtifacts });
        await showOwn(s, id);
        const retry = page.getByRole('button', { name: '重试', exact: true });
        await page.waitForFunction(() => [...document.querySelectorAll('button')].some(b => b.textContent === '重试' && !b.disabled), undefined, { timeout: 9000 });
        await s.shot('job-cancelled');
        await retry.click();
        const confirm = page.getByRole('dialog', { name: '重试任务' });
        assert.ok((await confirm.innerText()).includes(id));
        const retried = await postViaUI(page, jobUrl(id) + '/retry', () => confirm.getByRole('button', { name: '创建重试任务' }).click());
        const newId = retried.payload.job_id || retried.payload.id;
        assert.notEqual(newId, id);
        assert.equal(retried.payload.parent_job_id, id);
        const result = await finish(newId);
        await saveJSON(path.join(s.folder, 'jobs', newId + '-retry.json'), { ...result, events: await api(jobUrl(newId) + '/events') });
        assert.equal(result.job.status, 'succeeded');
        return { cancelled: id, cancelledStatus: cancelled.job.status, publishedAfterCancel: noArtifacts.items.length, retry: newId, parentJob: result.job.parent_job_id, retryStatus: result.job.status };
    });
}
