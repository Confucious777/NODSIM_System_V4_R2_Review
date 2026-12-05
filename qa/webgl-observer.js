// Injected only into the independent QA browser before navigation. Observe the
// application's existing contexts. Never create a WebGL context to certify a page.
(() => {
    if (Object.hasOwn(globalThis, '__nodsimBrowserQA'))
        return;
    const contexts = new WeakMap(), handles = new WeakMap(), bound = new WeakMap();
    const proto = HTMLCanvasElement.prototype;
    const original = proto.getContext;
    const frameTime = () => document.timeline.currentTime ?? performance.now();
    let sampled = null;
    Object.defineProperty(globalThis, '__nodsimBrowserQA', { value: {
            canvas(canvas) {
                const r = contexts.get(canvas);
                if (!r)
                    return null;
                return { ...r, lost: handles.get(canvas)?.isContextLost() ?? false };
            },
            start(canvas) { sampled = { canvas, start: performance.now(), frames: [], calls: 0 }; },
            stop() {
                const s = sampled;
                sampled = null;
                if (!s)
                    return null;
                const duration = performance.now() - s.start;
                const intervals = s.frames.slice(1).map((t, i) => t - s.frames[i]).sort((a, b) => a - b);
                const span = s.frames.at(-1) - s.frames[0];
                return { durationMs: duration, defaultBufferDrawCalls: s.calls, framesWithDraw: s.frames.length,
                    fpsOverInputWindow: s.frames.length / (duration / 1000), firstToLastFrameMs: Number.isFinite(span) ? span : null,
                    medianIntervalMs: intervals.length ? intervals[Math.floor(intervals.length * .5)] : null,
                    p95IntervalMs: intervals.length ? intervals[Math.min(intervals.length - 1, Math.floor(intervals.length * .95))] : null };
            }
        } });
    proto.getContext = function (type, ...args) {
        const gl = original.call(this, type, ...args);
        if (!gl || contexts.has(this))
            return gl;
        const info = { glType: type, createdAt: performance.now(), firstDrawAt: null, lastDrawAt: null,
            drawCalls: 0, verticesSubmitted: 0, modes: {}, firstGeometryAt: null, maxBatch: 0, contextLostEvents: 0 };
        contexts.set(this, info);
        if (!/webgl/.test(type))
            return gl;
        handles.set(this, gl);
        const ext = gl.getExtension('WEBGL_debug_renderer_info');
        info.vendor = gl.getParameter(ext?.UNMASKED_VENDOR_WEBGL ?? gl.VENDOR);
        info.renderer = gl.getParameter(ext?.UNMASKED_RENDERER_WEBGL ?? gl.RENDERER);
        info.version = gl.getParameter(gl.VERSION);
        this.addEventListener('webglcontextlost', () => info.contextLostEvents++);
        return gl;
    };
    const seen = new WeakSet();
    for (const p of [globalThis.WebGLRenderingContext?.prototype, globalThis.WebGL2RenderingContext?.prototype]) {
        if (!p)
            continue;
        for (const name of ['bindFramebuffer', 'drawArrays', 'drawElements', 'drawArraysInstanced', 'drawElementsInstanced', 'drawRangeElements']) {
            const fn = p[name];
            if (!fn || seen.has(fn))
                continue;
            const wrap = function (...args) {
                const result = Reflect.apply(fn, this, args);
                if (name === 'bindFramebuffer') {
                    if (args[0] === this.FRAMEBUFFER || args[0] === this.DRAW_FRAMEBUFFER)
                        bound.set(this, args[1]);
                    return result;
                }
                if (bound.get(this))
                    return result; // exclude off-screen ID picking buffers
                const r = contexts.get(this.canvas);
                if (!r)
                    return result;
                const count = name === 'drawRangeElements' ? args[3] : name.includes('Elements') ? args[1] : args[2];
                const n = count * (name.includes('Instanced') ? args.at(-1) : 1);
                if (!n)
                    return result;
                const t = performance.now();
                r.firstDrawAt ??= t;
                r.lastDrawAt = t;
                r.drawCalls++;
                r.modes[args[0]] = (r.modes[args[0]] ?? 0) + 1;
                r.verticesSubmitted += n;
                r.maxBatch = Math.max(r.maxBatch, n);
                if (n >= 3)
                    r.firstGeometryAt ??= t;
                if (sampled?.canvas === this.canvas) {
                    sampled.calls++;
                    const frame = frameTime();
                    if (sampled.frames.at(-1) !== frame)
                        sampled.frames.push(frame);
                }
                return result;
            };
            seen.add(wrap);
            p[name] = wrap;
        }
    }
})();
