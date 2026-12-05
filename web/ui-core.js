// Shared presentation primitives. API values are inserted as text or control values only.
export const pages = [
  [
    'overview',
    '项目概览',
    '项目与数据',
    '查看研究域、模型版本和后台任务，核对现场计算所需资料。',
    'overview',
  ],
  [
    'seismic',
    '数据与地震属性',
    '项目与数据',
    '浏览原生索引上的地震切片，查询属性原值与数据来源。',
    'seismic',
  ],
  ['units', '基本单元提取', '静态建模', '按类别追溯局部体素归属，检查提取配置与对象证据。', 'units'],
  ['contacts', '连接关系查询', '静态建模', '检查几何连接、接触面和端点双侧的原始属性。', 'contacts'],
  ['model', '三维模型工作台', '静态建模', '浏览全区与局部网络，按真实对象编号查询节点和边。', 'model'],
  [
    'reduction',
    '网络分块与降阶',
    '静态建模',
    '在同一研究域对照几何分块，核对单相试验的误差与耗时。',
    'reduction',
  ],
  [
    'simulation',
    '物理参数与正演',
    '模拟与评价',
    '查看工程计算条件、井控事件与合成算例的压力和产量。',
    'simulation',
  ],
  ['history', '历史拟合', '模拟与评价', '对照先验、后验与合成参考值，独立检查拟合和留出期。', 'history'],
  [
    'dynamic',
    '动态分析与优化',
    '模拟与评价',
    '按真实时步查询局部压力与有符号通量，管理开发方案。',
    'dynamic',
  ],
  ['jobs', '计算任务与成果', '运行管理', '跟踪任务状态与日志，核对成果清单、来源和文件摘要。', 'jobs'],
];
export const routeKey = (hash) => {
  const key = String(hash || '')
    .replace(/^#\/?/, '')
    .split(/[/?&]/)[0];
  const ordinal = /^\d{1,2}$/.test(key) ? pages[Number(key) - 1] : null;
  return (ordinal || pages.find((item) => item[0] === key) || pages[0])[0];
};
export function modelFor(models, kind, selectedId) {
  const candidates = models.filter((item) => !kind || item.data_kind === kind);
  return (
    candidates.find((item) => item.id === selectedId) ||
    candidates.find(
      (item) => item.id === (kind === 'synthetic' ? 'yingmai-synthetic' : 'yingmai-static')
    ) ||
    candidates[0]
  );
}
export const pathID = (id) => encodeURIComponent(String(id));
export const items = (data) => (Array.isArray(data) ? data : Array.isArray(data?.items) ? data.items : []);
export const activeJob = (status) =>
  ['queued', 'validating', 'running', 'cancel_requested', 'submitted', 'pending', 'cancelling'].includes(
    status
  );
export const domain = (value) =>
  ({
    real_index: '真实索引域',
    synthetic: '合成验证',
    field: '现场资料',
    native_index: '原生索引',
    index_only: '索引候选',
    synthetic_ready: '合成就绪',
    physical_ready: '物理就绪',
  })[value] ||
  value ||
  '待登记';
const states = {
  runnable_verified: '已验证可运行',
  import_only: '仅查看成果',
  blocked_data: '资料阻塞',
  reserved: '接口预留',
  failed_verification: '验证失败',
  queued: '已排队',
  validating: '校验中',
  running: '运行中',
  cancel_requested: '正在取消',
  succeeded: '已完成',
  failed: '失败',
  cancelled: '已取消',
  blocked: '已阻塞',
  interrupted: '已中断',
  ready: '就绪',
  candidate: '候选',
  closed: '已关闭',
  draft: '草稿',
  committed: '已提交版本',
  cancelling: '正在取消',
  registered: '已登记',
  archived: '已归档',
  active: '使用中',
  unknown: '待核实',
};
export const stateLabel = (value) => states[value] || value || '待核实';
export const tones = {
  good: ['runnable_verified', 'succeeded', 'ready'],
  warn: ['blocked_data', 'blocked', 'failed_verification', 'failed', 'interrupted'],
  info: ['running', 'queued', 'validating', 'import_only'],
};
export const tone = (value) => Object.keys(tones).find((k) => tones[k].includes(value)) || 'muted';
export const color = {
  C: '#00A087',
  F: '#D9854F',
  M_v: '#4C9BC4',
  M_m: '#9D907C',
  W: '#3C5488',
  flow: '#C18B5B',
  exchange: '#5C9BB8',
  face: '#E64B35',
  missing: '#A8B5BF',
  blue: '#326F9F',
  ink: '#3C5488',
};
const paths = {
  overview: 'M3 3h7v7H3z M14 3h7v4h-7z M14 11h7v10h-7z M3 14h7v7H3z',
  seismic: 'M2 14h3l2-8 3 14 3-17 3 14 2-7 2 4h2',
  units: 'm12 2 8 4.5-8 4.5-8-4.5z M4 7v9l8 5 8-5V7 M12 11v10',
  contacts: 'M8 6h7 M7 8l4 8 M17 8l-4 8 M6 3a3 3 0 1 0 .1 0z M18 3a3 3 0 1 0 .1 0z M12 16a3 3 0 1 0 .1 0z',
  model: 'm12 2 9 5v10l-9 5-9-5V7z M3 7l9 5 9-5 M12 12v10',
  reduction: 'M3 4h5v5H3z M16 4h5v5h-5z M9 16h6v5H9z M5.5 9v3h13V9 M12 12v4',
  simulation: 'M3 5h5m5 0h8M3 12h10m5 0h3M3 19h2m5 0h11 M8 2v6 M14 9v6 M6 16v6',
  history: 'M3 3v17h18 M5 16l5-6 4 3 7-8 M6 12l4-4 4 1 5-5',
  dynamic: 'M3 17c3-10 5 4 8-6s6 9 10-7 M3 21h18',
  jobs: 'M6 4h13v17H5V4z M9 3h6v3H9z M8 11h8 M8 15h6',
  plus: 'M12 5v14 M5 12h14',
  refresh: 'M20 7a8 8 0 1 0 1 7 M20 2v6h-6',
  download: 'M12 3v12m-5-5 5 5 5-5 M4 16v5h16v-5',
  folder: 'M3 6h7l2 2h9v12H3z',
  layers: 'm12 3 10 5-10 5L2 8z M3 12l9 5 9-5 M3 16l9 5 9-5',
  info: 'M12 3a9 9 0 1 0 .1 0z M12 10v6 M12 7h.01',
  chart: 'M3 3v17h18 M6 15l4-5 4 2 6-7',
  filter: 'M3 5h18l-7 8v6l-4 2v-8z',
  save: 'M4 3h13l4 4v14H3V3z M7 3v7h10V3 M7 21v-7h10v7',
  search: 'M10 3a7 7 0 1 0 .01 0z M15 15l6 6',
  clock: 'M12 3a9 9 0 1 0 .1 0z M12 7v5l3 2',
  shield: 'm12 2 8 3v6c0 5-4 8-8 11-4-3-8-6-8-11V5z M8 12l3 3 5-6',
  play: 'm7 4 13 8-13 8z',
  file: 'M5 2h9l5 5v15H5z M14 2v6h5 M8 13h8 M8 17h6',
  table: 'M3 4h18v16H3z M3 9h18 M9 9v11',
  eye: 'M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12z M12 9a3 3 0 1 0 .1 0z',
  arrow: 'M4 12h15m-6-6 6 6-6 6',
  close: 'm5 5 14 14m0-14L5 19',
  pin: 'M12 3a6 6 0 0 0-6 6c0 5 6 12 6 12s6-7 6-12a6 6 0 0 0-6-6z M12 7a2 2 0 1 0 .1 0z',
};
export function icon(name, size = 17) {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  Object.entries({
    viewBox: '0 0 24 24',
    width: size,
    height: size,
    fill: 'none',
    stroke: 'currentColor',
    'stroke-width': 1.65,
    'stroke-linecap': 'round',
    'stroke-linejoin': 'round',
    'aria-hidden': 'true',
  }).forEach(([k, v]) => svg.setAttribute(k, v));
  const path = document.createElementNS(ns, 'path');
  path.setAttribute('d', paths[name] || paths.file);
  svg.append(path);
  return svg;
}
export function el(tag, attrs, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === 'class') node.className = v;
    else if (k.startsWith('on') && typeof v === 'function') node.addEventListener(k.slice(2), v);
    else if (
      ['value', 'checked', 'disabled', 'selected', 'required', 'hidden', 'readOnly', 'multiple'].includes(k)
    )
      node[k] = v;
    else node.setAttribute(k, v === true ? '' : String(v));
  }
  for (const child of children.flat(Infinity))
    if (child != null && child !== false) node.append(child instanceof Node ? child : String(child));
  return node;
}
export const div = (cls, ...children) => el('div', { class: cls }, ...children);
export const text = (value, cls = 'muted') => el('p', { class: cls }, value);
export const row = (...children) => div('row', ...children);
export const stack = (...children) => div('stack', ...children);
export function btn(label, fn, options = {}) {
  const { kind = '', glyph = '', title = '', disabled = false } = options;
  return el(
    'button',
    { type: 'button', class: `btn ${kind}`, title: title || undefined, disabled, onclick: fn },
    glyph ? icon(glyph, 15) : null,
    label
  );
}
export const badge = (value, style = 'muted') => el('span', { class: `badge ${style}` }, value);
export const status = (value) => badge(stateLabel(value), tone(value));
export const note = (message, style = 'info') =>
  div(`note ${style}`, icon('info', 15), el('span', {}, message));
