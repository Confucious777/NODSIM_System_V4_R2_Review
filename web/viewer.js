import { PRESETS, blankBounds, cameraPatch, centre, clamp, clipPatch, compatible, filterPatch, findLayer, fitCamera, frameBounds, frameFor, hasBounds, hitAt, layerState, numberText, openClip, panTarget, readScene, union, visibleExtent } from './viewer-geometry.js';
import { GpuRenderer } from './viewer-gpu.js';
import { bindInput } from './viewer-input.js';
import { createUI, drawHUD, exportFooter } from './viewer-ui.js';
const clone = value => JSON.parse(JSON.stringify(value));
const equal = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const filterKey = view => view === 'compare' ? 'compareLayers' : 'layers';
const freshMarks = () => ({ primary: new Map(), compare: new Map() });
const MAX_PIXELS = 32 * 1024 * 1024;

function sameValues(before, after) {
    return before === after || (before != null && after != null && before.length === after.length &&
        before.every((value, index) => value === after[index]));
}

function sameGeometry(before, after) {
    if (!before.input.model || before.input.model !== after.input.model || before.input.source !== after.input.source ||
        before.domainId !== after.domainId || before.roi !== after.roi || before.zMode !== after.zMode ||
        !sameValues(before.axes, after.axes) || before.layers.length !== after.layers.length) return false;
    return before.layers.every((layer, i) => {
        const next = after.layers[i];
        return layer.name === next.name && layer.kind === next.kind && layer.namespace === next.namespace &&
            layer.primitive === next.primitive && Boolean(layer.colors) === Boolean(next.colors) &&
            sameValues(layer.ids, next.ids) && sameValues(layer.xyz, next.xyz);
    });
}

