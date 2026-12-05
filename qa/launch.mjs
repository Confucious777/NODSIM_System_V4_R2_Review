import { createHash } from 'node:crypto';
import fsp from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { localBase } from './measures.mjs';
// Contract discovery uses only the deployed shell and its same-origin dependencies.
export async function inspectLaunch(base = localBase()) {
    const at = new URL(localBase(base));
    const queue = ['/', '/api/v1/health', '/result.html'], seen = new Set(), files = [], issues = [];
    for (let i = 0; i < queue.length; i++) {
        const p = queue[i];
        if (seen.has(p))
            continue;
        seen.add(p);
        try {
            const res = await fetch(at.origin + p, { redirect: 'error', signal: AbortSignal.timeout(8000) });
            const body = await res.text(), mime = res.headers.get('content-type') || '';
            const ok = res.ok && (p === '/' ? body.includes('NODSIM') && body.includes('id="content"') : p.includes('/api/') ? JSON.parse(body).system === 'NODSIM' : p === '/result.html' ? mime.includes('html') && body.includes('resHead') : p.endsWith('.js') ? /javascript|ecmascript/.test(mime) : p.endsWith('.css') ? /css/.test(mime) : true);
            files.push({ path: p, status: res.status, mime, bytes: Buffer.byteLength(body), sha256: createHash('sha256').update(body).digest('hex'), ok });
            if (!ok) {
                issues.push(`${p} (${res.status}, ${mime})`);
                continue;
            }
            if (p === '/' || p.endsWith('.html') || p.endsWith('.js'))
                for (const match of body.matchAll(/['"]((?:\.\/|\/)[\w./-]+\.(?:js|css))['"]/g)) {
                    const child = new URL(match[1], at.origin + p);
                    if (child.origin === at.origin && !seen.has(child.pathname))
                        queue.push(child.pathname);
                }
        }
        catch (e) {
            issues.push(`${p} (${e.cause?.code || e.message})`);
        }
    }
    return { utc: new Date().toISOString(), base: at.origin, ready: issues.length === 0, issues, files };
}
if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
    const result = await inspectLaunch();
    const dir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../evidence/browser/launch');
    await fsp.mkdir(dir, { recursive: true });
    await fsp.writeFile(path.join(dir, result.utc.replace(/[:.]/g, '-') + '.json'), JSON.stringify(result, null, 2) + '\n');
    console.log(result.ready ? `Shell and ${result.files.length - 1} dependencies/health responses ready` : result.issues);
    process.exitCode = result.ready ? 0 : 2;
}
