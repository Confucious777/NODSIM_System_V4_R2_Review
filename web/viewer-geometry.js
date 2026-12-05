// Coordinate math stays in source-space doubles. Only uploaded offsets are Float32.
export const AXES = ['x', 'y', 'z'];
export const ARITY = Object.freeze({ points: 1, lines: 2, triangles: 3 });
export const PRESETS = {
    oblique: { yaw: -0.65, pitch: 0.53 }, top: { yaw: 0, pitch: Math.PI / 2 },
    front: { yaw: 0, pitch: 0 }, side: { yaw: Math.PI / 2, pitch: 0 }
};
const palette = new Map(Object.entries({
    W: '#3C5488', C: '#00A087', F: '#D9854F', M_v: '#4C9BC4', M_m: '#9D907C',
    well: '#3C5488', cave: '#00A087', flow: '#C18B5B', exchange: '#5C9BB8',
    contact: '#E64B35', shared: '#E64B35', completion: '#3C5488'
}));
export const clamp = (n, lo, hi) => Math.min(hi, Math.max(lo, n));
export const openClip = () => ({ x: [null, null], y: [null, null], z: [null, null] });
export const validHex = value => typeof value === 'string' && /^#(?:[\da-f]{3}|[\da-f]{6})$/i.test(value);
export const numericArray = a => Array.isArray(a) || (ArrayBuffer.isView(a) && !(a instanceof DataView));
export const blankBounds = () => [Infinity, Infinity, Infinity, -Infinity, -Infinity, -Infinity];
export const hasBounds = b => !!b && b[0] <= b[3] && b[1] <= b[4] && b[2] <= b[5];
export const centre = b => [0, 1, 2].map(j => b[j] + (b[j + 3] - b[j]) / 2);
export const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
export function numberText(n) {
    if (!Number.isFinite(n)) return String(n);
    if (n !== 0 && (Math.abs(n) < 0.0001 || Math.abs(n) >= 1e6)) return n.toExponential(3);
    return String(Number(n.toPrecision(6)));
}

export function union(out, bounds) {
    if (hasBounds(bounds)) {
        for (let j = 0; j < 3; j++) {
            out[j] = Math.min(out[j], bounds[j]);
            out[j + 3] = Math.max(out[j + 3], bounds[j + 3]);
        }
    }
    return out;
}

export function clipped(bounds, clip) {
    return [...AXES.map((a, j) => Math.max(bounds[j], clip[a][0] ?? -Infinity)),
        ...AXES.map((a, j) => Math.min(bounds[j + 3], clip[a][1] ?? Infinity))];
}

export function describe(value) {
    if (value == null || value === '') {
        return '';
    }
    if (typeof value !== 'object') {
        return String(value);
    }
    if (Array.isArray(value)) {
        return value.map(describe).join(' / ');
    }
    return Object.entries(value).map(([k, v]) => `${k} ${describe(v)}`).join(' · ');
}

function identity(v) {
    return typeof v === 'string' || typeof v === 'number' ? String(v) : '';
}

