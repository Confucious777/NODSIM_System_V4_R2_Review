import fs from 'node:fs';
import fsp from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import { execFile, execFileSync } from 'node:child_process';
import { promisify } from 'node:util';
import { createHash } from 'node:crypto';
import { allowURL, localBase, shapePixels } from './measures.mjs';
export const qa = path.dirname(fileURLToPath(import.meta.url));
export const root = path.dirname(qa);
export const base = localBase();
export const outRoot = path.join(root, 'evidence', 'browser');
const require = createRequire(import.meta.url);
const deps = [process.env.NODSIM_QA_NODE_MODULES, ...(process.env.NODE_PATH || '').split(path.delimiter)].filter(Boolean);
const appsPath = path.join(process.env.ProgramFiles || 'C:/Program Files', 'WindowsApps');
try {
    for (const name of fs.readdirSync(appsPath).filter(n => n.startsWith('OpenAI.CodexPrimaryRuntime.')).sort().reverse()) {
        deps.push(path.join(appsPath, name, 'dependencies', 'node', 'node_modules'));
    }
}
catch { /* Standard Node module resolution and the explicit env var still apply. */ }
if (!deps.length && process.platform === 'win32') {
    try {
        const installed = execFileSync('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command',
            "(Get-AppxPackage -Name 'OpenAI.CodexPrimaryRuntime*' | Sort-Object Version -Descending | Select-Object -First 1).InstallLocation"], { encoding: 'utf8', windowsHide: true, timeout: 6000 }).trim();
        if (installed)
            deps.push(path.join(installed, 'dependencies', 'node', 'node_modules'));
    }
    catch { /* Standard Node module resolution is also supported. */ }
}
function dep(name) {
    try {
        return require(name);
    }
    catch {
        for (const dir of deps) {
            try {
                return require(require.resolve(name, { paths: [dir] }));
            }
            catch { /* next installed location */ }
        }
    }
    throw Error(`Missing local package ${name}. Set NODSIM_QA_NODE_MODULES to its installed node_modules directory.`);
}
export const { chromium } = dep('playwright-core');
export const { PNG } = dep('pngjs');
export const sha = bytes => createHash('sha256').update(bytes).digest('hex');
export const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
export async function saveJSON(file, data) { await fsp.writeFile(file, JSON.stringify(data, null, 2) + '\n', 'utf8'); }
export async function api(endpoint) {
    const url = new URL(endpoint, base);
    if (url.origin !== base)
        throw Error('API origin outside NODSIM');
    const res = await fetch(url, { redirect: 'error', signal: AbortSignal.timeout(30000) });
    const body = await res.json();
    if (!res.ok)
        throw Error(`${url.pathname} HTTP ${res.status} ${JSON.stringify(body).slice(0, 320)}`);
    return body;
}
export async function openBrowser() {
    const browserPath = [process.env.NODSIM_QA_BROWSER,
        path.join(process.env.ProgramFiles || 'C:/Program Files', 'Google', 'Chrome', 'Application', 'chrome.exe'),
        path.join(process.env['ProgramFiles(x86)'] || 'C:/Program Files (x86)', 'Microsoft', 'Edge', 'Application', 'msedge.exe'),
        chromium.executablePath()].find(p => p && fs.existsSync(p));
    if (!browserPath)
        throw Error('Local Chrome/Edge unavailable. Set NODSIM_QA_BROWSER.');
    const args = ['--disable-background-networking', '--disable-component-update', '--disable-domain-reliability',
        '--disable-sync', '--no-default-browser-check', '--no-first-run', '--disable-breakpad', '--disable-extensions',
        '--disable-quic', '--proxy-server=http://127.0.0.1:9', '--proxy-bypass-list=127.0.0.1',
        '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1', '--force-webrtc-ip-handling-policy=disable_non_proxied_udp'];
    const browser = await chromium.launch({ executablePath: browserPath, headless: true, args });
    const cdp = await browser.newBrowserCDPSession();
    const gpu = await cdp.send('SystemInfo.getInfo').catch(e => ({ reason: e.message }));
    const { gpu: info } = gpu;
    const env = { utc: new Date().toISOString(), browserPath, browser: browser.version(), os: `${os.type()} ${os.release()} ${os.arch()}`,
        cpu: os.cpus()[0]?.model, logicalProcessors: os.cpus().length, hostRamBytes: os.totalmem(), launchFlags: args,
        gpu: info ? { devices: info.devices, glRenderer: info.auxAttributes?.glRenderer, glVendor: info.auxAttributes?.glVendor,
            displayType: info.auxAttributes?.displayType, featureStatus: info.featureStatus } : gpu.reason,
        automationVersion: dep('playwright-core/package.json').version, node: process.version };
    return { browser, cdp, env };
}
const execFileAsync = promisify(execFile);
export async function memory(cdp, gpuCounters = false) {
    const { processInfo } = await cdp.send('SystemInfo.getProcessInfo');
    const processes = processInfo.filter(p => ['GPU', 'renderer', 'browser'].includes(p.type));
    const ids = processes.map(p => Number(p.id)).filter(i => Number.isSafeInteger(i) && i > 0);
    if (process.platform !== 'win32' || !ids.length)
        return { processes, reason: 'OS working-set counters unavailable' };
    const cmd = `$ErrorActionPreference='SilentlyContinue'; $rows=@(Get-Process -Id ${ids.join(',')} | Select-Object Id,WorkingSet64,PrivateMemorySize64); $video=@(); ` +
        (gpuCounters ? `$video=@(Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUProcessMemory | Where-Object { $_.Name -match '^pid_(${processes.filter(p => p.type === 'GPU').map(p => Number(p.id)).join('|')})_' } | Select-Object Name,DedicatedUsage,SharedUsage); ` : '') +
        '[pscustomobject]@{os=$rows;video=$video} | ConvertTo-Json -Depth 4 -Compress';
    try {
        const { stdout } = await execFileAsync('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command', cmd], { windowsHide: true, timeout: 10000 });
        const result = JSON.parse(stdout.replace(/^\uFEFF/, ''));
        return { utc: new Date().toISOString(), processes: processes.map(p => { const r = result.os.find(x => x.Id === p.id); return { type: p.type, pid: p.id, cpuTimeSec: p.cpuTime, workingSetBytes: r?.WorkingSet64 ?? null, privateBytes: r?.PrivateMemorySize64 ?? null }; }),
            gpuAdapterCounters: result.video?.length ? result.video : null, gpuCounterNote: result.video?.length ? 'Windows per-PID GPU adapter byte counters' : gpuCounters ? 'Windows exposed no per-PID GPU allocation counters' : 'GPU adapter counters were not sampled at this checkpoint' };
    }
    catch (e) {
        return { processes, gpuAdapterCounters: null, reason: e.message };
    }
}
export async function instrument(browser, size) {
    const context = await browser.newContext({ viewport: { width: size[0], height: size[1] }, deviceScaleFactor: 1, locale: 'zh-CN', acceptDownloads: true, serviceWorkers: 'block' });
    context.setDefaultTimeout(7500);
    context.setDefaultNavigationTimeout(45000);
    const events = [], requests = [];
    let stage = 'start';
    const evt = (kind, details) => events.push({ utc: new Date().toISOString(), stage, kind, ...details });
    await context.route('**/*', async (r) => {
        const url = r.request().url();
        if (allowURL(url, base)) {
            await r.continue();
            return;
        }
        evt('egress-blocked', { origin: new URL(url).origin });
        await r.abort('blockedbyclient');
    });
    if (context.routeWebSocket)
        await context.routeWebSocket('**/*', sock => {
            if (allowURL(sock.url(), base))
                sock.connectToServer();
            else {
                evt('websocket-blocked', { origin: new URL(sock.url()).origin });
                sock.close();
            }
        });
    await context.addInitScript({ path: path.join(qa, 'webgl-observer.js') });
    const reqMap = new WeakMap();
    context.on('request', req => {
        const item = { stage, url: req.url().startsWith('data:') ? 'data:' : req.url(), method: req.method(), type: req.resourceType(), start: Date.now() };
        reqMap.set(req, item);
        requests.push(item);
    });
    context.on('response', res => {
        const item = reqMap.get(res.request());
        if (item)
            item.status = res.status();
        if (res.status() >= 400)
            evt('http-error', { originStage: item?.stage, url: res.url(), status: res.status() });
    });
    context.on('requestfinished', req => { const item = reqMap.get(req); if (item) {
        item.durationMs = Date.now() - item.start;
        item.timing = req.timing();
    } });
    context.on('requestfailed', req => {
        const item = reqMap.get(req);
        if (item) {
            item.durationMs = Date.now() - item.start;
            item.failure = req.failure()?.errorText;
        }
        evt('network-exception', { originStage: item?.stage, url: req.url(), error: req.failure()?.errorText });
    });
    context.on('page', p => {
        p.on('console', m => { if (['warning', 'error', 'assert'].includes(m.type()))
            evt('console-' + m.type(), { text: m.text(), location: m.location() }); });
        p.on('pageerror', err => evt('page-exception', { text: err.stack || err.message }));
        p.on('crash', () => evt('page-crash', {}));
        p.on('download', d => evt('download-start', { url: d.url(), name: d.suggestedFilename() }));
    });
    const page = await context.newPage();
    return { context, page, events, requests, stage: s => { stage = s; } };
}
export async function settle(page) {
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
}
export async function evidencePNG(locator, file) {
    const bytes = await locator.screenshot({ path: file, timeout: 12000 });
    const raster = PNG.sync.read(bytes);
    return { file: path.basename(file), sha256: sha(bytes), raster, shape: shapePixels(raster) };
}
export async function snapshot(page) {
    return page.evaluate(() => {
        const content = document.querySelector('#content') || document.body;
        const rect = el => { const r = el.getBoundingClientRect(); return { x: r.x, y: r.y, width: r.width, height: r.height }; };
        const controls = [...content.querySelectorAll('button,a,select,input,summary')].slice(0, 220).map(e => ({ tag: e.tagName.toLowerCase(), type: e.getAttribute('type'),
            label: e.getAttribute('aria-label') || e.title || e.labels?.[0]?.innerText || e.innerText?.trim(), value: e.value, checked: e.checked, disabled: e.disabled, href: e.getAttribute('href'), options: e.tagName === 'SELECT' ? [...e.options].map(o => [o.value, o.text]) : undefined }));
        return { url: location.href, title: document.title, heading: document.querySelector('h1')?.innerText,
            selectedNav: document.querySelector('#nav [aria-current="page"]')?.getAttribute('href'),
            viewport: [innerWidth, innerHeight], documentWidth: document.documentElement.scrollWidth,
            text: content.innerText.slice(0, 18000), warnings: [...content.querySelectorAll('.warn,.bad,[role="alert"]')].map(e => e.innerText.slice(0, 300)), controls,
            canvases: [...content.querySelectorAll('canvas')].map(c => ({ class: c.className, rect: rect(c), buffer: [c.width, c.height], observation: globalThis.__nodsimBrowserQA?.canvas(c) })),
            images: [...content.querySelectorAll('img')].map(i => ({ src: i.getAttribute('src')?.slice(0, 200), rect: rect(i) })),
            navigation: performance.getEntriesByType('navigation')[0]?.toJSON(), paints: performance.getEntriesByType('paint').map(e => ({ name: e.name, start: e.startTime })) };
    });
}
