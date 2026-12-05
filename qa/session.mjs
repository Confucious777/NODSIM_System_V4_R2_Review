import path from 'node:path';
import fsp from 'node:fs/promises';
import assert from 'node:assert/strict';
import { base, saveJSON, settle, snapshot, PNG, sha } from './browser.mjs';
export const gpuCanvas = 'canvas[data-role="webgl"]';
export const viewer = 'section.nsv-viewer';
export const cleanName = str => str.replace(/[^\w.-]+/g, '-');
export function blocked(reason) { throw Object.assign(new Error(reason), { blocked: true }); }
export async function go(page, key, cold = false) {
    let wall = performance.now();
    let pageStart = 0;
    if (cold) {
        await page.goto(`${base}/#${key}`, { waitUntil: 'domcontentloaded' });
        const login = page.getByRole('button', { name: /登\s*录/ });
        const activeNav = page.locator('#nav a[aria-current="page"]');
        await login.or(activeNav).first().waitFor({ timeout: 10000 });
        if (new URL(page.url()).pathname === '/login.html') {
            // Exclude the initial login screen from workspace rendering measurements.
            wall = performance.now();
            await login.click();
            await page.waitForURL(`${base}/#${key}`);
        }
    } else {
        pageStart = await page.evaluate(() => performance.now());
        const link = page.locator(`#nav a[href="#${key}"]`);
        if (new URL(page.url()).hash !== `#${key}`)
            await link.click();
    }
    await page.waitForFunction(k => {
        const c = document.querySelector('#content');
        return document.querySelector('#nav a[aria-current="page"]')?.hash === '#' + k && c && c.getAttribute('aria-busy') !== 'true' &&
            !c.querySelector('.loading') && c.innerText.trim().length > 0;
    }, key, { timeout: 60000 });
    await settle(page);
    return { wallToContentAndPaintMs: performance.now() - wall, pageStart, browserReadyAt: await page.evaluate(() => performance.now()), cold };
}
export async function drawReady(page, timeout = 14000) {
    await page.waitForFunction(selector => {
        const canvas = document.querySelector(selector);
        const obs = canvas && window.__nodsimBrowserQA.canvas(canvas);
        return !!(obs?.drawCalls > 0 && obs.verticesSubmitted >= 3);
    }, gpuCanvas, { timeout });
    await settle(page);
}
// All full-page captures use unmodified presentation. Canvas-only captures suppress the
// sibling orientation HUD so changed labels cannot count as changed geometry.
export async function crop(locator, filepath) {
    const bytes = await locator.screenshot({ path: filepath, timeout: 14000, style: '.nsv-hud { visibility: hidden !important; }' });
    return { raster: PNG.sync.read(bytes), sha256: sha(bytes) };
}
export class Session {
    constructor(folder, inst, cdp) { Object.assign(this, inst); this.folder = folder; this.cdp = cdp; this.checks = []; this.pages = []; }
    async check(id, acceptance, fn) {
        const started = Date.now();
        this.stage(id);
        let result;
        try {
            const detail = await fn();
            result = { status: 'PASS', detail: detail ?? null };
        }
        catch (e) {
            result = { status: e.blocked ? 'BLOCKED' : 'FAIL', error: String(e.message || e), stack: e.stack?.split('\n').slice(0, 7).join('\n') };
            const target = `failure-${cleanName(id)}.png`;
            try {
                await this.page.screenshot({ path: path.join(this.folder, target), timeout: 5000 });
                result.screenshot = target;
            }
            catch { }
        }
        this.checks.push({ id, acceptance, utc: new Date(started).toISOString(), elapsedMs: Date.now() - started, ...result });
        await saveJSON(path.join(this.folder, 'checks.json'), this.checks);
        console.log(id, result.status, result.error?.split('\n')[0] || '');
        return result;
    }
    async navigate(key, cold = false) { this.stage(`page-${key}`); return go(this.page, key, cold); }
    async shot(name) { const file = cleanName(name) + '.png'; await this.page.screenshot({ path: path.join(this.folder, file), timeout: 15000 }); return file; }
    async read(name) { const data = await snapshot(this.page); await saveJSON(path.join(this.folder, cleanName(name) + '.json'), data); return data; }
    async download(name, click) {
        const start = performance.now();
        const [d] = await Promise.all([this.page.waitForEvent('download', { timeout: 30000 }), click()]);
        const sub = path.join(this.folder, 'downloads');
        await fsp.mkdir(sub, { recursive: true });
        const ext = path.extname(path.basename(d.suggestedFilename())).replace(/[^.a-zA-Z0-9]/g, '').slice(0, 12);
        const file = path.join(sub, cleanName(name) + ext);
        await d.saveAs(file);
        assert.equal(await d.failure(), null);
        const bytes = await fsp.readFile(file);
        assert.ok(bytes.length > 0, 'Download was empty');
        return { file: 'downloads/' + path.basename(file), name: d.suggestedFilename(), size: bytes.length, sha256: sha(bytes), elapsedMs: performance.now() - start, bytes };
    }
}