function readLayer(layer, names, base, scene) {
    if (!layer || typeof layer.name !== 'string' || !layer.name.trim() || names.has(layer.name)) {
        throw new TypeError('图层名称须非空且唯一');
    }
    names.add(layer.name);
    const { name, primitive, xyz, ids, colors } = layer;
    const arity = Object.hasOwn(ARITY, primitive) ? ARITY[primitive] : 0;
    const fail = why => {
        throw new TypeError(`图层「${name}」${why}`);
    };
    if (!arity) {
        fail('的 primitive 无效');
    }
    if (!numericArray(xyz) || xyz.length % (3 * arity)) {
        fail('的 xyz 与图元不对齐');
    }
    const count = xyz.length / (3 * arity);
    if (base + count > 0x100000000) {
        fail('超出 32 位拾取容量');
    }
    if (ids != null) {
        if (!numericArray(ids) || ids.length !== count) {
            fail('的 ids 数量与图元不符');
        }
        for (let i = 0; i < count; i++) {
            if (typeof ids[i] !== 'string' && !Number.isSafeInteger(ids[i])) {
                fail('含无效原始 ID');
            }
        }
    }
    if (colors != null && (!numericArray(colors) || colors.length !== xyz.length)) {
        fail('的 colors 与顶点不对齐');
    }
    const bounds = blankBounds();
    for (let i = 0; i < xyz.length; i += 3) {
        for (let j = 0; j < 3; j++) {
            const n = xyz[i + j];
            if (!Number.isFinite(n)) {
                fail('含非有限坐标');
            }
            if (n < bounds[j]) {
                bounds[j] = n;
            }
            if (n > bounds[j + 3]) {
                bounds[j + 3] = n;
            }
            if (colors && !(Number.isFinite(colors[i + j]) && colors[i + j] >= 0 && colors[i + j] <= 1)) {
                fail('的 RGB 应为 0…1');
            }
        }
    }
    if (layer.color != null && !validHex(layer.color)) {
        fail('的颜色须为十六进制 RGB');
    }
    const kind = layer.kind ?? primitive;
    const color = layer.color || palette.get(kind) || palette.get(layer.name) || '#A8B5BF';
    return { name, primitive, arity, xyz, ids, colors, color, kind, namespace: layer.namespace ?? scene.namespace ?? null,
        source: layer.source ?? scene.source ?? null, count, base, bounds,
        pointSize: clamp(Number.isFinite(layer.pointSize) ? layer.pointSize : 5, 1, 64),
        initial: { visible: layer.visible !== false, opacity: clamp(Number.isFinite(layer.opacity) ? layer.opacity : 1, 0, 1), stride: 1 } };
}
const SEQUENTIAL = ['#283E65', '#497BA5', '#4EADA7', '#BDD6A0', '#EBCB75'];
const DIVERGING = ['#497BA5', '#E5EBEC', '#D56A4D'];

function readScales(input) {
    let entries = input.legends ?? (input.legend ? [input.legend] : []);
    // The handoff producers define fixed palettes and ranges across their time steps.
    const fromRange = (range, label, unit, stops) => ({ label, unit, min: range?.[0], max: range?.[1], stops });
    if (!entries.length && input.view === 'dynamic' && input.unit === 'dimensionless') {
        entries = [fromRange(input.p_range, 'p*', '无量纲', SEQUENTIAL), fromRange(input.q_range, 'q*', '无量纲', DIVERGING)];
    }
    else if (!entries.length && input.view === 'seismic' && input.display_range) {
        entries = [fromRange(input.display_range, String(input.model ?? '属性'), '原值', SEQUENTIAL)];
    }
    if (!Array.isArray(entries)) {
        throw new TypeError('legends 须为数组');
    }
    return entries.filter(s => s && Number.isFinite(s.min) && Number.isFinite(s.max) && s.min <= s.max &&
        Array.isArray(s.stops) && s.stops.length >= 2 && s.stops.every(validHex)).map(s => ({ label: String(s.label ?? ''), unit: String(s.unit ?? ''), min: s.min, max: s.max, stops: [...s.stops] }));
}