export const empty = (title, detail = '', glyph = 'folder') =>
  div('empty', icon(glyph, 24), el('strong', {}, title), detail ? el('span', {}, detail) : null);
export const loading = (message = '正在读取数据…') =>
  div('loading', el('i', { 'aria-hidden': 'true' }), message);
export const fmt = (v, digits = 6) => {
  if (v == null || v === '') return '—';
  if (typeof v === 'boolean') return v ? '是' : '否';
  if (typeof v === 'number' && Number.isFinite(v) && v !== 0 && (Math.abs(v) < 1e-4 || Math.abs(v) >= 1e13))
    return Number(v.toPrecision(digits)).toExponential();
  if (typeof v === 'number')
    return Number.isFinite(v)
      ? v.toLocaleString('zh-CN', { maximumSignificantDigits: Number.isInteger(v) ? 16 : digits })
      : '—';
  if (Array.isArray(v)) return v.map((x) => fmt(x, digits)).join(' / ');
  return typeof v === 'object' ? JSON.stringify(v) : String(v);
};
export function number(v) {
  return v == null ||
    typeof v === 'boolean' ||
    (typeof v === 'string' && !v.trim()) ||
    !Number.isFinite(Number(v))
    ? null
    : Number(v);
}
export const kv = (pairs) =>
  el(
    'dl',
    { class: 'kv' },
    pairs.map(([label, value]) =>
      div('kvrow', el('dt', {}, label), el('dd', {}, value instanceof Node ? value : fmt(value)))
    )
  );
