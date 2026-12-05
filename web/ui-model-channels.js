import { btn, div, el, note, tabs, text, why } from './ui-core.js';

const views = [['overview', '图 5 · 区块总览'], ['group', '图 6 · W-A 井组'], ['corridor', '图 8 · 条带通道']];
const layers = [
  { id: 'media2', name: '裂缝', color: '#67BAC5' },
  { id: 'media3', name: '孔洞', color: '#5488B7' },
  { id: 'media1', name: '洞穴', color: '#9AAE65' },
  { id: 'path', name: '候选路径', color: '#A76824' },
  { id: 'network', name: 'NODSIM 节点网络', color: '#944679' },
];
const layerColors = Object.fromEntries(layers.map(({ id, color }) => [id, color]));
const wellColors = {
  '#ffbd73': '#a35c14', '#fb8e85': '#a23f40', '#f4e1a3': '#81621f', '#d2abe7': '#75509a',
  '#86ccb3': '#247859', '#c4e6ed': '#346e87', '#efb9e8': '#a15490',
};
const ink = '#24374A';
const grid = '#CBD7E0';

let library;
function loadPlotly() {
  if (window.Plotly) return Promise.resolve(window.Plotly);
  library ??= new Promise((resolve, reject) => {
    const script = el('script', { src: '/yingmai-channel-plotly.js' });
    script.onload = () => window.Plotly ? resolve(window.Plotly) : reject(new Error('三维绘图组件未加载'));
    script.onerror = () => { script.remove(); reject(new Error('三维绘图组件无法读取')); };
    document.head.append(script);
  }).catch(error => { library = null; throw error; });
  return library;
}

function layerOf(trace) {
  if (trace.legendgroup?.startsWith('media')) return trace.legendgroup;
  if (trace.name?.startsWith('NODSIM')) return 'network';
  if (trace.name?.includes('—')) return 'path';
  return undefined;
}

function lightTrace(trace, visible) {
  const result = structuredClone(trace);
  const group = layerOf(trace);
  if (group) {
    result.visible = visible[group];
    const color = layerColors[group];
    if (result.type === 'heatmap') result.colorscale = [[0, color], [1, color]];
    if (result.type === 'mesh3d') result.color = color;
    if (result.line) result.line.color = color;
    if (result.marker) result.marker.color = color;
  } else {
    if (result.line?.color) result.line.color = wellColors[result.line.color] ?? result.line.color;
    if (result.marker?.color) result.marker.color = wellColors[result.marker.color] ?? result.marker.color;
  }
  if (result.textfont) result.textfont.color = ink;
  return result;
}

function lightLayout(input) {
  const layout = structuredClone(input);
  layout.paper_bgcolor = '#FFFFFF';
  layout.plot_bgcolor = '#FFFFFF';
  layout.font = { ...layout.font, color: ink };
  if (layout.scene) {
    layout.scene.bgcolor = '#FFFFFF';
    for (const axis of ['xaxis', 'yaxis', 'zaxis']) {
      Object.assign(layout.scene[axis], { backgroundcolor: '#FFFFFF', gridcolor: grid, zerolinecolor: grid });
    }
  } else {
    for (const axis of ['xaxis', 'yaxis']) layout[axis].gridcolor = grid;
    for (const annotation of layout.annotations ?? []) {
      annotation.font.color = ink;
      if (annotation.arrowcolor) annotation.arrowcolor = ink;
    }
    for (const shape of layout.shapes ?? []) shape.line.color = ink;
  }
  return layout;
}