export function readScene(input) {
    if (!input || !Array.isArray(input.layers)) {
        throw new TypeError('场景应提供 layers 数组');
    }
    const names = new Set(), bounds = blankBounds();
    let next = 1;
    const layers = input.layers.map(l => {
        const layer = readLayer(l, names, next, input);
        next += layer.count;
        union(bounds, layer.bounds);
        return layer;
    });
    const domain = input.domain;
    const order = input.xyz_order;
    const zLabel = String(order?.[2] ?? '').trim().toLowerCase().replace('−', '-');
    const declaredZ = ['-k', '-native_k'].includes(zLabel) ? 'negative-k' :
        ['k', 'native_k'].includes(zLabel) || input.k_positive === 'down' ? 'native-k' : zLabel === 'z' ? 'up' : null;
    const zMode = input.zMode ?? domain?.zMode ?? declaredZ ??
        (hasBounds(bounds) && bounds[5] <= 0 && bounds[2] < 0 ? 'negative-k' : 'native-k');
    if (!['native-k', 'negative-k', 'up'].includes(zMode)) {
        throw new TypeError('未知 zMode');
    }
    const axes = input.axes ?? domain?.axes ?? order ?? (zMode === 'up' ? ['X', 'Y', 'Z'] : ['XL', 'IL', zMode === 'negative-k' ? '−k' : 'k']);
    if (!Array.isArray(axes) || axes.length !== 3 || !axes.every(a => typeof a === 'string' && a.length)) {
        throw new TypeError('axes 须为三个坐标标签');
    }
    const domainId = identity(domain?.id ?? domain?.name ?? domain);
    const knownModel = typeof input.model === 'string' && /^(full|central|fault_track|cave_peak)__(baseline|block16)$/.exec(input.model);
    const roi = identity(input.roi ?? domain?.roi ?? (knownModel ? knownModel[1] : ''));
    const origin = hasBounds(bounds) ? centre(bounds) : [0, 0, 0];
    const radius = hasBounds(bounds) ? Math.hypot(...origin.map((v, i) => bounds[i + 3] - v)) : 0;
    return { input, layers, bounds, origin, radius, zMode, zSign: zMode === 'native-k' ? -1 : 1, axes: [...axes], domainId, roi, scales: readScales(input),
        title: String(input.title ?? input.name ?? input.model ?? ''), sourceText: describe(input.source), domainText: describe(domain), countsText: describe(input.counts) };
}

export function compatible(a, b) {
    if (!a || !b) {
        return false;
    }
    return a.input === b.input || !!(a.domainId && a.domainId === b.domainId && a.roi && a.roi === b.roi &&
        a.zMode === b.zMode && a.axes.every((v, i) => v === b.axes[i]));
}

export function layerState(scene, saved) {
    return Object.fromEntries((scene?.layers ?? []).map(l => [l.name, filterPatch(l.initial, saved?.[l.name])]));
}

export function filterPatch(old, patch) {
    return { visible: typeof patch?.visible === 'boolean' ? patch.visible : old.visible,
        opacity: Number.isFinite(patch?.opacity) ? clamp(patch.opacity, 0, 1) : old.opacity,
        stride: Number.isSafeInteger(patch?.stride) ? clamp(patch.stride, 1, 2147483647) : old.stride };
}

export function clipPatch(old, patch) {
    return Object.fromEntries(AXES.map(a => {
        const r = patch?.[a];
        if (r === null) {
            return [a, [null, null]];
        }
        if (!Array.isArray(r) || r.length !== 2 || !r.every(n => n === null || Number.isFinite(n))) {
            return [a, [...old[a]]];
        }
        return [a, r[0] !== null && r[1] !== null && r[0] > r[1] ? [r[1], r[0]] : [...r]];
    }));
}

export function cameraPatch(old, p) {
    return { target: Array.isArray(p?.target) && p.target.length === 3 && p.target.every(Number.isFinite) ? [...p.target] : [...old.target],
        yaw: Number.isFinite(p?.yaw) ? p.yaw % (2 * Math.PI) : old.yaw,
        pitch: Number.isFinite(p?.pitch) ? clamp(p.pitch, -Math.PI / 2, Math.PI / 2) : old.pitch,
        span: Number.isFinite(p?.span) && p.span > 0 ? clamp(p.span, 1e-12, 1e30) : old.span };
}

