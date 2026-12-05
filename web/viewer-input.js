// Pointer capture keeps a drag in its starting pane even when it crosses the divider.
export function bindInput(canvas, tools, signal) {
    const pointers = new Map();
    let gesture = null;
    const coords = e => tools.point(e.clientX, e.clientY);

    function release(id) {
        if (canvas.hasPointerCapture(id)) {
            canvas.releasePointerCapture(id);
        }
        pointers.delete(id);
    }

    function cancel() {
        gesture = null;
        tools.rubber(null);
        for (const id of [...pointers.keys()]) {
            release(id);
        }
    }
    const touches = () => [...pointers.values()].filter(p => p.touch);

    function pinchPair() {
        const [a, b] = touches();
        if (!a || !b) {
            return null;
        }
        return { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2, d: Math.max(1, Math.hypot(a.x - b.x, a.y - b.y)) };
    }
    canvas.addEventListener('pointerdown', e => {
        if (e.button > 2 || pointers.has(e.pointerId)) {
            return;
        }
        const p = coords(e), view = tools.viewAt(p.x);
        if (!view) {
            return;
        }
        if (gesture && e.pointerType !== 'touch') {
            return;
        }
        canvas.focus({ preventScroll: true });
        tools.start();
        e.preventDefault();
        pointers.set(e.pointerId, { ...p, touch: e.pointerType === 'touch' });
        canvas.setPointerCapture(e.pointerId);
        if (touches().length >= 2) {
            gesture = { mode: 'pinch', view: gesture?.view ?? view, pair: pinchPair() };
            tools.rubber(null);
            return;
        }
        const engineer = tools.preset?.() === 'engineering' && e.pointerType !== 'touch';
        const box = e.button === 0 && (e.altKey || tools.boxMode());
        const mode = box ? 'box' : engineer
            ? (e.button === 1 ? (e.shiftKey ? 'pan' : 'orbit') : e.button === 2 ? 'menu' : 'select')
            : (e.button === 1 || e.button === 2 || e.shiftKey ? 'pan' : 'orbit');
        gesture = { mode, view, id: e.pointerId, start: p, last: p, drag: false };
    }, { signal });
    canvas.addEventListener('pointermove', e => {
        const old = pointers.get(e.pointerId);
        if (!old || !gesture) {
            return;
        }
        const p = coords(e);
        pointers.set(e.pointerId, { ...p, touch: old.touch });
        if (gesture.mode === 'pinch') {
            const next = pinchPair();
            if (!next) {
                return;
            }
            const prev = gesture.pair;
            tools.zoom(gesture.view, prev.x, prev.y, prev.d / next.d);
            tools.pan(gesture.view, next.x - prev.x, next.y - prev.y);
            gesture.pair = next;
            return;
        }
        if (e.pointerId !== gesture.id) {
            return;
        }
        const g = gesture;
        if (!g.drag && Math.hypot(p.x - g.start.x, p.y - g.start.y) < 3 * tools.ratio()) {
            return;
        }
        g.drag = true;
        if (g.mode === 'box') {
            tools.rubber(g.view, g.start, p);
        }
        else if (g.mode === 'pan') {
            tools.pan(g.view, p.x - g.last.x, p.y - g.last.y);
        }
        else if (g.mode === 'orbit') {
            tools.orbit((p.x - g.last.x) / tools.ratio(), (p.y - g.last.y) / tools.ratio());
        }
        g.last = p;
    }, { signal });
    canvas.addEventListener('pointerup', e => {
        if (!pointers.has(e.pointerId)) {
            return;
        }
        const g = gesture, p = coords(e);
        release(e.pointerId);
        if (!g) {
            return;
        }
        if (g.mode === 'pinch') {
            // A remaining finger continues the gesture without becoming a tap.
            const remaining = touches();
            if (remaining.length >= 2) {
                g.pair = pinchPair();
                return;
            }
            if (remaining.length) {
                const [id, last] = [...pointers].find(([, v]) => v.touch);
                gesture = { id, start: last, last, drag: true, mode: 'pan', view: g.view };
            }
            else {
                gesture = null;
            }
            return;
        }
        gesture = null;
        tools.rubber(null);
        if (g.mode === 'box' && g.drag) {
            tools.box(g.view, g.start, p);
        }
        else if (!g.drag && e.button === 0 && g.mode !== 'pan') {
            tools.pick(g.view, p, e.ctrlKey || e.metaKey);
        }
    }, { signal });
    canvas.addEventListener('lostpointercapture', e => {
        if (pointers.has(e.pointerId)) {
            cancel();
        }
    }, { signal });
    canvas.addEventListener('pointercancel', cancel, { signal });
    canvas.addEventListener('contextmenu', e => {
        e.preventDefault();
        if (tools.preset?.() === 'engineering') {
            const p=coords(e), view=tools.viewAt(p.x);
            if(view) tools.context?.(view,p,e);
        }
    }, { signal });
    canvas.addEventListener('wheel', e => {
        if (!canvas.matches(':focus')) {
            return;
        }
        const p = coords(e), view = tools.viewAt(p.x);
        if (!view) {
            return;
        }
        e.preventDefault();
        const units = e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? canvas.clientHeight : 1;
        tools.zoom(view, p.x, p.y, Math.exp(Math.max(-2, Math.min(2, e.deltaY * units * .0015))));
    }, { passive: false, signal });
    canvas.addEventListener('dblclick', e => {
        e.preventDefault();
        if(!tools.focus?.()) tools.fit();
    }, { signal });
    canvas.addEventListener('keydown', e => {
        const delta = { ArrowLeft: [-16, 0], ArrowRight: [16, 0], ArrowUp: [0, -16], ArrowDown: [0, 16] }[e.key];
        if (delta) {
            e.preventDefault();
            if (e.shiftKey) {
                tools.pan('primary', delta[0] * tools.ratio(), delta[1] * tools.ratio());
            }
            else {
                tools.orbit(...delta);
            }
            return;
        }
        if (['+', '=', '-', 'Home', 'f', 'F'].includes(e.key)) {
            e.preventDefault();
            if (e.key === 'Home') {
                tools.reset();
            }
            else if (e.key.toLowerCase() === 'f') {
                tools.fit();
            }
            else {
                tools.zoom('primary', null, null, e.key === '-' ? 1.2 : 1 / 1.2);
            }
        }
    }, { signal });
    return cancel;
}
