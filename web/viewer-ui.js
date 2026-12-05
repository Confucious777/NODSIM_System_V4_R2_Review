import { AXES, hasBounds, numberText } from './viewer-geometry.js';
const primitiveNames = { points: '点', lines: '线', triangles: '三角面' };
const nfmt = new Intl.NumberFormat('zh-CN');
export const quantities = q => Object.entries(q).filter(([, n]) => n > 0).map(([k, n]) => `${primitiveNames[k]} ${nfmt.format(n)}`).join(' / ') || '0';
const setText = (el, str) => {
    if (el.textContent !== str) {
        el.textContent = str;
    }
};
const stylesheet = new URL('./viewer.css', import.meta.url).href;
const styleOwners = new WeakMap();

function installStyle(container) {
    const root = container.getRootNode(), doc = container.ownerDocument;
    const owner = root.host ? root : doc;
    let entry = styleOwners.get(owner);
    if (!entry) {
        const link = doc.createElement('link');
        link.rel = 'stylesheet';
        link.href = stylesheet;
        (owner.head ?? owner).append(link);
        entry = { link, users: 0 };
        styleOwners.set(owner, entry);
    }
    entry.users++;
    return () => {
        if (--entry.users === 0) {
            entry.link.remove();
            styleOwners.delete(owner);
        }
    };
}