export function fitCamera(bounds, angles = PRESETS.oblique) {
    if (!hasBounds(bounds)) {
        return { target: [0, 0, 0], ...angles, span: 2 };
    }
    const diagonal = Math.hypot(...[0, 1, 2].map(j => bounds[j + 3] - bounds[j]));
    return { ...angles, target: centre(bounds), span: diagonal > 0 ? Math.max(diagonal * 1.08, 1e-12) : 2 };
}
// All three basis vectors expressed against the raw XYZ axes, including the vertical convention.
export function frameFor(scene, camera, rect) {
    const { yaw, pitch, span } = camera, c = Math.cos(yaw), s = Math.sin(yaw), cp = Math.cos(pitch), sp = Math.sin(pitch), z = scene.zSign;
    const unit = span / Math.max(1, Math.min(rect.w, rect.h));
    return { rect, camera, scene, unit, halfW: Math.max(rect.w, 1) * unit / 2, halfH: Math.max(rect.h, 1) * unit / 2,
        right: [c, s, 0], up: [-s * sp, c * sp, cp * z], eye: [s * cp, -c * cp, sp * z] };
}

export function project(p, frame) {
    const d = p.map((v, j) => v - frame.camera.target[j]), { rect, unit, right, up } = frame;
    return [rect.x + rect.w / 2 + dot(d, right) / unit, rect.y + rect.h / 2 - dot(d, up) / unit];
}

export function panTarget(frame, dx, dy) {
    return frame.camera.target.map((v, j) => v + frame.unit * (-dx * frame.right[j] + dy * frame.up[j]));
}

function closestOnLine(a, b, x, y) {
    const dx = b[0] - a[0], dy = b[1] - a[1], length2 = dx * dx + dy * dy;
    return length2 ? clamp(((x - a[0]) * dx + (y - a[1]) * dy) / length2, 0, 1) : 0;
}

export function findLayer(scene, token) {
    let lo = 0, hi = scene.layers.length;
    while (lo < hi) {
        const mid = (lo + hi) >>> 1;
        if (scene.layers[mid].base <= token) {
            lo = mid + 1;
        }
        else {
            hi = mid;
        }
    }
    const layer = scene.layers[lo - 1];
    return layer && token < layer.base + layer.count ? layer : null;
}

export function hitAt(scene, token, screenX, screenY, frame, view, clip = openClip()) {
    const layer = findLayer(scene, token);
    if (!layer?.ids) {
        return null;
    }
    const index = token - layer.base, a = layer.arity;
    const verts = Array.from({ length: a }, (_, n) => [0, 1, 2].map(j => layer.xyz[3 * (index * a + n) + j]));
    let weights = [1], front = null;
    if (a > 1) {
        const [p, q, r] = verts.map(v => project(v, frame));
        if (a === 2) {
            if (Math.hypot(p[0] - q[0], p[1] - q[1]) < .00005) {
                const kept = clipVertices(verts, 2, clip);
                if (!kept.length) {
                    return null;
                }
                const delta = kept[1].map((v, j) => v - kept[0][j]);
                front = dot(delta, frame.eye) > 0 ? kept[1] : kept[0];
            }
            else {
                const t = closestOnLine(p, q, screenX, screenY);
                weights = [1 - t, t];
            }
        }
        else {
            const ux = q[0] - p[0], uy = q[1] - p[1], vx = r[0] - p[0], vy = r[1] - p[1];
            const det = ux * vy - uy * vx, x = screenX - p[0], y = screenY - p[1];
            const u = det ? clamp((x * vy - y * vx) / det, 0, 1) : 0, v = det ? clamp((ux * y - uy * x) / det, 0, 1 - u) : 0;
            weights = [1 - u - v, u, v];
        }
    }
    // Interpolate offsets, not weighted absolute coordinates, for large survey origins.
    const position = front ?? verts[0].map((v, j) => v + weights.reduce((sum, w, i) => sum + w * (verts[i][j] - v), 0));
    return { id: layer.ids[index], kind: layer.kind, namespace: layer.namespace, layer: layer.name, primitive: layer.primitive,
        primitiveIndex: index, position, nativeK: scene.zMode === 'up' ? null : position[2] * (scene.zMode === 'negative-k' ? -1 : 1), view, source: layer.source };
}