export function channelWorkbench(ctx) {
  const graphs = [el('div', { class: 'model-channel-graph', 'aria-label': '井间通道平面投影' }),
    el('div', { class: 'model-channel-graph', 'aria-label': '井间通道三维体素' })];
  const title = el('h3', { class: 'model-channel-title' });
  const info = text('正在读取井间通道数据…');
  info.setAttribute('role', 'status');
  const toggles = Object.fromEntries(layers.map(({ id }) => [id, el('input', { type: 'checkbox' })]));
  for (const [id, control] of Object.entries(toggles)) control.checked = id !== 'network';
  const flags = () => Object.fromEntries(Object.entries(toggles).map(([id, control]) => [id, control.checked]));
  const switcher = div('model-channel-tabs');
  const initial = views.findIndex(([id]) => id === ctx.options.channelScene);
  let active = initial < 0 ? 1 : initial;
  let engine, scenes, previousSize = '';
  let queue = Promise.resolve();
  const config = { responsive: true, displaylogo: false, scrollZoom: false,
    toImageButtonOptions: { format: 'png', filename: '英买井间通道', scale: 2 } };

  function select(index, focus = false) {
    active = index;
    ctx.options.channelScene = views[index][0];
    switcher.replaceChildren(tabs(views, views[index][0], id => select(views.findIndex(([key]) => key === id), true), '井间通道视图'));
    if (focus) switcher.querySelector('[aria-selected="true"]')?.focus();
    if (!scenes) return;
    const scene = scenes[index];
    title.textContent = scene.title;
    info.textContent = scene.desc;
    const visible = flags();
    run(() => Promise.all(graphs.map((graph, i) => {
      const spec = i ? scene.body : scene.map;
      return engine.react(graph, spec.data.map(trace => lightTrace(trace, visible)), lightLayout(spec.layout), config);
    })));
  }

  function run(action) {
    queue = queue.then(() => {
      if (!ctx.signal.aborted) return action();
    }).catch(error => {
      if (!ctx.signal.aborted) info.textContent = why(error);
    });
  }

  function updateLayer(id) {
    const visible = toggles[id].checked;
    run(() => Promise.all(graphs.map(graph => {
      const indexes = (graph.data ?? []).flatMap((trace, index) => layerOf(trace) === id ? [index] : []);
      if (indexes.length) return engine.restyle(graph, { visible }, indexes);
    })));
  }

  for (const [id, control] of Object.entries(toggles)) control.onchange = () => updateLayer(id);
  const view = el('section', { class: 'panel model-channel-panel', 'aria-label': '井间通道' }, div('panelbody model-channel-view',
    switcher,
    div('model-channel-heading', title, info),
    div('model-channel-tools',
      div('model-channel-layers', layers.map(({ id, name, color }) => el('label', {}, toggles[id],
        el('span', { class: 'model-channel-swatch', style: `--channel-swatch:${color}`, 'aria-hidden': 'true' }), name))),
      btn('复位视角', () => select(active), { kind: 'mini' })
    ),
    div('model-channel-plots',
      el('section', { class: 'model-channel-plot' }, el('h4', {}, '平面投影'), graphs[0]),
      el('section', { class: 'model-channel-plot' }, el('h4', {}, '三维通道与井轨迹'), graphs[1])
    ),
    text('工程坐标 · 名义深度 · 三维垂向放大 4 倍')
  ));
  select(active);
  const observer = new ResizeObserver(() => {
    const size = graphs.map(graph => `${graph.clientWidth}:${graph.clientHeight}`).join('/');
    if (!engine || !graphs.every(graph => graph._fullLayout) || size === previousSize) return;
    previousSize = size;
    run(() => Promise.all(graphs.map(graph => engine.Plots.resize(graph))));
  });
  graphs.forEach(graph => observer.observe(graph));
  ctx.onDispose(() => {
    observer.disconnect();
    queue.finally(() => graphs.forEach(graph => { if (graph._fullLayout) engine.purge(graph); }));
  });
  Promise.all([loadPlotly(), import('./yingmai-channel-data.js')]).then(([plotly, payload]) => {
    if (ctx.signal.aborted) return;
    engine = plotly;
    scenes = payload.default;
    select(active);
  }).catch(error => {
    if (!ctx.signal.aborted) info.replaceWith(note(why(error), 'warn'));
  });
  return view;
}
