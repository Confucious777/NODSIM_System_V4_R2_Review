export function localBase(raw = process.env.NODSIM_QA_BASE || 'http://127.0.0.1:8740') {
    const url = new URL(raw);
    if (url.protocol !== 'http:' || url.hostname !== '127.0.0.1' || url.username || url.password || url.search || url.hash || url.pathname !== '/') {
        throw new Error('NODSIM_QA_BASE must be a loopback HTTP origin, for example http://127.0.0.1:8740');
    }
    return url.origin;
}
// Evidence metrics operate on the browser's screenshots, in CSS pixels at DPR 1.
export function allowURL(raw, base) {
    try {
        const u = new URL(raw);
        if (u.protocol === 'data:' || raw === 'about:blank')
            return true;
        if (u.protocol === 'blob:')
            return u.origin === base;
        if (u.protocol === 'ws:')
            u.protocol = 'http:';
        return u.origin === base && !u.username && !u.password;
    }
    catch {
        return false;
    }
}
// Only the interior is sampled. This excludes the canvas frame and most legends.
// A positive result alone is insufficient. Pair it with a default framebuffer draw
// and the before/after of a real control acting on the same canvas.
export function shapePixels({ width, height, data }) {
    let count = 0;
    const cells = new Set(), candidates = [];
    const step = Math.max(2, Math.round(Math.min(width, height) / 180));
    for (let y = Math.floor(height * .12); y < height * .88; y++) {
        for (let x = Math.floor(width * .09); x < width * .91; x++) {
            const p = 4 * (y * width + x);
            const r = data[p], g = data[p + 1], b = data[p + 2];
            if (data[p + 3] < 128 || Math.max(r, g, b) - Math.min(r, g, b) < 27 || Math.min(r, g, b) >= 205)
                continue;
            count++;
            cells.add(Math.floor(x / width * 12) + 12 * Math.floor(y / height * 8));
            if (y % step === 0 && x % step === 0)
                candidates.push([x, y]);
        }
    }
    candidates.sort((a, b) => Math.hypot(a[0] / width - .5, a[1] / height - .5) - Math.hypot(b[0] / width - .5, b[1] / height - .5));
    const picks = [];
    for (const xy of candidates) {
        if (picks.every(p => Math.hypot(p[0] - xy[0], p[1] - xy[1]) > Math.min(width, height) * .04))
            picks.push(xy);
        if (picks.length >= 24)
            break;
    }
    return { count, occupiedCells: cells.size, candidates: picks };
}
export function compareRasters(a, b) {
    if (a.width !== b.width || a.height !== b.height)
        throw new Error('Compared viewports differ in size');
    let changed = 0, sampled = 0;
    const bins = new Set();
    for (let y = Math.floor(a.height * .12); y < a.height * .88; y++) {
        for (let x = Math.floor(a.width * .09); x < a.width * .91; x++) {
            sampled++;
            const i = 4 * (y * a.width + x);
            if (Math.max(...[0, 1, 2].map(j => Math.abs(a.data[i + j] - b.data[i + j]))) < 16)
                continue;
            changed++;
            bins.add(Math.floor(x / a.width * 12) + 12 * Math.floor(y / a.height * 8));
        }
    }
    return { changed, sampled, fraction: changed / sampled, occupiedCells: bins.size };
}
export function verdict(checks) {
    if (checks.some(c => c.status === 'FAIL'))
        return 'FAIL';
    if (!checks.length || checks.some(c => c.status === 'BLOCKED'))
        return 'BLOCKED';
    return 'PASS';
}