export const panel = (title, body, options = {}) =>
  el(
    'section',
    { class: `panel ${options.cls || ''}` },
    div('panelhead', el('h2', {}, options.glyph ? icon(options.glyph, 16) : null, title), options.action),
    div('panelbody', body)
  );
export const tiles = (cards) =>
  div(
    'metrics',
    cards.map(([label, value, suffix, glyph = 'layers', style = '']) =>
      div(
        `metric ${style}`,
        div('metric-head', label, icon(glyph, 17)),
        el('strong', {}, fmt(value)),
        el('small', {}, suffix)
      )
    )
  );
export function table(
  headers,
  rows,
  { message = '当前条件下没有记录', select, onRow, compact = false } = {}
) {
  const body = el(
    'tbody',
    {},
    rows.map((entry, i) =>
      el(
        'tr',
        {
          class: onRow ? `clickrow ${select === i ? 'chosen' : ''}` : '',
          tabindex: onRow ? 0 : null,
          onclick: onRow ? () => onRow(i) : null,
          onkeydown: onRow
            ? (e) => {
                if (e.key === 'Enter' || e.key === ' ') {
                  e.preventDefault();
                  onRow(i);
                }
              }
            : null,
        },
        entry.map((v) => el('td', {}, v instanceof Node ? v : fmt(v)))
      )
    )
  );
  return div(
    `tablewrap ${compact ? 'compact' : ''}`,
    el(
      'table',
      {},
      el(
        'thead',
        {},
        el(
          'tr',
          {},
          headers.map((v) => el('th', { scope: 'col' }, v))
        )
      ),
      body
    ),
    rows.length ? null : empty(message, '', 'table')
  );
}
export function select(options, value, onChange, label = '选择') {
  const node = el(
    'select',
    { 'aria-label': label, onchange: (e) => onChange?.(e.target.value) },
    options.map((opt) => {
      const [key, label, dis] = Array.isArray(opt) ? opt : [opt, opt];
      return el('option', { value: key, disabled: !!dis }, label);
    })
  );
  if (value != null) node.value = String(value);
  if (!options.length) node.disabled = true;
  return node;
}
export const field = (label, input, hint) =>
  el('label', { class: 'field' }, el('span', {}, label), input, hint && el('small', {}, hint));