function regionWithin(rect, p, q, margin = 0) {
    const x = clamp(Math.floor(Math.min(p.x, q.x) - margin), rect.x, rect.x + rect.w - 1);
    const y = clamp(Math.floor(Math.min(p.y, q.y) - margin), rect.y, rect.y + rect.h - 1);
    const endX = clamp(Math.floor(Math.max(p.x, q.x) + margin) + 1, x + 1, rect.x + rect.w);
    const endY = clamp(Math.floor(Math.max(p.y, q.y) + margin) + 1, y + 1, rect.y + rect.h);
    return { x, y, w: endX - x, h: endY - y };
}
/** Mount a self-contained offline WebGL viewer. See viewer-contract.md for the scene/state ABI. */
export function mountViewer(container, input, options = {}) {
    if (!container?.ownerDocument || typeof container.append !== 'function') {
        throw new TypeError('需要一个视窗容器');
    }
    const doc = container.ownerDocument, win = doc.defaultView, events = new win.AbortController();
    let primary = readScene(input);
    let other = options.compareScene ? (options.compareScene === input ? primary : readScene(options.compareScene)) : null;
    let ready = compatible(primary, other), destroyed = false, boxMode = false, lost = false, failure = '';
    let state = { version: 1, camera: fitCamera(union([...primary.bounds], ready ? other.bounds : null)), clip: openClip(),
        plane: null, layers: layerState(primary), compareLayers: layerState(other), split: ready, axes: true };
    let ui, canvas, gl, gpu, cancelGesture = () => { }, ro = null, dprMedia = null;
    let marks = freshMarks(), raf = 0, notify = false, ratio = 1, width = 0, height = 0;
    let controlsDirty = true, drawDirty = true, initialFit = !options.state?.camera;
    const callbacks = { pick: options.onPick, box: options.onBoxSelect, change: options.onChange,
        inputPreset: options.inputPreset, context: options.onContext, togglePick: options.onTogglePick };
    const background = options.background;
    const reuseGeometry = options.reuseGeometry === true;
    let lastPick;
    const downloads = new Map();

    function alive() {
        if (destroyed) {
            throw Error('视窗已销毁');
        }
    }

    function getState() {
        alive();
        return clone(state);
    }

    function invalidate(changed = false, controls = false) {
        if (destroyed) {
            return;
        }
        notify ||= changed;
        controlsDirty ||= controls;
        drawDirty = true;
        if (!raf) {
            raf = win.requestAnimationFrame(flush);
        }
    }

    function currentPreset() {
        for (const [key, p] of Object.entries(PRESETS)) {
            if (Math.abs(p.yaw - state.camera.yaw) < 1e-8 && Math.abs(p.pitch - state.camera.pitch) < 1e-8) {
                return key;
            }
        }
        return 'free';
    }

    function viewsFor(w, h) {
        if (w < 1 || h < 1) {
            return [];
        }
        const split = state.split && ready && w >= 2, firstWidth = split ? Math.floor(w / 2) : w;
        const views = [{ view: 'primary', scene: primary, rect: { x: 0, y: 0, w: firstWidth, h } }];
        if (split) {
            views.push({ view: 'compare', scene: other, rect: { x: firstWidth, y: 0, w: w - firstWidth, h } });
        }
        return views.map(({ view, scene, rect }) => ({ view, frame: frameFor(scene, state.camera, rect), filters: state[filterKey(view)], marks: marks[view] }));
    }

    function selectedView(view) {
        return viewsFor(width, height).find(v => v.view === view);
    }

    function rasterSize(scale, limit = true) {
        const b = canvas.getBoundingClientRect();
        if (b.width <= 0 || b.height <= 0) {
            return { w: 0, h: 0, ratio: 1 };
        }
        const cap = gpu?.maxSize ?? 8192;
        const factor = Math.min(scale, cap / b.width, cap / b.height, Math.sqrt(MAX_PIXELS / (b.width * b.height)));
        if (!limit && factor < scale * .9999) {
            throw RangeError('导出尺寸超过图形设备限制，请降低倍率');
        }
        return { w: Math.max(1, Math.round(b.width * factor)), h: Math.max(1, Math.round(b.height * factor)), ratio: factor };
    }

    function resize() {
        const size = rasterSize(win.devicePixelRatio || 1);
        width = size.w;
        height = size.h;
        ratio = size.ratio;
        if (gpu?.target && (gpu.target.w !== width || gpu.target.h !== height)) {
            gpu.disposeTarget();
        }
        for (const surface of [canvas, ui.hud]) {
            if (surface.width !== width) {
                surface.width = width;
            }
            if (surface.height !== height) {
                surface.height = height;
            }
        }
    }

    function rendered(views, scale, overlay, white = false) {
        const totals = {};
        for (const data of views) {
            const numbers = gpu.draw(data, state.clip, scale, { white, axes: state.axes, background, plane: state.plane });
            totals[data.view] = numbers;
            const hasData = data.frame.scene.layers.some(l => l.count);
            const msg = !hasData ? '暂无场景图元' : Object.values(numbers).every(n => !n) ? '当前筛选无可绘图元' : '';
            drawHUD(overlay, data.frame, scale, data.view, views.length > 1, state.axes, msg);
        }
        return totals;
    }

    function flush() {
        raf = 0;
        if (destroyed) {
            return;
        }
        if (controlsDirty) {
            controlsDirty = false;
            ui.sync(state, boxMode, currentPreset());
        }
        if (drawDirty) {
            drawDirty = false;
            resize();
            if (initialFit && width && height) {
                state.camera = frameBounds(homeBounds(), PRESETS.oblique, viewsFor(width, height));
                initialFit = false;
            }
            ui.hudCtx?.clearRect(0, 0, width, height);
            if (!lost && gpu && width && height) {
                const views = viewsFor(width, height);
                try {
                    ui.stats(rendered(views, ratio, ui.hudCtx));
                    failure = '';
                }
                catch (e) {
                    failure = '绘制失败 · ' + e.message;
                }
                const empty = views.length === 1 && !primary.layers.some(l => l.count);
                ui.notice(failure || (empty ? '暂无场景图元' : ''));
            }
            else {
                ui.notice(failure);
            }
        }
        if (notify) {
            notify = false;
            callbacks.change?.(getState());
        }
    }

    function clearSelection() {
        marks = freshMarks();
        lastPick = null;
        ui?.message();
    }

    function selectionCount(view) {
        return Array.from(marks[view].values()).reduce((count, ids) => count + ids.size, 0).toLocaleString('zh-CN');
    }

    function selectObject(layerName, id) {
        alive();
        const layer = primary.layers.find(item => item.name === layerName);
        const storedId = layer?.ids?.find(value => String(value) === String(id));
        if (storedId == null) return;
        clearSelection();
        marks.primary.set(layerName, new Set([storedId]));
        invalidate();
    }

    function selectObjects(selection) {
        alive();
        clearSelection();
        let count = 0;
        for (const [layerName, requested] of selection) {
            const layer = primary.layers.find(item => item.name === layerName);
            if (!layer?.ids) continue;
            const ids = new Set(Array.from(requested, String));
            const matching = new Set(layer.ids.filter(value => ids.has(String(value))));
            if (matching.size) marks.primary.set(layerName, matching);
            count += matching.size;
        }
        invalidate();
        return count;
    }

    function setCamera(patch) {
        initialFit = false;
        const next = cameraPatch(state.camera, patch);
        if (equal(state.camera, next)) {
            return;
        }
        state.camera = next;
        invalidate(true, true);
    }

    function mergeFilters(key, patch) {
        if (!patch || typeof patch !== 'object') {
            return false;
        }
        let changed = false;
        for (const [name, value] of Object.entries(patch)) {
            if (!Object.hasOwn(state[key], name)) {
                continue;
            }
            const next = filterPatch(state[key][name], value);
            if (!equal(state[key][name], next)) {
                state[key][name] = next;
                changed = true;
            }
        }
        return changed;
    }

    function setState(patch) {
        alive();
        if (!patch || typeof patch !== 'object') {
            throw new TypeError('视图状态应为对象');
        }
        if (patch.version !== undefined && patch.version !== 1) {
            throw RangeError('不支持的视图配置版本');
        }
        let changed = false, filterChanged = false;
        if (patch.camera) {
            initialFit = false;
            const next = cameraPatch(state.camera, patch.camera);
            if (!equal(next, state.camera)) {
                state.camera = next;
                changed = true;
            }
        }
        if (patch.clip) {
            const next = clipPatch(state.clip, patch.clip);
            if (!equal(next, state.clip)) {
                state.clip = next;
                filterChanged = true;
            }
        }
        if (Object.hasOwn(patch,'plane')) {
            let plane = null;
            if (patch.plane) {
                const {normal,point}=patch.plane;
                if (![normal,point].every(v=>Array.isArray(v)&&v.length===3&&v.every(Number.isFinite))) throw Error('剖切面坐标无效');
                const length=Math.hypot(...normal);
                if(!(length>0)) throw Error('剖切面法向不能为空');
                plane={normal:normal.map(v=>v/length),point:[...point]};
            }
            if(!equal(plane,state.plane)) {
                state.plane=plane;
                filterChanged=true;
            }
        }
        const mainChanged = mergeFilters('layers', patch.layers), compareChanged = mergeFilters('compareLayers', patch.compareLayers);
        filterChanged ||= mainChanged || compareChanged;
        if (typeof patch.axes === 'boolean' && state.axes !== patch.axes) {
            state.axes = patch.axes;
            changed = true;
        }
        const newSplit = typeof patch.split === 'boolean' ? patch.split && ready : state.split;
        if (newSplit !== state.split) {
            state.split = newSplit;
            cancelGesture();
            ui?.rebuild(primary, other, state.split, ready);
            filterChanged = true;
        }
        if (filterChanged) {
            clearSelection();
        }
        if (changed || filterChanged) {
            invalidate(true, true);
        }
    }

    function setScene(nextInput, compareInput) {
        alive();
        // Validate both scenes before replacing any old CPU/GPU state.
        const next = readScene(nextInput);
        if (reuseGeometry && arguments.length < 2 && !other && sameGeometry(primary, next)) {
            gpu?.recolor('primary', primary, next);
            primary = next;
            ui.rebuild(primary, other, state.split, ready);
            invalidate(false, true);
            return;
        }
        const nextOther = arguments.length < 2 ? other : compareInput ? (compareInput === nextInput ? next : readScene(compareInput)) : null;
        const same = compatible(primary, next), sameOther = compatible(other, nextOther), wasReady = ready;
        cancelGesture();
        clearSelection();
        gpu?.forget('primary');
        gpu?.forget('compare');
        primary = next;
        other = nextOther;
        ready = compatible(primary, other);
        state.layers = layerState(primary, same ? state.layers : null);
        state.compareLayers = layerState(other, sameOther ? state.compareLayers : null);
        state.split = ready && (state.split || !wasReady);
        if (!same) {
            state.clip = openClip();
            state.plane = null;
            state.camera = fitCamera(homeBounds());
            initialFit = true;
        }
        ui.rebuild(primary, other, state.split, ready);
        invalidate(true, true);
    }

    function homeBounds() {
        return union([...primary.bounds], state.split ? other.bounds : null);
    }

    function fit() {
        const bounds = blankBounds();
        for (const data of viewsFor(width || 2, height || 1)) {
            for (const layer of data.frame.scene.layers) {
                union(bounds, visibleExtent(layer, data.filters[layer.name], state.clip).bounds);
            }
        }
        if (!hasBounds(bounds)) {
            ui.message('当前可见范围为空');
            return;
        }
        setCamera(frameBounds(bounds, { yaw: state.camera.yaw, pitch: state.camera.pitch }, viewsFor(width, height)));
    }

    function reset() {
        clearSelection();
        setState({ camera: frameBounds(homeBounds(), PRESETS.oblique, viewsFor(width, height)), clip: openClip(), plane:null });
        invalidate();
    }

    function pan(view, dx, dy) {
        const data = selectedView(view);
        if (data) {
            setCamera({ target: panTarget(data.frame, dx, dy) });
        }
    }

    function zoom(view, x, y, factor) {
        const data = selectedView(view);
        if (!data) {
            return;
        }
        const { rect, unit, right, up } = data.frame, old = state.camera;
        const span = cameraPatch(old, { span: old.span * factor }).span;
        const dx = x == null ? 0 : x - rect.x - rect.w / 2, dy = y == null ? 0 : y - rect.y - rect.h / 2;
        setCamera({ span, target: old.target.map((v, j) => v + (1 - span / old.span) * unit * (dx * right[j] - dy * up[j])) });
    }

    function capture(view, p, q, box, keep=false) {
        const data = selectedView(view);
        if (!data || !gpu || lost) {
            return;
        }
        const r = regionWithin(data.frame.rect, p, q, box ? 0 : Math.ceil(3 * ratio));
        let samples;
        try {
            samples = gpu.read(data, state.clip, ratio, r, box ? null : [p.x, p.y],state.plane);
        }
        catch (e) {
            ui.message(e.message);
            return;
        }
        if (keep && !box && callbacks.togglePick && samples.length) {
            const [token, x, y] = samples[0];
            const hit = hitAt(data.frame.scene, token, x, y, data.frame, view, state.clip);
            if (hit && callbacks.togglePick({ ...hit, method: 'pick' })) {
                ui.message(`已选 ${selectionCount(view)} 个图元`);
                return;
            }
        }
        if(!keep) clearSelection();
        const result = [], selected = marks[view];
        for (const [token, x, y] of samples) {
            const layer = findLayer(data.frame.scene, token);
            if (!layer?.ids) {
                continue;
            }
            let ids = selected.get(layer.name);
            if (!ids) {
                ids = new Set();
                selected.set(layer.name, ids);
            }
            const id = layer.ids[token - layer.base];
            if (ids.has(id)) {
                if (keep && !box) {
                    ids.delete(id);
                    if (lastPick?.id === id && lastPick.layer === layer.name && lastPick.view === view) lastPick = null;
                    ui.message(`已选 ${selectionCount(view)} 个对象`);
                    break;
                }
                continue;
            }
            const hit = hitAt(data.frame.scene, token, x, y, data.frame, view, state.clip);
            if (hit) {
                ids.add(id);
                result.push({ ...hit, method: box ? 'box' : 'pick' });
            }
        }
        invalidate();
        if (box) {
            ui.message(`框选 ${result.length.toLocaleString('zh-CN')} 个对象`);
            callbacks.box?.(result);
        }
        else if (result.length) {
            lastPick=result[0];
            showHit(result[0]);
            callbacks.pick?.(result[0]);
        }
    }

    function showHit(hit) {
        const scene = hit.view === 'primary' ? primary : other;
        const coords = hit.position.map((v, j) => `${scene.axes[j]} ${numberText(v)}`).join('　');
        ui.message(`${hit.layer}　·　${hit.kind}　·　ID ${hit.id}　|　${coords}${hit.namespace != null ? '　|　' + hit.namespace : ''}　|　已选 ${selectionCount(hit.view)} 个对象`);
    }

    function search(view, name, query) {
        const data = selectedView(view);
        if (!data) {
            return;
        }
        const scene = data.frame.scene, layer = scene.layers.find(l => l.name === name), f = data.filters[name];
        if (!layer?.ids) {
            return;
        }
        const text = String(query), exact = layer.ids.indexOf(text), numeric = Number(text);
        const idx = exact >= 0 ? exact : (text.trim() !== '' && Number.isSafeInteger(numeric) ? layer.ids.indexOf(numeric) : -1);
        if (idx < 0) {
            ui.message(`当前图层没有 ID ${text}`);
            return;
        }
        const id = layer.ids[idx];
        const { bounds, firstIndex: match, position } = visibleExtent(layer, f, state.clip, id);
        if (match < 0) {
            ui.message(`已载入 ID ${id}，当前图层、步长或剖切将其排除`);
            return;
        }
        clearSelection();
        marks[view].set(name, new Set([id]));
        const hit = { id, kind: layer.kind, namespace: layer.namespace, layer: name, position, primitive: layer.primitive, primitiveIndex: match, view,
            nativeK: scene.zMode === 'up' ? null : position[2] * (scene.zMode === 'negative-k' ? -1 : 1), source: layer.source, method: 'search' };
        setCamera({ target: centre(bounds) });
        ui.closePanel();
        showHit(hit);
        invalidate();
        callbacks.pick?.(hit);
    }

    function exportPNG({ scale = 1, as = 'dataURL' } = {}) {
        alive();
        if (!gpu || lost) {
            throw Error(failure || 'WebGL 不可用');
        }
        if (!['blob', 'dataURL'].includes(as) || !Number.isInteger(scale) || scale < 1 || scale > 4) {
            throw TypeError('导出参数无效');
        }
        const size = rasterSize((win.devicePixelRatio || 1) * scale, false);
        if (!size.w || !size.h) {
            throw Error('容器当前没有可导出的尺寸');
        }
        const views = viewsFor(size.w, size.h);
        let output;
        try {
            canvas.width = size.w;
            canvas.height = size.h;
            const surface = doc.createElement('canvas');
            surface.width = size.w;
            surface.height = size.h;
            const ctx = surface.getContext('2d');
            const stats = rendered(views, size.ratio, null, true);
            ctx.drawImage(canvas, 0, 0);
            for (const d of views) {
                const msg = !d.frame.scene.layers.some(l => l.count) ? '暂无场景图元' : Object.values(stats[d.view]).every(n => !n) ? '当前筛选无可绘图元' : '';
                drawHUD(ctx, d.frame, size.ratio, d.view, views.length > 1, state.axes, msg);
            }
            output = exportFooter(doc, surface, views, stats, size.ratio);
        }
        finally {
            resize();
            if (width && height) {
                rendered(viewsFor(width, height), ratio, null);
            }
            invalidate();
        }
        if (as === 'blob') {
            return new Promise((resolve, reject) => output.toBlob(blob => blob ? resolve(blob) : reject(Error('PNG 编码失败')), 'image/png'));
        }
        return output.toDataURL('image/png');
    }

    function download(blob, name) {
        if (destroyed) {
            return;
        }
        const url = win.URL.createObjectURL(blob), a = doc.createElement('a');
        a.href = url;
        a.download = name;
        a.click();
        const t = win.setTimeout(() => {
            win.URL.revokeObjectURL(url);
            downloads.delete(url);
        }, 1500);
        downloads.set(url, t);
    }

    function button(action) {
        switch (action) {
            case 'fit':
                fit();
                break;
            case 'reset':
                reset();
                break;
            case 'box':
                boxMode = !boxMode;
                invalidate(false, true);
                break;
            case 'compare':
                setState({ split: !state.split });
                break;
            case 'clear-clip':
                setState({ clip: openClip() });
                break;
            case 'save':
                download(new Blob([JSON.stringify(getState(), null, 2)], { type: 'application/json' }), 'NODSIM-view.json');
                break;
            case 'png':
                try {
                    exportPNG({ as: 'blob', scale: 2 }).then(b => download(b, 'NODSIM-view.png')).catch(e => ui?.message(e.message));
                }
                catch (e) {
                    ui.message(e.message);
                }
                break;
        }
    }
    ui = createUI(container, { button, preset: key => {
            if (PRESETS[key]) {
                setCamera(PRESETS[key]);
            }
        },
        clip: (axis, side, v) => {
            const a = [...state.clip[axis]];
            a[side] = v;
            setState({ clip: { [axis]: a } });
        },
        axes: axes => setState({ axes }), layer: (view, name, key, v) => setState({ [filterKey(view)]: { [name]: { [key]: v } } }),
        load: p => setState(p), search, message: text => ui?.message(text), cancel: () => {
            cancelGesture();
            boxMode = false;
            clearSelection();
            invalidate(false, true);
        } }, events.signal);
    canvas = ui.canvas;

    function initGPU() {
        try {
            gl = canvas.getContext('webgl2', { alpha: false, antialias: true, depth: true, stencil: false, preserveDrawingBuffer: false });
            if (!gl) {
                throw Error('需要启用 WebGL 2 或更换支持的浏览器');
            }
            gpu = new GpuRenderer(gl);
            failure = '';
            lost = false;
        }
        catch (e) {
            gpu = null;
            failure = '三维视窗不可用 · ' + e.message;
        }
        invalidate();
    }
    canvas.addEventListener('webglcontextlost', e => {
        e.preventDefault();
        lost = true;
        gpu = null;
        cancelGesture();
        failure = '图形上下文已丢失，等待设备恢复';
        invalidate();
    }, { signal: events.signal });
    canvas.addEventListener('webglcontextrestored', initGPU, { signal: events.signal });
    ui.rebuild(primary, other, state.split, ready);
    initGPU();
    cancelGesture = bindInput(canvas, {
        point: (x, y) => {
            const b = canvas.getBoundingClientRect();
            return { x: (x - b.left) * width / (b.width || 1), y: (y - b.top) * height / (b.height || 1) };
        },
        viewAt: x => viewsFor(width, height).find(({ frame: { rect: r } }) => x >= r.x && x < r.x + r.w)?.view,
        preset: () => callbacks.inputPreset?.(), context: (view,p,event) => callbacks.context?.(event, () => capture(view,p,p,false)),
        ratio: () => ratio, boxMode: () => boxMode, start: () => ui.closePanel(), pan, zoom, fit, reset,
        orbit: (dx, dy) => setCamera({ yaw: state.camera.yaw - dx * .008, pitch: state.camera.pitch + dy * .008 }),
        rubber: (view, p, q) => {
            if (!view) {
                ui.box(null);
                return;
            }
            const data = selectedView(view);
            if (!data) {
                return;
            }
            const r = regionWithin(data.frame.rect, p, q);
            ui.box({ x: r.x / ratio, y: r.y / ratio, w: r.w / ratio, h: r.h / ratio });
        },
        box: (view, p, q) => capture(view, p, q, true), pick: (view, p, keep) => capture(view, p, p, false, keep),
        focus: () => {
            if(!lastPick || !callbacks.inputPreset) return false;
            setCamera({target:lastPick.position,span:state.camera.span*.55});
            return true;
        }
    }, events.signal);
    if (win.ResizeObserver) {
        ro = new win.ResizeObserver(() => invalidate());
        ro.observe(ui.stage);
    }
    win.addEventListener('resize', () => invalidate(), { signal: events.signal });

    function followDPR() {
        dprMedia?.removeEventListener('change', followDPR);
        dprMedia = win.matchMedia(`(resolution: ${win.devicePixelRatio}dppx)`);
        dprMedia.addEventListener('change', followDPR, { once: true });
        invalidate();
    }
    followDPR();

    function destroy() {
        if (destroyed) {
            return;
        }
        destroyed = true;
        events.abort();
        cancelGesture();
        ro?.disconnect();
        dprMedia?.removeEventListener('change', followDPR);
        win.cancelAnimationFrame(raf);
        downloads.forEach((timer, url) => {
            win.clearTimeout(timer);
            win.URL.revokeObjectURL(url);
        });
        downloads.clear();
        gpu?.dispose();
        if (gl && !gl.isContextLost()) {
            gl.getExtension('WEBGL_lose_context')?.loseContext();
        }
        ui.remove();
        canvas.width = 0;
        canvas.height = 0;
        primary = null;
        other = null;
        marks = freshMarks();
        state = null;
        ui = null;
        gl = null;
        gpu = null;
        canvas = null;
        container = null;
        callbacks.pick = null;
        callbacks.box = null;
        callbacks.change = null;
        callbacks.inputPreset = null;
        callbacks.context = null;
        callbacks.togglePick = null;
        cancelGesture = () => { };
        ro = null;
        dprMedia = null;
    }
    try {
        if (options.state) {
            setState(options.state);
        }
    }
    catch (e) {
        destroy();
        throw e;
    }
    input = null;
    options = null;
    invalidate(false, true);
    return { destroy, getState, setState, setScene, exportPNG, selectObject, selectObjects };
}