function cutAt(a, b, axis, limit) {
    const t = (limit - a[axis]) / (b[axis] - a[axis]);
    const result = a.map((v, j) => v + t * (b[j] - v));
    result[axis] = limit;
    return result;
}

function clipVertices(vertices, arity, clip) {
    let kept = vertices;
    for (let axis = 0; axis < 3; axis++) {
        const range = clip[AXES[axis]];
        for (let side = 0; side < 2; side++) {
            const limit = range[side];
            if (limit === null) {
                continue;
            }
            const inside = p => side === 0 ? p[axis] >= limit : p[axis] <= limit;
            if (kept.every(inside)) {
                continue;
            }
            if (!kept.some(inside)) {
                return [];
            }
            if (arity === 2) {
                const [a, b] = kept, cross = cutAt(a, b, axis, limit);
                kept = inside(a) ? [a, cross] : [cross, b];
            }
            else {
                const polygon = [];
                let previous = kept.at(-1);
                for (const current of kept) {
                    if (inside(current) !== inside(previous)) {
                        polygon.push(cutAt(previous, current, axis, limit));
                    }
                    if (inside(current)) {
                        polygon.push(current);
                    }
                    previous = current;
                }
                kept = polygon;
            }
        }
    }
    return kept;
}
// Explicit Fit and ID search operate on clipped primitives; their cost is outside the orbit loop.
export function visibleExtent(layer, filter, clip, id) {
    const result = { bounds: blankBounds(), firstIndex: -1, position: null };
    if (!filter.visible || filter.opacity <= 0 || !hasBounds(clipped(layer.bounds, clip))) {
        return result;
    }
    const enclosed = AXES.every((a, j) => (clip[a][0] === null || layer.bounds[j] >= clip[a][0]) &&
        (clip[a][1] === null || layer.bounds[j + 3] <= clip[a][1]));
    if (enclosed && filter.stride === 1 && id === undefined) {
        result.bounds = [...layer.bounds];
        return result;
    }
    for (let i = 0; i < layer.count; i += filter.stride) {
        if (id !== undefined && layer.ids[i] !== id) {
            continue;
        }
        const start = 3 * i * layer.arity;
        let vertices = Array.from({ length: layer.arity }, (_, v) => [0, 1, 2].map(j => layer.xyz[start + 3 * v + j]));
        if (!enclosed) {
            vertices = clipVertices(vertices, layer.arity, clip);
        }
        if (!vertices.length) {
            continue;
        }
        if (id !== undefined && result.firstIndex < 0) {
            result.firstIndex = i;
            result.position = vertices[0].map((n, j) => n + vertices.reduce((sum, p) => sum + (p[j] - n) / vertices.length, 0));
        }
        for (const point of vertices) {
            for (let j = 0; j < 3; j++) {
                result.bounds[j] = Math.min(result.bounds[j], point[j]);
                result.bounds[j + 3] = Math.max(result.bounds[j + 3], point[j]);
            }
        }
    }
    return result;
}

export function frameBounds(bounds, angles, views) {
    const camera = fitCamera(bounds, angles);
    if (!views.length || !hasBounds(bounds)) {
        return camera;
    }
    const extent = [0, 1, 2].map(j => bounds[j + 3] - bounds[j]);
    const projectedLength = basis => basis.reduce((sum, v, j) => sum + Math.abs(v) * extent[j], 0);
    let span = 0;
    for (const { frame: { rect, scene } } of views) {
        const { right, up } = frameFor(scene, camera, rect), short = Math.min(rect.w, rect.h);
        span = Math.max(span, projectedLength(right) * short / rect.w, projectedLength(up) * short / rect.h);
    }
    if (span > 1e-12) {
        camera.span = Math.max(1e-12, 1.15 * span);
    }
    return camera;
}
