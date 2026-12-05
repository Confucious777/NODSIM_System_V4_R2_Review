import {builderPanel} from './ui-s03.js';
import {
  div,
  el,
  btn,
  row,
  stack,
  text,
  badge,
  note,
  empty,
  loading,
  panel,
  kv,
  table,
  tabs,
  tiles,
  picks,
  select,
  field,
  fmt,
  status,
  details,
  exportJSON,
  exportCSV,
  color,
  toast,
} from './ui-core.js';
import {
  three,
  workbench,
  source,
  sceneView,
  allLegend,
  taskControl,
  configuration,
  input,
  fill,
  blocker,
  offers,
  onExpand,
  modelOptions,
  resolvedModel,
  editedNamespace,
  downloadLink,
} from './ui-workspace.js';
import { chart } from './ui-plots.js';
import { editButton } from './ui-model-editor.js';

export { seismic } from './ui-seismic.js';
const unitKinds = [
  ['C', 'C · 洞穴储集'],
  ['F', 'F · 主缝洞输运'],
  ['M_v', 'Mᵥ · 孔洞储集'],
  ['W', 'W · 井单元'],
  ['M_matrix', 'Mₘ · 基质'],
];
const edgeKinds = [
  ['flow', '主流动连接', 'flow'],
  ['exchange', '介质交换', 'exchange'],
  ['completion', '完井连接', 'completion'],
];
const pc = (v) => (v == null ? '—' : fmt(100 * v, 4) + '%');
const xyz = (id) => {
  const p = String(id).split(',').map(Number);
  return p.length === 3 && p.every(Number.isInteger) ? p : null;
};
function evidenceTable(obj) {
  const sides = !!obj.src;
  if (!obj.attributes) return note('该来源未提供原始属性统计。');
  const entries = Object.entries(obj.attributes);
  return sides
    ? table(
        ['属性', 'A 均值 / 覆盖', 'B 均值 / 覆盖'],
        entries.map(([key, v]) => [
          key,
          [fmt(v.src?.mean, 4), pc(v.src?.coverage)].join(' / '),
          [fmt(v.dst?.mean, 4), pc(v.dst?.coverage)].join(' / '),
        ]),
        { compact: true }
      )
    : table(
        ['属性', '均值', '有效覆盖'],
        entries.map(([key, v]) => [key, v.mean, pc(v.coverage)]),
        { compact: true }
      );
}
function ownershipList(ctx, model, id, onPoint) {
  const shell = div('stack', loading());
  let offset = 0;
  function read() {
    fill(ctx, shell, async () => {
      if (!(await offers('/data/ownership')))
        return note('当前数据服务提供表面体素逐点追溯，完整归属分页接口待加载。');
      const page = await ctx.science('ownership', { model, id, offset, limit: 12 });
      return stack(
        table(['IL', 'XL', 'k'], page.items, {
          compact: true,
          onRow: onPoint ? (i) => onPoint(page.items[i]) : undefined,
        }),
        div(
          'pagination',
          btn(
            '上一页',
            () => {
              offset -= 12;
              read();
            },
            { kind: 'mini', disabled: offset === 0 }
          ),
          el('span', {}, `${offset + 1}–${Math.min(offset + 12, page.total)} / ${fmt(page.total)}`),
          btn(
            '下一页',
            () => {
              offset += 12;
              read();
            },
            { kind: 'mini', disabled: offset + 12 >= page.total }
          )
        ),
        btn('导出当前归属页', () => exportJSON(`${model}-${id}-归属-${offset}`, page), { kind: 'mini' })
      );
    });
  }
  read();
  return shell;
}
function entityDetails(obj) {
  const edge = obj.src != null;
  const fields = edge
    ? [
        ['边键', obj.id],
        ['端点 A / B', [obj.src, obj.dst]],
        ['IL / XL / k 面数', obj.faces],
        ['共享面合计', obj.face_total],
        ['传导系数 T', obj.transmissibility ?? '待标定'],
      ]
    : [
        ['节点 ID', obj.id],
        ['类型', obj.kind],
        ['体素数', obj.voxel_count],
        ['IL / XL / k', [obj.il, obj.xl, obj.k]],
        ['连通分量', obj.component],
        ['邻边数', obj.degree],
        ['原始 P 积分', obj.p_raw],
        ['孔隙体积 PV', obj.pv ?? '待标定'],
      ];
  return stack(
    kv([['来源模型', obj.model], ...fields, ...(obj.status ? [['编辑状态', status(obj.status)]] : [])]),
    obj.parameters && Object.keys(obj.parameters).length ? source(obj.parameters, '已登记参数及来源') : null,
    evidenceTable(obj),
    source({ file: obj.source, attributes: obj.attributes_source || obj.node_source }, '原始数据引用'),
    btn('导出对象记录', () => exportJSON(`${obj.model}-${obj.id}`, obj), { glyph: 'download' })
  );
}
function layerControls(viewer, scene) {
  const nodes = scene.layers.map((l) => {
    const settings = viewer.getState().layers?.[l.name] || {};
    const visible = el('input', {
      type: 'checkbox',
      checked: settings.visible ?? true,
      'aria-label': '显示 ' + l.name,
    });
    const opacity = input(settings.opacity ?? l.opacity ?? 1, 'range', {
      min: 0,
      max: 1,
      step: 0.05,
      'aria-label': l.name + '透明度',
    });
    visible.onchange = () => viewer.setState({ layers: { [l.name]: { visible: visible.checked } } });
    opacity.oninput = () => viewer.setState({ layers: { [l.name]: { opacity: Number(opacity.value) } } });
    return div('layer-control', el('label', {}, visible, l.name), opacity);
  });
  return div('checks', nodes);
}
function surfaceSections(scene, onPoint, owned) {
  const ids = new Map();
  for (const layer of scene.layers)
    if (layer.kind === 'voxel')
      for (const id of layer.ids) {
        if (!ids.has(id)) {
          const p = xyz(id);
          if (p) ids.set(id, p);
        }
      }
  const points = owned || [...ids.values()];
  if (!points.length) return empty('场景未提供可定位的表面体素');
  return div(
    'minigrid',
    [0, 1, 2].map((axis) => {
      const counts = new Map();
      for (const p of points) counts.set(p[axis], (counts.get(p[axis]) || 0) + 1);
      const plane = [...counts].sort((a, b) => b[1] - a[1])[0][0];
      const data = points.filter((p) => p[axis] === plane);
      const cols = axis === 1 ? 0 : 1,
        rows = axis === 2 ? 0 : 2;
      const x0 = Math.min(...data.map((p) => p[cols])),
        x1 = Math.max(...data.map((p) => p[cols])),
        y0 = Math.min(...data.map((p) => p[rows])),
        y1 = Math.max(...data.map((p) => p[rows]));
      const w = x1 - x0 + 1,
        h = y1 - y0 + 1,
        canvas = el('canvas', { width: 180, height: 108, tabindex: 0, 'aria-label': '选取表面体素' });
      const c = canvas.getContext('2d');
      const scale = Math.min(170 / w, 98 / h),
        dx = (180 - scale * w) / 2,
        dy = (108 - scale * h) / 2;
      c.fillStyle = '#f0f5f8';
      c.fillRect(0, 0, 180, 108);
      c.fillStyle = scene.layers[0]?.color || color.C;
      for (const p of data)
        c.fillRect(
          dx + (p[cols] - x0) * scale,
          dy + (p[rows] - y0) * scale,
          Math.max(1, scale),
          Math.max(1, scale)
        );
      canvas.onclick = (e) => {
        const r = canvas.getBoundingClientRect();
        const ax = Math.floor((((e.clientX - r.left) / r.width) * 180 - dx) / scale) + x0,
          ay = Math.floor((((e.clientY - r.top) / r.height) * 108 - dy) / scale) + y0;
        const actual = data.find((p) => p[cols] === ax && p[rows] === ay);
        if (actual) onPoint(actual);
      };
      return el(
        'figure',
        { class: 'slice' },
        el('figcaption', {}, ['IL', 'XL', 'k'][axis] + ' = ' + plane),
        canvas
      );
    })
  );
}
function voxelEvidence(ctx, model, point, stage) {
  const [il, xl, k] = point;
  return ctx.science('voxel', { model, il, xl, k }).then((v) => {
    const entries = Object.entries(v.raw || {});
    let body = kv([
      ['标签', v.label],
      ['归属节点', v.owner],
      ['分类码', v.class_code],
      ['对象类别', v.kind],
    ]);
    if (stage === 'raw')
      body = table(
        ['原始属性', '同址值', '原生 k', '质控'],
        entries.map(([key, val]) => [key, val.value, val.native_k, val.qc]),
        { compact: true }
      );
    if (stage === 'mask') body = kv(Object.entries(v.masks || {}));
    if (stage === 'class')
      body = kv([
        ['分类码', v.class_code],
        ['实际类别', v.kind],
        ['分类原件', v.class_source],
      ]);
    return stack(
      kv([['取样 IL / XL / k', point]]),
      body,
      source(v.source),
      btn('导出体素证据', () => exportJSON(`${model}-体素-${point.join('-')}`, v), {
        kind: 'mini',
        glyph: 'download',
      })
    );
  });
}
export function units(ctx) {
  if (ctx.model?.scientific_type) return import('./ui-scientific.js').then(m => m.scienceNetwork(ctx, 'units'));
  const o = ctx.options,
    kind = o.kind || 'C';
  const stage = o.stage || 'label';
  const nav = picks(unitKinds, kind, (v) =>
    ctx.update({ kind: v, node: undefined, model: undefined, point: undefined })
  );
  const left = stack(
    builderPanel(ctx),
    panel('计算单元类型', nav, { glyph: 'units' }),
    panel(
      '提取任务',
      taskControl(ctx, { ops: ['build_network'], kind: 'real_index', title: '提交局部提取' }),
      { glyph: 'play' }
    )
  );
  const reason = blocker(ctx);
  if (reason)
    return three(
      left,
      empty('尚无局部标签数据', reason),
      panel('对象追溯', text('选择已登记的研究域和模型。'))
    );
  if (kind === 'W' || kind === 'M_matrix')
    return stack(
      three(
        left,
        panel(
          kind === 'W' ? '井轨迹与完井' : '基质范围',
          stack(
            note(
              kind === 'W'
                ? '现场井单元需要已配准井轨迹、完井时序和井指数。'
                : '基质单元需要独立有效储层掩膜和交换依据。',
              'warn'
            ),
            btn('打开工程资料', () => ctx.next('seismic', { tab: kind === 'W' ? 'wells' : 'physics' }))
          )
        ),
        panel('能力状态', badge('资料阻塞', 'warn'))
      )
    );
  const trace = ctx.catalog?.examples?.traces?.find(
    (t) => t.object_type === (kind === 'M_v' ? 'M' : kind) && t.node_id
  );
  const ns = editedNamespace(ctx) || o.model || resolvedModel(ctx, trace?.ROI || 'fault_track__block16');
  const node = o.node || (ns === trace?.ROI ? trace.node_id : undefined);
  const right = div('stack', loading()),
    evidence = div('stack', loading()),
    sections = div('stack', loading()),
    summary = div('stack'),
    nodeSel = div('stack');
  let selectedPoint = null,
    currentStage = stage;
  function pick(p) {
    if (!p) return;
    selectedPoint = p;
    o.point = p;
    fill(ctx, evidence, () => voxelEvidence(ctx, ns, p, currentStage));
  }
  const stageMenu = div('stack');
  function stageTabs() {
    stageMenu.replaceChildren(
      tabs(
        [
          ['raw', '原始属性'],
          ['mask', '候选掩膜'],
          ['class', '分类'],
          ['label', '标签与节点'],
        ],
        currentStage,
        (v) => {
          currentStage = v;
          o.stage = v;
          stageTabs();
          if (selectedPoint) pick(selectedPoint);
        }
      )
    );
  }
  stageTabs();
  const v = sceneView(
    ctx,
    'units',
    { model: ns, kind, node, limit: 9600 },
    {
      onPick: (hit) => pick(xyz(hit.id)),
      onScene: (scene) => {
        if (!scene.node) {
          const msg = empty('此类别没有登记对象', scene.reason);
          evidence.replaceChildren(msg);
          right.replaceChildren(text('没有对应节点记录。'));
          sections.replaceChildren();
          summary.replaceChildren();
          return;
        }
        fill(ctx, right, async () =>
          stack(
            entityDetails(await ctx.science('node', { model: scene.model, id: scene.node })),
            onExpand('精确体素归属', () => ownershipList(ctx, scene.model, scene.node, pick)),
            editButton(ctx, { namespace: ns, node: scene.node })
          )
        );
        fill(ctx, sections, async () => {
          if (scene.voxel_count <= 2048 && (await offers('/data/ownership'))) {
            const owned = await ctx.science('ownership', {
              model: scene.model,
              id: scene.node,
              limit: 2048,
            });
            if (owned.total === owned.items.length)
              return stack(
                surfaceSections(scene, pick, owned.items),
                text('三向切片来自完整对象标签。点击有色体素查询原值与归属。')
              );
          }
          return stack(
            surfaceSections(scene, pick),
            text('三向切片显示已载入的边界体素。点击有色体素查询归属。')
          );
        });
        const actual = o.point || xyz(scene.layers[0]?.ids?.[0]);
        if (actual) pick(actual);
        fill(ctx, nodeSel, async () => {
          const r = await ctx.science('nodes', { model: ns, kind, limit: 60 });
          const list = r.items || [];
          if (!list.some((n) => n.id === scene.node))
            list.unshift({ id: scene.node, voxel_count: scene.voxel_count });
          summary.replaceChildren(
            tiles([
              ['单元类别', kind, unitKinds.find(([k]) => k === kind)?.[1] || kind, 'units'],
              ['对象总数', r.total, '当前命名空间 · 同类节点', 'layers'],
              ['当前对象', scene.node, `${fmt(scene.voxel_count)} 体素`, 'pin'],
              ['载入表面体素', scene.layers?.reduce((n, l) => n + (l.ids?.length || 0), 0) || '—', '三维视窗已载入图元', 'model'],
            ])
          );
          return field(
            `对象 ID（${fmt(r.total)} 个）`,
            select(
              list.map((n) => [n.id, `#${n.id} · ${fmt(n.voxel_count)} 体素`]),
              scene.node,
              (id) => ctx.update({ node: Number(id), point: undefined }),
              '局部节点 ID'
            )
          );
        });
      },
    }
  );
  const namespaces = modelOptions(ctx);
  const nss = namespaces.filter(([id]) => !id.startsWith('full__'));
  const hasFullNetwork = namespaces.some(([id]) => id === 'full__block16');
  left.prepend(
    panel(
      '储渗单元选择',
      stack(
        field(
          '取样区与分块',
          select(nss, ns, (id) => ctx.update({ model: id, node: undefined, point: undefined }), '局部模型')
        ),
        nodeSel,
        text('三维视窗一次显示一个选中单元，可核对它的体素形态和地震属性。'),
        hasFullNetwork
          ? btn('查看全区网络', () => ctx.next('model', {
              namespace: 'full__block16', type: 'nodes', id: '', kind: '', component: '', adjacent: '', offset: 0,
            }), { glyph: 'model' })
          : null
      ),
      { glyph: 'layers' }
    )
  );
  return stack(
    summary,
    workbench(
    left,
    panel('单个储渗单元 · 三维体素', v.root, { glyph: 'model', action: badge(kind, 'good') }),
    panel('对象追溯', right, { glyph: 'info' }),
    panel('三向体素切片', sections, { glyph: 'seismic' }),
    panel('同址证据链', stack(stageMenu, evidence), { glyph: 'pin' })
    )
  );
}
function searchForm(label, node, submit) {
  const form = el('form', { class: 'query' }, node, el('button', { class: 'btn', type: 'submit' }, label));
  form.onsubmit = (e) => {
    e.preventDefault();
    submit();
  };
  return form;
}
function checkRecord(ctx, model, hit, target) {
  if (!hit) return;
  const key = String(hit.id);
  let coords = xyz(key);
  if (coords) {
    fill(ctx, target, () => voxelEvidence(ctx, model, coords, 'raw'));
    return;
  }
  if (hit.kind === 'contact_face' || key.includes('|')) {
    fill(ctx, target, async () => {
      let f;
      if (await offers('/data/face')) f = await ctx.science('face', { model, id: key });
      else {
        const [edge, axis, coord] = key.split('|');
        const lower = xyz(coord);
        const dim = ['IL', 'XL', 'k'].indexOf(axis);
        if (!lower || dim < 0) return empty('拾取记录没有可识别的体素坐标');
        const upper = [...lower];
        upper[dim]++;
        const [e, ...sides] = await Promise.all([
          ctx.science('edge', { model, id: edge }),
          ...[lower, upper].map(([il, xl, k]) => ctx.science('voxel', { model, il, xl, k })),
        ]);
        const a = sides.find((v) => v.label === e.src),
          b = sides.find((v) => v.label === e.dst);
        if (!a || !b) throw Error('共享面标签与端点不一致。');
        f = {
          ...e,
          edge,
          axis,
          src_voxel: [a.il, a.xl, a.k],
          dst_voxel: [b.il, b.xl, b.k],
          src_attributes: a.raw,
          dst_attributes: b.raw,
        };
      }
      return stack(
        kv([
          ['所属连接', f.edge],
          ['法向', f.axis],
          ['端点 A / B', [f.src, f.dst]],
          ['A 侧索引', f.src_voxel],
          ['B 侧索引', f.dst_voxel],
        ]),
        table(
          ['属性', 'A 侧原值', 'B 侧原值'],
          Object.keys(f.src_attributes || {}).map((k) => [
            k,
            f.src_attributes[k].value,
            f.dst_attributes[k]?.value,
          ])
        ),
        btn('导出界面样点', () => exportJSON('接触面-' + f.edge, f), { kind: 'mini' })
      );
    });
  }
}
export function contacts(ctx) {
  if (ctx.model?.scientific_type) return import('./ui-scientific.js').then(m => m.scienceNetwork(ctx, 'contacts'));
  const o = ctx.options,
    kind = o.kind || 'flow';
  const issue = blocker(ctx);
  const ref = ctx.catalog?.examples?.contacts?.[kind],
    mode = o.mode || 'local';
  const ns = editedNamespace(ctx) ||
    (mode === 'full' ? 'full__block16' : o.namespace || resolvedModel(ctx, ref?.model || 'fault_track__block16'));
  const fullTrace = ctx.catalog?.examples?.traces?.find(
    (t) => t.object_type === kind && t.ROI === ns && t.edge_id
  );
  const id =
    o.edge || (mode === 'local' && ref?.model === ns ? ref.edge : fullTrace?.edge_id) || kind + ':1';
  const modes = tabs(
    [
      ['local', '局部接触面'],
      ['full', '全区边查询'],
    ],
    mode,
    (v) => ctx.update({ mode: v, edge: undefined, namespace: undefined })
  );
  const search = input(id, 'text', { required: true, 'aria-label': '连接键', placeholder: kind + ':编号' });
  const pickBlock = div('stack', text('点击端点表面或共享面查看同址证据。'));
  const filter = panel(
    '连接类型与筛选',
    stack(
      picks(edgeKinds, kind, (v) => ctx.update({ kind: v, edge: undefined })),
      mode === 'local' && ctx.catalog
        ? field(
            '局部命名空间',
            select(
              modelOptions(ctx).filter(([id]) => !id.startsWith('full__')),
              ns,
              (v) => ctx.update({ namespace: v, edge: undefined }),
              '接触面模型'
            )
          )
        : null,
      field(
        '边键（类型与 1 起编号）',
        searchForm('查找', search, () => {
          const k = search.value.trim();
          if (/^(flow|exchange):[1-9]\d*$/.test(k)) ctx.update({ kind: k.split(':')[0], edge: k });
          else toast('使用 flow:编号 或 exchange:编号。', true);
        })
      )
    ),
    { glyph: 'filter' }
  );
  if (issue || kind === 'completion')
    return stack(
      modes,
      three(
        filter,
        empty(
          kind === 'completion' ? '尚无已配准的完井连接' : '未绑定几何网络',
          issue || '需要实际井轨迹、完井时序及独立空间配准。'
        ),
        panel(
          '资料',
          btn('打开井与完井', () => ctx.next('seismic', { tab: 'wells' }))
        )
      )
    );
  const detail = div('stack', loading()),
    bar = div('stack', loading()),
    summary = div('stack'),
    layerBlock = div('stack', text('图层随场景加载。'));
  const graph = sceneView(
    ctx,
    mode === 'local' ? 'contacts' : 'network',
    mode === 'local' ? { model: ns, kind, edge: id, limit: 9600 } : { model: ns },
    {
      onPick: (hit) => {
        if (mode === 'local') checkRecord(ctx, ns, hit, pickBlock);
        else if (hit.primitive === 'lines')
          ctx.update({ edge: String(hit.id), kind: String(hit.id).split(':')[0] });
        else
          fill(ctx, pickBlock, async () =>
            entityDetails(await ctx.science('node', { model: ns, id: hit.id }))
          );
      },
      onReady: (viewer, scene) => layerBlock.replaceChildren(layerControls(viewer, scene)),
    }
  );
  const record = ctx.science(mode === 'local' ? 'contact' : 'edge', { model: ns, id, limit: 24 });
  fill(ctx, detail, async () => {
    const e = await record;
    return stack(entityDetails(e), editButton(ctx, { namespace: ns, edge: e.id || id }));
  });
  fill(ctx, bar, async () => {
    const e = await record;
    const counts = e.face_counts || e.faces;
    const rows = ['IL', 'XL', 'k'].map((ax, i) => ({ axis: ax, count: counts[i] }));
    return stack(
      chart('共享面法向统计', rows, [{ key: 'count', label: '体素面数', color: color.M_v }], {
        x: 'axis',
        category: true,
        bars: true,
        yLabel: '面数',
      }),
      e.items?.length
        ? details(
            '查询到的原始共享面',
            table(
              ['法向', 'A 侧体素', 'B 侧体素'],
              e.items.map((f) => [f.axis, f.src_voxel, f.dst_voxel]),
              { onRow: (i) => checkRecord(ctx, ns, { kind: 'contact_face', id: e.items[i].id }, pickBlock) }
            )
          )
        : null
    );
  });
  fill(ctx, summary, async () => {
    const e = await record;
    const counts = e.face_counts || e.faces || [0, 0, 0];
    return tiles([
      ['当前边键', e.id || id, edgeKinds.find(([k]) => k === kind)?.[1] || kind, 'contacts'],
      ['端点 A → B', `${e.src ?? '—'} → ${e.dst ?? '—'}`, '共享面两端节点', 'units'],
      ['共享面合计', e.face_total ?? counts.reduce((a, b) => a + (Number(b) || 0), 0), 'IL / XL / k 三向累加', 'layers'],
      ['已载入样点', e.items?.length ?? '—', '原始共享面记录', 'pin'],
    ]);
  });
  return stack(
    modes,
    summary,
    workbench(
      stack(filter, panel('显示图层', layerBlock, { glyph: 'layers' })),
      panel(mode === 'local' ? '局部端点与共享界面' : '全区网络 · 空间查询', graph.root, {
        glyph: 'contacts',
        action: badge(id, 'info'),
      }),
      stack(
        panel('拾取记录', pickBlock, { glyph: 'pin' }),
        panel('所选边 · 双侧属性', detail, { glyph: 'info' })
      ),
      panel('几何证据', bar, { glyph: 'chart' })
    )
  );
}
export function model(ctx) {
  if (ctx.model?.scientific_type) return import('./ui-scientific.js').then(m => m.scienceNetwork(ctx, 'model'));
  const o = ctx.options,
    ns = editedNamespace(ctx) || o.namespace || resolvedModel(ctx),
    type = o.type || 'nodes';
  const issue = blocker(ctx);
  const opts = modelOptions(ctx);
  const selectNS = select(
    opts,
    ns,
    (v) => ctx.update({ namespace: v, id: '', kind: '', component: '', adjacent: '', offset: 0 }),
    '网络命名空间'
  );
  if (issue)
    return three(
      panel('模型树', field('范围 / 版本', selectNS)),
      empty('当前版本没有已绑定的空间数据', issue),
      panel('计算检查', stack(taskControl(ctx, { ops: ['graph_inspect'], kind: 'real_index' }), editButton(ctx)))
    );
  const m = ctx.catalog?.models?.find((m) => m.id === ns),
    layers = div('stack', loading()),
    picked = div('stack', text('点击网络中的对象，或选择查询结果。')),
    counts = div('stack'),
    grid = div('stack', loading());
  let view,
    records = [],
    selected = o.id || '',
    offset = o.offset || 0,
    serial = 0;
  const objInput = input(o.id || '', 'text', {
      'aria-label': '对象 ID',
      placeholder: type === 'nodes' ? '节点编号' : 'flow:编号',
    }),
    otherInput = input(type === 'nodes' ? o.component || '' : o.adjacent || '', 'number', {
      step: 1,
      min: type === 'nodes' ? 0 : 1,
      'aria-label': type === 'nodes' ? '分量编号' : '端点编号',
    });
  const kinds = (type === 'nodes' ? unitKinds : edgeKinds).map(([k, l]) => [k, l]);
  const kind = select(
    [['', '全部类型'], ...kinds],
    o.kind || '',
    () => {
      offset = 0;
      search();
    },
    '对象类型筛选'
  );
  async function locateRecord(entity, obj, stamp) {
    const scene = await ctx.science('scene', {
      view: 'network',
      model: ns,
      limit: o.limit || 6000,
      [entity === 'edges' ? 'edge' : 'node']: obj.id,
    });
    if (stamp !== serial || ctx.signal.aborted || !view?.viewer) return;
    const primitive = entity === 'edges' ? 'lines' : 'points';
    const layer = scene.layers.find((l) => l.primitive === primitive && l.kind === obj.kind);
    const i = layer?.ids.findIndex((id) => String(id) === String(obj.id)) ?? -1;
    if (i < 0) {
      if (obj.xyz) view.viewer.setState({ camera: { target: obj.xyz } });
      return;
    }
    const stride = primitive === 'points' ? 3 : 6;
    const xyz = layer.xyz.slice(i * stride, (i + 1) * stride);
    const highlight = {
      name: '所选对象',
      kind: obj.kind,
      primitive,
      namespace: ns,
      xyz,
      ids: [obj.id],
      color: color.face,
      pointSize: 9,
    };
    const target = [0, 1, 2].map((axis) =>
      primitive === 'points' ? xyz[axis] : (xyz[axis] + xyz[axis + 3]) / 2
    );
    if (view.viewer.setScene) {
      view.viewer.setScene({ ...scene, layers: [...scene.layers, highlight] });
      view.scene = scene;
    }
    view.viewer.setState({ camera: { target } });
  }
  async function inspect(entity, id, focus = false) {
    const stamp = ++serial;
    selected = String(id);
    fill(ctx, picked, async () => {
      const obj = await ctx.science(entity === 'edges' ? 'edge' : 'node', { model: ns, id });
      if (stamp !== serial) return null;
      if (focus)
        locateRecord(entity, obj, stamp).catch((err) => {
          if (!ctx.signal.aborted && stamp === serial) toast('定位失败 · ' + err.message, true);
        });
      return stack(
        entityDetails(obj),
        editButton(ctx, { namespace: ns, [entity === 'edges' ? 'edge' : 'node']: obj.id }),
        entity === 'nodes' && (m?.node_source || editedNamespace(ctx))
          ? onExpand('精确体素归属', () => ownershipList(ctx, ns, obj.id))
          : null,
        entity === 'nodes'
          ? btn(
              '筛选该节点的邻边',
              () => ctx.update({ type: 'edges', id: '', adjacent: obj.id, kind: '', offset: 0 }),
              { glyph: 'contacts' }
            )
          : row(
              ...[obj.src, obj.dst].map((n, i) =>
                btn(`查询端点 ${i ? 'B' : 'A'}`, () => inspect('nodes', n, true), { kind: 'mini' })
              )
            )
      );
    });
  }
  function search() {
    o.kind = kind.value;
    o.offset = offset;
    o.id = objInput.value.trim();
    o[type === 'nodes' ? 'component' : 'adjacent'] = otherInput.value.trim();
    fill(ctx, grid, async () => {
      const data = await ctx.science(type, {
        model: ns,
        kind: kind.value,
        id: objInput.value.trim(),
        component: type === 'nodes' ? otherInput.value : undefined,
        node: type === 'edges' ? otherInput.value : undefined,
        offset,
        limit: 12,
      });
      records = data.items || [];
      const heads =
        type === 'nodes'
          ? ['节点', '类型', '体素数', '分量', '邻边']
          : ['边键', '端点 A', '端点 B', '共面数'];
      const rows = records.map((n) =>
        type === 'nodes'
          ? [n.id, n.kind, n.voxel_count, n.component, n.degree]
          : [n.id, n.src, n.dst, n.face_total]
      );
      if (objInput.value && records.length === 1) inspect(type, records[0].id, true);
      return stack(
        table(heads, rows, {
          onRow: (i) => inspect(type, records[i].id, true),
          select: records.findIndex((n) => String(n.id) === selected),
          compact: true,
        }),
        div(
          'pagination',
          btn(
            '上一页',
            () => {
              offset = Math.max(0, offset - 12);
              search();
            },
            { kind: 'mini', disabled: offset === 0 }
          ),
          el(
            'span',
            {},
            `${data.total ? offset + 1 : 0}–${Math.min(data.total, offset + 12)} / ${fmt(data.total)}`
          ),
          btn(
            '下一页',
            () => {
              offset += 12;
              search();
            },
            { kind: 'mini', disabled: offset + 12 >= data.total }
          ),
          btn('导出本页', () => exportCSV('网络查询-' + ns, heads, rows), {
            kind: 'mini',
            disabled: !rows.length,
          })
        )
      );
    });
  }
  view = sceneView(
    ctx,
    'network',
    { model: ns, limit: o.limit || 6000 },
    {
      cls: 'tall',
      onPick: (hit) => inspect(hit.primitive === 'lines' ? 'edges' : 'nodes', hit.id),
      onBox: (hits) =>
        picked.replaceChildren(
          table(
            ['图层', '编号'],
            hits.slice(0, 100).map((h) => [h.layer, h.id]),
            { onRow: (i) => inspect(hits[i].primitive === 'lines' ? 'edges' : 'nodes', hits[i].id) }
          ),
          text(`框中选取 ${fmt(hits.length)} 个对象`),
          btn('导出全部选取', () => exportJSON('框选对象', hits))
        ),
      onReady: (v, s) => {
        layers.replaceChildren(layerControls(v, s));
        counts.replaceChildren(
          kv([
            ['显示 / 完整节点', [s.counts.displayed_points, s.counts.nodes]],
            ['显示 / 完整连接', [s.counts.displayed_lines, s.counts.edges]],
          ])
        );
      },
    }
  );
  search();
  const searchBox = el(
    'form',
    { class: 'filterbar model-query' },
    field('对象编号', objInput),
    field(type === 'nodes' ? '连通分量' : '相邻端点', otherInput),
    kind,
    el('button', { class: 'btn', type: 'submit' }, '筛选'),
    btn('清除', () => {
      objInput.value = '';
      otherInput.value = '';
      kind.value = '';
      offset = 0;
      search();
    })
  );
  searchBox.onsubmit = (e) => {
    e.preventDefault();
    offset = 0;
    search();
  };
  return workbench(
    stack(
      panel(
        '模型树与显示',
        stack(
          field('范围 / 版本', selectNS),
          field(
            '显示图元预算',
            select(
              [1800, 3600, 6000, 12000, 18000].map((n) => [n, fmt(n)]),
              o.limit || 6000,
              (n) => ctx.update({ limit: Number(n) }),
              '显示预算'
            )
          ),
          layers,
          configuration(ctx, 'model', { ...o, namespace: ns, limit: o.limit || 6000 }, [
            'namespace',
            'limit',
          ])
        ),
        { glyph: 'layers' }
      ),
      panel(
        '完整源模型',
        stack(
          !editedNamespace(ctx) && downloadLink(
            ctx,
            '下载完整 VTP',
            '/data/vtp',
            { project_id: ctx.project.id, model: ns, model_version_id: ctx.modelFor('real_index')?.id },
            ns + '.vtp'
          ),
          taskControl(ctx, { ops: ['graph_inspect'], kind: 'real_index', title: '运行拓扑检查' }),
          editButton(ctx)
        ),
        { glyph: 'shield' }
      )
    ),
    panel('三维 NODSIM 网络', view.root, { glyph: 'model' }),
    stack(
      panel('对象属性', picked, { glyph: 'pin' }),
      panel('全图统计', stack(allLegend(), counts), { glyph: 'layers' })
    ),
    panel(
      '完整图对象查询',
      stack(
        tabs(
          [
            ['nodes', '节点'],
            ['edges', '连接'],
          ],
          type,
          (t) => ctx.update({ type: t, kind: '', id: '', component: '', adjacent: '', offset: 0 })
        ),
        searchBox,
        grid
      ),
      { glyph: 'search' }
    )
  );
}