export function createUI(container, actions, signal) {
    const doc = container.ownerDocument, removeStyle = installStyle(container);
    const make = (tag, cls = '', text = '') => {
        const el = doc.createElement(tag);
        if (cls) {
            el.className = 'nsv-' + cls;
        }
        if (text) {
            el.textContent = text;
        }
        return el;
    };
    const button = (action, label, title) => {
        const b = make('button', 'button', label);
        b.type = 'button';
        b.dataset.action = action;
        b.title = title ?? label;
        return b;
    };
    const option = (value, text) => {
        const el = make('option', '', text);
        el.value = value;
        return el;
    };
    const input = (type, label) => {
        const i = make('input');
        i.type = type;
        i.setAttribute('aria-label', label);
        return i;
    };
    const root = make('section', 'viewer');
    root.setAttribute('aria-label', '交互三维视窗');
    const toolbar = make('div', 'toolbar');
    toolbar.setAttribute('role', 'toolbar');
    toolbar.setAttribute('aria-label', '视图工具');
    const views = make('select', 'views');
    views.setAttribute('aria-label', '视角');
    for (const [key, text] of [['free', '自由视角'], ['oblique', '斜视'], ['top', '顶视'], ['front', '正视'], ['side', '侧视']]) {
        views.append(option(key, text));
    }
    views.options[0].disabled = true;
    const box = button('box', '框选', '拖框选择可见对象，也可按住 Alt 拖动');
    const filters = button('filters', '图层 / 剖切', '调整图层、不透明度、显示步长和三轴剖切');
    const compare = button('compare', '双视图', '切换同步对照');
    const exp = button('export', '导出 ▾', '导出图片或保存、打开视图配置');
    toolbar.append(button('reset', '复位', '复位相机与剖切'), button('fit', '适配', '适配当前可见范围'), views, make('i', 'sep'), box, filters, compare, make('span', 'spacer'), exp);
    const stage = make('div', 'stage'), canvas = make('canvas', 'canvas'), hud = make('canvas', 'hud');
    canvas.dataset.role = 'webgl';
    canvas.tabIndex = 0;
    canvas.setAttribute('aria-label', '三维场景。点击后可滚轮缩放。方向键旋转，Shift 加方向键平移，加减缩放，Home 复位。');
    hud.setAttribute('aria-hidden', 'true');
    const hudCtx = hud.getContext('2d');
    const notice = make('div', 'notice');
    notice.setAttribute('role', 'status');
    notice.hidden = true;
    const hint = make('span', 'hint', '点击视窗后滚轮缩放');
    hint.setAttribute('aria-hidden', 'true');
    const rubber = make('div', 'rubber');
    rubber.hidden = true;
    const drawer = make('div', 'drawer'), menu = make('div', 'menu');
    drawer.hidden = true;
    menu.hidden = true;
    const drawerHead = make('div', 'drawer-head');
    drawerHead.append(make('strong', '', '显示设置'), button('close', '关闭'));
    const drawerBody = make('div', 'drawer-body');
    drawer.append(drawerHead, drawerBody);
    const file = input('file', '导入视图配置');
    file.accept = '.json,application/json';
    file.hidden = true;
    menu.append(button('png', '导出 PNG'), button('save', '保存视图 JSON'), button('load', '打开视图 JSON'));
    stage.append(canvas, hud, hint, notice, rubber, drawer, menu, file);
    const legend = make('div', 'legend'), meta = make('div', 'meta'), readout = make('div', 'readout');
    readout.setAttribute('role', 'status');
    readout.hidden = true;
    root.append(toolbar, stage, legend, meta, readout);
    container.append(root);
    let controls = [], clips = [], axisCheck, infos = [], chips = [], comparisonReady = false;
    let panel = '';

    function showPanel(name = '') {
        panel = name;
        drawer.hidden = panel !== 'filters';
        menu.hidden = panel !== 'export';
        filters.setAttribute('aria-expanded', String(!drawer.hidden));
        exp.setAttribute('aria-expanded', String(!menu.hidden));
    }

    function sceneControls(scene, view) {
        const group = make('fieldset', 'group');
        group.dataset.view = view;
        group.append(make('legend', '', view === 'primary' ? '主视图图层' : '对照图层'));
        const choices = make('select', 'search-layer');
        choices.setAttribute('aria-label', '查找图层');
        for (const l of scene.layers) {
            const row = make('div', 'layer-row');
            row.dataset.layer = l.name;
            const label = make('label', 'check-label'), visible = input('checkbox', `${l.name} 可见`);
            visible.dataset.field = 'visible';
            const name = make('span', 'layer-name', l.name);
            name.title = `${l.kind} · ${l.namespace ?? ''}`;
            label.append(visible, swatch(l), name);
            const alpha = input('range', `${l.name} 不透明度`);
            alpha.min = '0';
            alpha.max = '1';
            alpha.step = '.01';
            alpha.dataset.field = 'opacity';
            const value = make('output', 'percent');
            const stride = input('number', `${l.name} 显示步长`);
            stride.title = '显示步长 · 1 表示全量';
            stride.min = '1';
            stride.step = '1';
            stride.dataset.field = 'stride';
            row.append(label, alpha, value, stride);
            group.append(row);
            controls.push({ view, name: l.name, visible, alpha, value, stride });
            if (l.ids?.length) {
                choices.append(option(l.name, l.name));
            }
        }
        if (scene.layers.length) {
            group.prepend(make('div', 'column-head', '图层　 /　不透明度　 /　步长'));
        }
        if (choices.length) {
            const form = make('form', 'search');
            const query = input('search', '原始 ID');
            query.placeholder = '原始 ID';
            query.required = true;
            const go = make('button', 'button', '查找 ID');
            go.type = 'submit';
            form.append(choices, query, go);
            group.append(form);
        }
        return group;
    }

    function swatch(layer) {
        const mark = make('i', 'swatch');
        mark.dataset.shape = layer.primitive;
        if (layer.colors) {
            mark.dataset.variable = 'true';
        }
        else {
            mark.style.setProperty('--swatch', layer.color);
        }
        return mark;
    }

    function sceneLegend(scene, view, split) {
        const row = make('div', 'legend-row');
        row.dataset.view = view;
        if (split) {
            row.append(make('b', 'view-key', view === 'primary' ? 'A' : 'B'));
        }
        for (const l of scene.layers) {
            const chip = make('span', 'chip');
            chip.append(swatch(l), doc.createTextNode(l.name));
            chip.title = `${primitiveNames[l.primitive]} · ${l.colors ? '逐顶点 RGB' : l.color} · ${nfmt.format(l.count)}`;
            chips.push({ view, name: l.name, chip });
            row.append(chip);
        }
        for (const s of scene.scales) {
            const wrap = make('span', 'scale'), bar = make('i', 'ramp');
            bar.style.backgroundImage = `linear-gradient(to right,${s.stops.join(',')})`;
            wrap.title = `${s.min} – ${s.max}`;
            wrap.append(doc.createTextNode(`${s.label}${s.unit ? ' / ' + s.unit : ''}　${numberText(s.min)}`), bar, doc.createTextNode(numberText(s.max)));
            row.append(wrap);
        }
        return row;
    }

    function rebuild(primary, other, split, ready) {
        controls = [];
        clips = [];
        chips = [];
        infos = [];
        comparisonReady = !!ready;
        drawerBody.replaceChildren();
        legend.replaceChildren();
        meta.replaceChildren();
        const sources = split ? [[primary, 'primary'], [other, 'compare']] : [[primary, 'primary']];
        for (const [s, v] of sources) {
            drawerBody.append(sceneControls(s, v));
            legend.append(sceneLegend(s, v, split));
            const line = make('div', 'meta-row'), origin = make('span', 'source'), count = make('span', 'count');
            const loaded = { points: 0, lines: 0, triangles: 0 };
            s.layers.forEach(l => loaded[l.primitive] += l.count);
            const prefix = split ? (v === 'primary' ? 'A · ' : 'B · ') : '';
            origin.textContent = `${prefix}${s.domainId || s.domainText || '坐标域未提供'}${s.roi ? ' / ' + s.roi : ''}　·　来源 ${s.sourceText || '未提供'}`;
            origin.title = origin.textContent;
            count.title = s.countsText;
            line.append(origin, count);
            meta.append(line);
            infos.push({ count, view: v, loaded: quantities(loaded), full: s.countsText });
        }
        const slicing = make('fieldset', 'group');
        slicing.append(make('legend', '', '三轴剖切 · 原坐标（含端点）'));
        AXES.forEach((axis, j) => {
            const row = make('div', 'clip-row'), label = make('b', '', primary.axes[j]);
            const inputs = ['下限', '上限'].map((side, i) => {
                const field = input('number', `${primary.axes[j]} ${side}`);
                field.step = 'any';
                field.dataset.axis = axis;
                field.dataset.side = String(i);
                field.placeholder = hasBounds(primary.bounds) ? numberText(primary.bounds[j + 3 * i]) : side;
                return field;
            });
            row.append(label, inputs[0], make('span', '', '至'), inputs[1]);
            slicing.append(row);
            clips.push({ axis, inputs });
        });
        const extras = make('div', 'extras'), axisLabel = make('label', 'check-label');
        axisCheck = input('checkbox', '显示方向轴');
        axisCheck.dataset.field = 'axes';
        axisLabel.append(axisCheck, doc.createTextNode('方向轴'));
        extras.append(axisLabel, button('clear-clip', '清除剖切'));
        slicing.append(extras);
        drawerBody.append(slicing);
        compare.disabled = !ready;
        compare.title = !other ? '提供同域、同 ROI 的第二份场景后可对照' : !ready ? '坐标域、ROI 或坐标约定不一致，无法同步' : '共享相机和剖切，分别调整图层';
        legend.hidden = !sources.some(([s]) => s.layers.length || s.scales.length);
        showPanel(panel);
    }

    function sync(state, boxMode, preset) {
        views.value = preset || 'free';
        box.setAttribute('aria-pressed', String(boxMode));
        compare.setAttribute('aria-pressed', String(state.split && comparisonReady));
        canvas.dataset.tool = boxMode ? 'box' : 'orbit';
        if (axisCheck) {
            axisCheck.checked = state.axes;
        }
        for (const c of controls) {
            const f = (c.view === 'primary' ? state.layers : state.compareLayers)[c.name];
            if (!f) {
                continue;
            }
            c.visible.checked = f.visible;
            c.alpha.value = String(f.opacity);
            setText(c.value, Math.round(f.opacity * 100) + '%');
            if (c.stride.value !== String(f.stride)) {
                c.stride.value = String(f.stride);
            }
        }
        for (const { axis, inputs } of clips) {
            inputs.forEach((field, i) => {
                const value = state.clip[axis][i] === null ? '' : String(state.clip[axis][i]);
                if (field.value !== value) {
                    field.value = value;
                }
            });
        }
        for (const c of chips) {
            const f = (c.view === 'primary' ? state.layers : state.compareLayers)[c.name];
            c.chip.dataset.muted = String(!f?.visible || f.opacity === 0);
        }
    }

    function stats(list) {
        for (const i of infos) {
            if (list[i.view]) {
                const text = `显示 ${quantities(list[i.view])}　·　载入 ${i.loaded}`;
                setText(i.count, text);
                i.count.title = text;
            }
        }
    }
    root.addEventListener('click', e => {
        const action = e.target.closest('button[data-action]')?.dataset.action;
        if (!action) {
            return;
        }
        if (action === 'filters' || action === 'export') {
            showPanel(panel === action ? '' : action);
            return;
        }
        if (action === 'close') {
            showPanel();
            return;
        }
        if (action === 'load') {
            showPanel();
            file.click();
            return;
        }
        if (action === 'png' || action === 'save' || action === 'box') {
            showPanel();
        }
        actions.button(action);
    }, { signal });
    root.addEventListener('change', async (e) => {
        const field = e.target;
        if (field === views) {
            actions.preset(views.value);
            return;
        }
        if (field === file) {
            const item = file.files?.[0];
            file.value = '';
            if (item) {
                try {
                    actions.load(JSON.parse(await item.text()));
                }
                catch {
                    actions.message('无法读取视图 JSON');
                }
            }
            return;
        }
        if (field.dataset.axis) {
            actions.clip(field.dataset.axis, Number(field.dataset.side), field.value === '' ? null : field.valueAsNumber);
            return;
        }
        if (field === axisCheck) {
            actions.axes(field.checked);
            return;
        }
        const key = field.dataset.field;
        if (key === 'visible' || key === 'stride' || key === 'opacity') {
            const value = key === 'visible' ? field.checked : field.valueAsNumber;
            actions.layer(field.closest('[data-view]').dataset.view, field.closest('[data-layer]').dataset.layer, key, value);
        }
    }, { signal });
    root.addEventListener('input', e => {
        const f = e.target;
        if (f.dataset.field === 'opacity') {
            actions.layer(f.closest('[data-view]').dataset.view, f.closest('[data-layer]').dataset.layer, 'opacity', f.valueAsNumber);
        }
    }, { signal });
    root.addEventListener('submit', e => {
        if (!e.target.matches('.nsv-search')) {
            return;
        }
        e.preventDefault();
        const [layer, q] = e.target.elements;
        actions.search(e.target.closest('[data-view]').dataset.view, layer.value, q.value);
    }, { signal });
    root.addEventListener('keydown', e => {
        if (e.key === 'Escape') {
            showPanel();
            actions.cancel();
        }
    }, { signal });
    return { root, stage, canvas, hud, hudCtx, rebuild, sync, stats, closePanel: () => showPanel(),
        message(text = '') {
            setText(readout, text);
            readout.hidden = !text;
        },
        notice(text = '') {
            setText(notice, text);
            notice.hidden = !text;
        },
        box(rect) {
            rubber.hidden = !rect;
            if (rect) {
                Object.assign(rubber.style, { left: rect.x + 'px', top: rect.y + 'px', width: rect.w + 'px', height: rect.h + 'px' });
            }
        },
        remove() {
            root.remove();
            removeStyle();
        } };
}
// Overlay contains orientation and annotations only. All scene geometry is drawn by WebGL.
export function drawHUD(ctx, frame, ratio, view, split, axes, emptyMessage = '') {
    if (!ctx) {
        return;
    }
    const { rect, scene, right, up } = frame, w = rect.w / ratio, h = rect.h / ratio;
    ctx.save();
    ctx.translate(rect.x, rect.y);
    ctx.scale(ratio, ratio);
    ctx.beginPath();
    ctx.rect(0, 0, w, h);
    ctx.clip();
    ctx.font = '12px "Microsoft YaHei", system-ui, sans-serif';
    ctx.fillStyle = '#466379';
    if (split || scene.title) {
        ctx.fillText(`${split ? (view === 'primary' ? 'A · ' : 'B · ') : ''}${scene.title || (view === 'primary' ? '主视图' : '对照视图')}`, 10, 20, w - 18);
    }
    if (emptyMessage) {
        ctx.textAlign = 'center';
        ctx.fillText(emptyMessage, w / 2, h / 2, w - 18);
        ctx.textAlign = 'left';
    }
    if (axes && w > 125 && h > 95) {
        const x = 44, y = h - 41, length = 24, inks = ['#AD5A47', '#27816D', '#326F9F'];
        ctx.lineWidth = 1.6;
        ctx.lineCap = 'round';
        for (let i = 0; i < 3; i++) {
            const dx = right[i] * length, dy = -up[i] * length, len = Math.hypot(dx, dy), endX = x + dx, endY = y + dy;
            ctx.fillStyle = ctx.strokeStyle = inks[i];
            ctx.beginPath();
            if (len < 2) {
                ctx.arc(x, y, 3, 0, Math.PI * 2);
                ctx.stroke();
                ctx.fillText(scene.axes[i], x - 16, y + 11);
                continue;
            }
            ctx.moveTo(x, y);
            ctx.lineTo(endX, endY);
            ctx.stroke();
            const u = dx / len, v = dy / len;
            ctx.beginPath();
            ctx.moveTo(endX, endY);
            ctx.lineTo(endX - 5 * u + 2.3 * v, endY - 5 * v - 2.3 * u);
            ctx.lineTo(endX - 5 * u - 2.3 * v, endY - 5 * v + 2.3 * u);
            ctx.fill();
            ctx.textAlign = dx < -4 ? 'right' : 'left';
            ctx.fillText(scene.axes[i], endX + (dx < -4 ? -3 : 3), endY + (dy > 6 ? 11 : -2));
            ctx.textAlign = 'left';
        }
        if (scene.zMode !== 'up' && w > 170) {
            ctx.fillStyle = '#617689';
            ctx.fillText(scene.domainId === 'nominal_m' ? '工程 Z 向下' : '原生 k 向下', 88, h - 15);
        }
    }
    if (split && view === 'compare') {
        ctx.fillStyle = '#BACCD9';
        ctx.fillRect(0, 0, 1, h);
    }
    ctx.restore();
}

