import path from 'node:path';
import fs from 'node:fs/promises';
import assert from 'node:assert/strict';
import { openBrowser, instrument, memory, outRoot, PNG, sha, saveJSON, delay, qa } from './browser.mjs';
import { Session, drawReady, crop, gpuCanvas } from './session.mjs';
import { routes, checkIDs } from './contract.mjs';
import { shapePixels, verdict } from './measures.mjs';
import { inspectLaunch } from './launch.mjs';
const args = new Set(process.argv.slice(2));
const known = ['--wait', '--layout-only', '--interactions-only', '--jobs', '--small-only', '--large-only', '--jobs-only'];
for (const a of args)
    if (!known.includes(a))
        throw Error(`Unknown option ${a}`);
const both = (a, b) => args.has(a) && args.has(b);
if (both('--small-only', '--large-only') || both('--layout-only', '--interactions-only') || args.has('--jobs-only') && !args.has('--jobs'))
    throw Error('Incompatible options');
const run = path.join(outRoot, new Date().toISOString().replace(/[:.]/g, '-'));
await fs.mkdir(run, { recursive: true });
console.log('Evidence', run);
let launch = await inspectLaunch();
for (let tries = 0; !launch.ready && args.has('--wait') && tries < 50; tries++) {
    await delay(4000);
    launch = await inspectLaunch();
}
await saveJSON(path.join(run, 'launch.json'), launch);
const contract = await fs.readFile(path.join(qa, '../web/ui-contract.md'), 'utf8');
const listed = [...contract.matchAll(/`\/#([a-z]+)`/g)].map(m => m[1]);
assert.deepEqual(listed.slice(0, 10), routes.map(([id]) => id), 'QA route set differs from web/ui-contract.md');
if (!launch.ready) {
    console.error('BLOCKED', launch.issues);
    process.exit(2);
}
const { browser, cdp, env } = await openBrowser();
const summary = { utc: new Date().toISOString(), base: launch.base, args: [...args], env, results: [] };
try {
    for (const size of [[1920, 1080], [1366, 768]].filter(([w]) => !(w === 1366 && args.has('--large-only') || w === 1920 && args.has('--small-only')))) {
        const label = size.join('x'), folder = path.join(run, label);
        await fs.mkdir(folder, { recursive: true });
        const s = new Session(folder, await instrument(browser, size), cdp), page = s.page;
        try {
            if (!args.has('--interactions-only') && !args.has('--jobs-only')) {
                for (const [idx, [key, title, glRequired]] of routes.entries()) {
                    const prefix = `${String(idx + 1).padStart(2, '0')}-${key}`;
                    await s.check(`layout-${key}`, checkIDs.shell, async () => {
                        const timing = await s.navigate(key, idx === 0);
                        let glWaitError = null;
                        if (glRequired) {
                            if (await page.locator(gpuCanvas).count() || !(await page.locator('#content').innerText()).match(/三维视窗暂不可用|暂无三维场景|数据暂不可用|重试读取/)) {
                                try {
                                    await drawReady(page);
                                }
                                catch (e) {
                                    glWaitError = e.message;
                                }
                            }
                        }
                        const raw = await s.read(prefix);
                        const first = raw.canvases.find(c => c.observation?.firstGeometryAt != null);
                        timing.firstDrawFromRouteMs = first ? first.observation.firstGeometryAt - timing.pageStart : null;
                        timing.readyFromRouteMs = timing.browserReadyAt - timing.pageStart;
                        const screen = await page.screenshot({ path: path.join(folder, prefix + '.png') });
                        const { width, height } = PNG.sync.read(screen);
                        const info = { key, screen: prefix + '.png', sha256: sha(screen), width, height, timing, glWaitError, htmlWarnings: raw.warnings };
                        s.pages.push(info);
                        assert.equal(raw.heading, title);
                        assert.equal(raw.selectedNav, '#' + key);
                        assert.deepEqual([width, height], size);
                        assert.equal(raw.documentWidth, size[0], 'Horizontal overflow at this viewport');
                        assert.ok(await page.locator('#content .panel').count() > 0, 'Route has no workspace panels: ' + raw.text.slice(0, 210));
                        assert.equal(await page.locator('#nav a').count(), 10);
                        return info;
                    });
                    if (glRequired)
                        await s.check(`geometry-${key}`, checkIDs.geometry, async () => {
                            const canvas = page.locator(gpuCanvas).first();
                            assert.ok(await canvas.count(), 'No WebGL canvas. ' + (await page.locator('#content').innerText()).slice(0, 400));
                            const obs = await canvas.evaluate(c => window.__nodsimBrowserQA.canvas(c));
                            assert.ok(obs?.drawCalls > 0 && obs.verticesSubmitted >= 3, 'No model draw into default framebuffer');
                            const snap = await crop(canvas, path.join(folder, prefix + '-canvas.png'));
                            const { count, occupiedCells } = shapePixels(snap.raster);
                            const scene = await page.locator('.viewer-meta').allInnerTexts();
                            const meta = await page.locator('.nsv-meta').allInnerTexts();
                            assert.ok(count >= 30 && occupiedCells >= 2, `Insufficient visible interior geometry: ${count} pixels across ${occupiedCells} cells`);
                            return { observation: obs, chromaticInteriorPixels: count, occupiedCells, scene, meta, screenshot: prefix + '-canvas.png', sha256: snap.sha256 };
                        });
                    if (key === 'model')
                        await saveJSON(path.join(folder, 'model-memory.json'), await memory(cdp, true));
                }
            }
            if (!args.has('--layout-only') && !args.has('--jobs-only')) {
                if (page.url() === 'about:blank')
                    await s.navigate('model', true);
                const { verifyInteractions } = await import('./interactions.mjs');
                await verifyInteractions(s);
            }
            if (args.has('--jobs') && size[0] === 1920) {
                if (page.url() === 'about:blank')
                    await s.navigate('jobs', true);
                const { verifyJobs } = await import('./jobs.mjs');
                await verifyJobs(s);
            }
            await s.check('browser-diagnostics', ['S24', 'S26', 'S30'], async () => {
                const confirmed = s.events.filter(e => ['page-exception', 'page-crash', 'egress-blocked', 'websocket-blocked', 'console-assert', 'console-error', 'http-error'].includes(e.kind) || e.kind === 'network-exception' && !/ERR_ABORTED/.test(e.error));
                assert.equal(confirmed.length, 0, JSON.stringify(confirmed.slice(0, 5)));
                return { observed: s.events.length, consoleWarnings: s.events.filter(e => e.kind === 'console-warning').length, aborted: s.events.filter(e => e.error?.includes('ERR_ABORTED')).length };
            });
        }
        catch (e) {
            await s.check('suite-error', [], () => { throw e; });
        }
        finally {
            await saveJSON(path.join(folder, 'pages.json'), s.pages);
            await saveJSON(path.join(folder, 'events.json'), s.events);
            await saveJSON(path.join(folder, 'requests.json'), s.requests);
            await s.context.close();
            summary.results.push({ size, status: verdict(s.checks), checks: s.checks.map(({ id, status, error }) => ({ id, status, error })) });
        }
    }
}
finally {
    await browser.close();
    const after = await inspectLaunch();
    await saveJSON(path.join(run, 'launch-end.json'), after);
    const endHashes = new Map(after.files.map(f => [f.path, f.sha256]));
    const changes = launch.files.filter(f => !f.path.includes('/api/') && endHashes.get(f.path) !== f.sha256).map(f => f.path);
    summary.assetChangesDuringRun = changes;
    summary.finishedUtc = new Date().toISOString();
    summary.status = verdict(summary.results);
    await saveJSON(path.join(run, 'summary.json'), summary);
}
console.log('Suite', summary.status, run);
process.exitCode = summary.status === 'PASS' ? 0 : summary.status === 'BLOCKED' ? 2 : 1;