export const tabs = (options, value, change, label = '工作区选项') =>
  div(
    'tabs',
    el(
      'div',
      { role: 'tablist', 'aria-label': label },
      options.map(([id, name]) =>
        el(
          'button',
          {
            type: 'button',
            role: 'tab',
            'aria-selected': String(id === value),
            class: id === value ? 'selected' : '',
            onclick: () => change(id),
          },
          name
        )
      )
    )
  );
export const picks = (options, value, change) =>
  div(
    'picks',
    options.map(([id, label, tail]) =>
      el(
        'button',
        {
          type: 'button',
          class: `pick ${id === value ? 'selected' : ''}`,
          'aria-pressed': String(id === value),
          onclick: () => change(id),
        },
        el('span', {}, label),
        tail ? el('small', {}, tail) : null
      )
    )
  );
export const legend = (entries) =>
  div(
    'legend',
    entries.map(([label, c]) => {
      const sw = el('i', {});
      sw.style.backgroundColor = c;
      return el('span', {}, sw, label);
    })
  );
export const jsonBox = (data) => el('pre', { class: 'jsonbox' }, JSON.stringify(data, null, 2));
export const details = (label, body, open = false) =>
  el('details', { class: 'details', open }, el('summary', {}, label), body);
export function csvText(rows) {
  return rows
    .map((row) =>
      row
        .map((v) => {
          let s = v == null ? '' : typeof v === 'object' ? JSON.stringify(v) : String(v);
          if (typeof v === 'string' && /^[=+@\-\t\r]/.test(s) && number(s) === null) s = "'" + s;
          return /[",\r\n]/.test(s) ? '"' + s.replaceAll('"', '""') + '"' : s;
        })
        .join(',')
    )
    .join('\r\n');
}
export function saveFile(name, data, type = 'application/json') {
  const a = el('a', { download: name.replace(/[<>:"/\\|?*\x00-\x1f]/g, '_').slice(0, 160) });
  const url = URL.createObjectURL(data instanceof Blob ? data : new Blob([data], { type }));
  a.href = url;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}
export const exportJSON = (name, data) => saveFile(name + '.json', JSON.stringify(data, null, 2));
export const exportCSV = (name, header, rows) =>
  saveFile(name + '.csv', '\uFEFF' + csvText([header, ...rows]), 'text/csv;charset=utf-8');
export function toast(message, bad = false) {
  const item = div(`toast ${bad ? 'bad' : ''}`, icon(bad ? 'info' : 'shield', 16), message);
  document.querySelector('#toasts')?.append(item);
  setTimeout(() => item.remove(), 5400);
}
export function why(error) {
  const blockers =
    error?.payload?.blockers || error?.payload?.error?.blockers || error?.payload?.details?.blockers;
  return [
    error.message,
    ...(Array.isArray(blockers)
      ? blockers.map((b) => (typeof b === 'string' ? b : b.reason || b.message || b.code))
      : []),
  ]
    .filter(Boolean)
    .join(' · ');
}
export async function api(endpoint, { params, body, method, signal } = {}) {
  const url = new URL('/api/v1' + endpoint, location.origin);
  for (const [k, v] of Object.entries(params || {})) if (v != null && v !== '') url.searchParams.set(k, v);
  const sceneRequest = endpoint === '/data/scene';
  if (sceneRequest) url.searchParams.set('format', 'ndg1');
  const accept = sceneRequest ? 'application/vnd.nodsim.geometry, application/json' : 'application/json';
  const res = await fetch(url, {
    method: method || (body === undefined ? 'GET' : 'POST'),
    signal,
    cache: 'no-store',
    credentials: 'same-origin',
    headers:
      body === undefined
        ? { Accept: accept }
        : { Accept: 'application/json', 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (
    sceneRequest &&
    res.ok &&
    res.headers.get('content-type')?.split(';')[0].trim() === 'application/vnd.nodsim.geometry'
  ) {
    const { decodeScene } = await import('./scene-wire.js');
    return decodeScene(await res.arrayBuffer());
  }
  const isJson = res.headers.get('content-type')?.includes('json');
  const payload = isJson ? await res.json() : null;
  if (!res.ok || (!isJson && res.status !== 204)) {
    const message =
      payload?.message ||
      payload?.error?.message ||
      (typeof payload?.detail === 'string' ? payload.detail : null) ||
      (res.ok ? '服务返回了非数据内容' : `请求失败（HTTP ${res.status}）`);
    throw Object.assign(new Error(message), { status: res.status, payload });
  }
  return payload;
}