export function exportFooter(doc, canvas, views, stats, ratio) {
    const surface = doc.createElement('canvas'), ctx = surface.getContext('2d');
    const width = canvas.width / ratio, font = '12px "Microsoft YaHei", system-ui, sans-serif';
    ctx.font = font;
    const lines = [];

    function wrap(text) {
        let line = '';
        for (const word of String(text).match(/[\u2e80-\uffff]|[^\s\u2e80-\uffff]+|\s+/gu) ?? []) {
            if (line && ctx.measureText(line + word).width > width - 26) {
                lines.push({ text: line });
                line = '';
            }
            line += word;
        }
        if (line) {
            lines.push({ text: line });
        }
    }
    for (const { view, frame, filters } of views) {
        const s = frame.scene;
        wrap(`${views.length > 1 ? (view === 'primary' ? 'A · ' : 'B · ') : ''}${s.domainId || s.domainText || '坐标域未提供'}${s.roi ? ' / ' + s.roi : ''}　·　来源 ${s.sourceText || '未提供'}`);
        const loaded = { points: 0, lines: 0, triangles: 0 };
        s.layers.forEach(l => loaded[l.primitive] += l.count);
        wrap(`提交 ${quantities(stats[view])}　·　载入 ${quantities(loaded)}${s.countsText ? '　·　来源统计 ' + s.countsText : ''}`);
        let row = [], x = 12;
        for (const l of s.layers.filter(l => filters[l.name].visible && filters[l.name].opacity > 0)) {
            const item = { x, label: l.name, color: l.colors ? null : l.color };
            const size = ctx.measureText(l.name).width + 29;
            if (row.length && x + size > width - 8) {
                lines.push({ row });
                row = [];
                x = 12;
                item.x = x;
            }
            row.push(item);
            x += size;
        }
        if (row.length) {
            lines.push({ row });
        }
        for (const scale of s.scales) {
            lines.push({ scale });
        }
    }
    surface.width = canvas.width;
    surface.height = canvas.height + Math.ceil((lines.length * 19 + 15) * ratio);
    ctx.fillStyle = '#fff';
    ctx.fillRect(0, 0, surface.width, surface.height);
    ctx.drawImage(canvas, 0, 0);
    ctx.translate(0, canvas.height);
    ctx.scale(ratio, ratio);
    ctx.font = font;
    ctx.fillStyle = '#D7E2EB';
    ctx.fillRect(0, 0, width, 1);
    let y = 18;
    for (const line of lines) {
        ctx.fillStyle = '#36556C';
        if (line.text) {
            ctx.fillText(line.text, 12, y, width - 24);
        }
        if (line.row) {
            for (const { x, label, color } of line.row) {
                ctx.fillStyle = color ?? '#fff';
                ctx.strokeStyle = '#617689';
                ctx.fillRect(x, y - 8, 9, 9);
                ctx.strokeRect(x, y - 8, 9, 9);
                if (!color) {
                    ctx.beginPath();
                    ctx.moveTo(x, y + 1);
                    ctx.lineTo(x + 9, y - 8);
                    ctx.stroke();
                }
                ctx.fillStyle = '#36556C';
                ctx.fillText(label, x + 14, y);
            }
        }
        if (line.scale) {
            const s = line.scale, length = Math.min(106, width * .25), g = ctx.createLinearGradient(12, 0, 12 + length, 0);
            s.stops.forEach((v, i) => g.addColorStop(i / (s.stops.length - 1), v));
            ctx.fillStyle = g;
            ctx.fillRect(12, y - 8, length, 8);
            ctx.fillStyle = '#36556C';
            ctx.fillText(`${s.label} ${s.unit}　${numberText(s.min)} — ${numberText(s.max)}`, 19 + length, y, width - length - 30);
        }
        y += 19;
    }
    return surface;
}
