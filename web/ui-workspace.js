import {
  api,
  div,
  el,
  btn,
  row,
  stack,
  text,
  badge,
  empty,
  note,
  loading,
  fmt,
  kv,
  jsonBox,
  details,
  field,
  select,
  why,
  toast,
  color,
  legend,
  pathID,
  domain,
} from './ui-core.js';
let advertisedRoutes;
export async function offers(path) {
  advertisedRoutes ||= api('/openapi.json')
    .then((doc) => new Set(Object.keys(doc.paths || {})))
    .catch(() => null);
  const routes = await advertisedRoutes;
  return !routes || routes.has(path);
}
export function onExpand(title, load) {
  const host = div('stack');
  const section = details(title, host);
  let loaded = false;
  section.addEventListener('toggle', () => {
    if (section.open && !loaded) {
      loaded = true;
      host.append(load());
    }
  });
  return section;
}
export const rail = (...children) => div('stack rail', children);
const alignedColumn = (content, sidebar = false) =>
  div(sidebar ? 'aligned-column rail' : 'aligned-column', content);
export const three = (left, center, right) =>
  div('layout3 aligned-layout three-column', alignedColumn(left, true), alignedColumn(center), alignedColumn(right, true));
export const two = (left, right) =>
  div('layout2 aligned-layout two-column', alignedColumn(left), alignedColumn(right, true));
export const paired = (left, right) =>
  div('equal aligned-layout paired-columns', alignedColumn(left), alignedColumn(right));
export const workbench = (left, center, right, ...support) =>
  div(
    'workbench-stack',
    div(
      'layout3 workbench',
      el('aside', { class: 'stack rail rail-settings', tabindex: 0, 'aria-label': '场景设置' }, left),
      center,
      el('aside', { class: 'stack rail rail-inspector', tabindex: 0, 'aria-label': '对象与来源' }, right)
    ),
    div('workbench-support', support)
  );
export const source = (value, title = '数据来源') =>
  value == null
    ? null
    : details(title, typeof value === 'object' ? jsonBox(value) : text(String(value), 'muted source'));
export const allLegend = () =>
  legend([
    ['C 洞穴', color.C],
    ['F 输运', color.F],
    ['Mᵥ 孔洞', color.M_v],
    ['主流动', color.flow],
    ['介质交换', color.exchange],
  ]);
export const writable = (ctx) => ctx.project.status !== 'archived';
export const editedNamespace = (ctx) => ['model', 'units', 'contacts'].includes(ctx.key) ? ctx.model?.edit_namespace : undefined;
export const blocker = (ctx, kind = 'real_index') => {
  if (!ctx.catalog && !editedNamespace(ctx)) return ctx.catalogError ? why(ctx.catalogError) : '当前项目没有登记科研数据。';
  const model = ctx.modelFor(kind);
  if (!model) return `项目缺少${domain(kind)}模型。`;
  if (ctx.model && ctx.model.data_kind !== kind)
    return `本页科研资料属于${domain(kind)}。请在顶部选择相应模型版本。`;
  if (
    ctx.model?.data_kind === 'field' ||
    (ctx.model?.data_kind === kind &&
      (ctx.model.parent_id || ctx.model.stage === 'static_candidate') &&
      !ctx.model.result_id && !editedNamespace(ctx))
  )
    return '所选模型版本没有绑定本页结果。请在模型选择器切换到具有已登记成果的版本。';
  if (ctx.scope?.roi && ctx.scope.coordinate_domain !== 'native_index')
    return '当前研究域与来源坐标域尚未配准。';
  if (ctx.scope && model.scope_id && model.scope_id !== ctx.scope.id && !ctx.scope.roi)
    return '当前研究域未关联此模型。请选择与模型一致的研究域。';
  return '';
};
export const input = (value = '', type = 'text', attrs = {}) => el('input', { type, value, ...attrs });
export const textarea = (value = '', attrs = {}) => el('textarea', { ...attrs, value });
export function objectJSON(node) {
  const data = JSON.parse(node.value.trim() || '{}');
  if (!data || typeof data !== 'object' || Array.isArray(data)) throw new Error('参数应为 JSON 对象。');
  return data;
}
export function modal(title, body, submitLabel, onSubmit) {
  const form = el('form', {}),
    dialog = el('dialog', { 'aria-label': title }, form);
  const errors = div('errslot');
  const cancel = btn('取消', () => dialog.close()),
    send = el('button', { class: 'btn primary', type: 'submit' }, submitLabel || '确定');
  form.append(
    div(
      'dialogtop',
      el('h2', {}, title),
      btn('关闭', () => dialog.close(), { kind: 'mini' })
    ),
    div('dialogbody stack', body, errors),
    div('dialogbottom', cancel, send)
  );
  form.onsubmit = async (e) => {
    e.preventDefault();
    if (!form.reportValidity() || send.disabled) return;
    send.disabled = true;
    errors.replaceChildren();
    try {
      await onSubmit();
      if (dialog.open) dialog.close();
    } catch (err) {
      if (err.name !== 'AbortError') errors.replaceChildren(note(why(err), 'warn'));
    } finally {
      send.disabled = false;
    }
  };
  dialog.addEventListener('close', () => dialog.remove(), { once: true });
  document.body.append(dialog);
  dialog.showModal();
  return dialog;
}
export function downloadLink(ctx, label, endpoint, params, name) {
  return el(
    'a',
    { class: 'btn', href: ctx.url(endpoint, params), download: name || '', title: '下载登记文件' },
    label
  );
}
export function savedConfig(ctx, module, settings, extra = {}) {
  const name = input('', 'text', { required: true, maxlength: 120, placeholder: '为此配置命名' });
  return modal(
    '保存配置版本',
    stack(
      field('配置名称', name),
      kv([
        ['当前项目', ctx.project.name],
        ['模型', extra.model_id || ctx.model?.id],
        ['工作台', document.querySelector('h1')?.textContent],
      ]),
      details('配置内容', jsonBox(settings))
    ),
    '保存版本',
    async () => {
      await ctx.write(ctx.projectPath('configs'), {
        name: name.value.trim(),
        module,
        model_id: ctx.model?.id || null,
        scope_id: ctx.scope?.id || null,
        parameters: settings,
        ...extra,
      });
      toast('配置版本已保存');
      await ctx.refresh();
    }
  );
}
export function configuration(ctx, module, options, keys) {
  const configs = ctx.data.configs.filter(
    (c) =>
      c.module === module &&
      c.model_id === (ctx.model?.id || null) &&
      c.scope_id === (ctx.scope?.id || null)
  );
  const current = Object.fromEntries(
    keys.filter((k) => options[k] !== undefined).map((k) => [k, options[k]])
  );
  return row(
    btn(
      '保存视图配置',
      () =>
        savedConfig(ctx, module, current, {
          viewer_states: Object.fromEntries([...ctx.capture].map(([key, get]) => [key, get()])),
        }),
      { glyph: 'save', disabled: !writable(ctx) }
    ),
    configs.length
      ? select(
          [['', '载入已存配置'], ...configs.map((c) => [c.id, c.name])],
          '',
          (id) => {
            const c = configs.find((v) => v.id === id);
            if (c)
              ctx.update({
                ...Object.fromEntries(keys.map((k) => [k, c.parameters?.[k]])),
                _restore: { ...c.viewer_states },
              });
          },
          '载入已存配置'
        )
      : null
  );
}
export function resolvedModel(ctx, implicit = 'full__block16') {
  if (editedNamespace(ctx)) return editedNamespace(ctx);
  const allowed = ctx.catalog?.models || [];
  const custom = ctx.scope?.roi;
  if (custom) {
    const match = allowed.find((m) => m.roi === custom && Number(m.block) === 16);
    return match?.id || implicit;
  }
  return allowed.find((m) => m.id === implicit)?.id || allowed[0]?.id || implicit;
}
export const modelOptions = (ctx) =>
  editedNamespace(ctx) ? [[editedNamespace(ctx), ctx.model.name || editedNamespace(ctx)]] :
  (ctx.catalog?.models || [])
    .filter((m) => !ctx.scope?.roi || m.roi === ctx.scope.roi)
    .map((m) => [m.id, `${m.roi === 'full' ? '全区' : m.roi} · ${m.block}³`]);
export function errorSlot(err) {
  return stack(empty(err.status === 409 ? '当前项目缺少所需资料' : '数据暂不可用', why(err)));
}
export function fill(ctx, container, work) {
  const marker = Symbol();
  container._request = marker;
  Promise.resolve()
    .then(work)
    .then((node) => {
      if (!ctx.signal.aborted && container._request === marker && node) container.replaceChildren(node);
    })
    .catch((err) => {
      if (!ctx.signal.aborted && container._request === marker) container.replaceChildren(errorSlot(err));
    });
}
/** Scene requests stay project-scoped. The renderer is loaded only after a real scene is returned. */
export function sceneView(ctx, view, query = {}, opts = {}) {
  const holder = div(`viewerbox ${opts.cls || ''}`, loading('正在读取三维数据…')),
    meta = div('viewer-meta');
  const group = div('stack scene-group', holder, meta);
  const control = { root: group, viewer: null, scene: null };
  const reason = blocker(ctx);
  if (reason) {
    holder.replaceChildren(empty('暂无三维场景', reason));
    return control;
  }
  const viewKey = JSON.stringify([view, query, opts.second]);
  const key = JSON.stringify([ctx.project.id, ctx.model?.id, ctx.scope?.id, viewKey]);
  const restored = ctx.options._restore?.[viewKey];
  if (restored) delete ctx.options._restore[viewKey];
  async function mount() {
    const read = (q) => ctx.science('scene', q);
    const [scene, second] = await Promise.all([
      read({ view, ...query }),
      opts.second ? read(opts.second) : null,
    ]);
    if (ctx.signal.aborted) return;
    control.scene = scene;
    let paired = second;
    if (
      paired &&
      (!query.roi ||
        scene.domain !== paired.domain ||
        (scene.roi || scene.model?.split('__')[0]) !== (paired.roi || paired.model?.split('__')[0]))
    )
      throw new Error('研究域或坐标不一致，无法同步视图。');
    if (paired) {
      scene.roi ||= query.roi;
      paired.roi ||= query.roi;
    }
    opts.onScene?.(scene, second);
    const n = (scene.layers || []).reduce((sum, l) => sum + (l.ids?.length || 0), 0);
    meta.replaceChildren(
      badge(domain(scene.domain), 'info'),
      el('span', {}, scene.model || scene.view),
      el('span', {}, `载入图元 ${fmt(n)}`),
      source({ source: scene.source, counts: scene.counts, comparison: second?.counts }, '来源与统计')
    );
    if (!n) {
      holder.replaceChildren(empty('视图没有可显示的图元', '可查询源记录或更换筛选条件。'));
      return;
    }
    const { mountViewer } = await import('./ui-viewer-bridge.js');
    if (ctx.signal.aborted) return;
    await new Promise((resolve) => requestAnimationFrame(resolve));
    if (ctx.signal.aborted) return;
    holder.replaceChildren();
    control.viewer = mountViewer(holder, scene, {
      compareScene: paired || undefined,
      state: restored || ctx.state(key) || opts.state,
      onPick: (hit) => {
        if (!ctx.signal.aborted) opts.onPick?.(hit, scene);
      },
      onBoxSelect: (hits) => {
        if (!ctx.signal.aborted) opts.onBox?.(hits, scene);
      },
      onChange: (state) => {
        ctx.saveState(key, state);
        opts.onChange?.(state);
      },
    });
    if (!restored && !ctx.state(key) && ['network', 'seismic', 'dynamic'].includes(view)) {
      const camera = control.viewer.getState()?.camera;
      if (camera?.span) control.viewer.setState({ camera: { span: camera.span * 0.78 } });
    }
    ctx.capture.set(viewKey, () => control.viewer.getState());
    ctx.onDispose(() => control.viewer?.destroy());
    opts.onReady?.(control.viewer, scene);
  }
  mount().catch((err) => {
    if (!ctx.signal.aborted) holder.replaceChildren(empty('三维视窗暂不可用', why(err), 'model'));
  });
  return control;
}
const opNames = {
  graph_inspect: '全区拓扑检查',
  build_network: '静态网络提取',
  simulate: '正演计算',
  history_match: '历史拟合',
  reduce_network: '网络降阶试验',
  parameterize: '物理参数标定',
  optimize: '开发优化',
  refine_connectivity: '连接修正',
  inspect_data: '数据检查',
};
export const operationName = (op) => opNames[op] || op;
export const kindsOf = (cap) =>
  cap.supported_data_kinds || cap.data_kinds || (cap.data_kind ? [cap.data_kind] : []);
export function taskControl(ctx, { ops, kind, title = '提交计算任务', parameters = {} } = {}) {
  const caps = ctx.capabilities.filter(
    (c) => !c.engine_id.startsWith("seismic_nodsim.") && (!ops || ops.includes(c.operation)) && (!kind || kindsOf(c).includes(kind))
  );
  const available = caps.filter(
    (c) => c.availability === 'runnable_verified' && kindsOf(c).some((k) => ctx.modelFor(k))
  );
  const incompatible = ctx.model?.parent_id || ctx.model?.source_job_id;
  const reason = incompatible
    ? '该派生版本的原始输入见任务清单，运行基线试验请先选择基线模型。'
    : !writable(ctx)
      ? '归档项目为只读'
      : ctx.project.dataset === null
        ? '当前项目尚未关联这些引擎所需的资料'
        : !caps.length
          ? '当前引擎注册表未提供此能力'
          : !available.length
            ? caps
                .map((c) => c.reason || c.availability)
                .filter(Boolean)
                .join(' · ') || '缺少匹配的模型或输入资料'
            : '';
  const launch = () => jobDialog(ctx, caps, kind, parameters);
  return stack(
    btn(title, launch, { kind: 'primary full', glyph: 'play', disabled: !!reason, title: reason }),
    reason ? text(reason) : null
  );
}
function jobDialog(ctx, caps, requestedKind, defaults) {
  const runners = caps.filter(
    (c) => c.availability === 'runnable_verified' && kindsOf(c).some((k) => ctx.modelFor(k))
  );
  const capControl = select(
    runners.map((c) => [c.engine_id, `${operationName(c.operation)} · ${c.engine_id}`]),
    runners[0]?.engine_id,
    change,
    '计算引擎'
  );
  const body = div('stack');
  let cap, model, params, config, kind, scenario;
  const labels = {
    roi: '研究域',
    block: '分块边长',
    axis: '边界轴',
    mode: '试验时态',
    exchange_ratio: '交换系数比',
    ensemble_size: '集合成员数',
    iterations: '同化次数',
    seed: '随机种子',
    dt_days: '步长（d）',
  };
  function change() {
    cap = runners.find((c) => c.engine_id === capControl.value);
    if (!cap) return;
    const domains = kindsOf(cap);
    kind =
      requestedKind ||
      domains.find((k) => k === ctx.model?.data_kind) ||
      domains.find((k) => ctx.modelFor(k));
    model = ctx.modelFor(kind);
    const compatible = ctx.data.configs.filter(
      (c) => c.engine_id === cap.engine_id && c.model_id === model?.id
    );
    const fields = cap.parameter_schema?.properties || {};
    const original = Object.fromEntries(
      Object.entries(defaults || {}).filter(([k]) => Object.hasOwn(fields, k))
    );
    params = textarea(JSON.stringify(original, null, 2), {
      rows: 4,
      'aria-label': '引擎参数 JSON',
      spellcheck: 'false',
    });
    config = select(
      [['', '使用当前参数'], ...compatible.map((c) => [c.id, c.name])],
      '',
      (id) => {
        const item = compatible.find((c) => c.id === id);
        params.value = JSON.stringify(item?.parameters || original, null, 2);
      },
      '参数配置版本'
    );
    const structured = div('fieldpair');
    const inputs = [];
    function syncFields() {
      try {
        const p = objectJSON(params);
        inputs.forEach(([key, control]) => (control.value = p[key] ?? fields[key].default ?? ''));
      } catch {
        /* Keep the editable JSON intact. */
      }
    }
    for (const [key, spec] of Object.entries(fields)) {
      if (spec.const != null) continue;
      const val = original[key] ?? spec.default ?? '';
      const control = spec.enum
        ? select(
            spec.enum.map((v) => [v, String(v)]),
            val,
            null,
            labels[key] || key
          )
        : input(val, ['number', 'integer'].includes(spec.type) ? 'number' : 'text', {
            step: spec.type === 'integer' ? 1 : 'any',
            min: spec.minimum,
            max: spec.maximum,
          });
      inputs.push([key, control]);
      control.onchange = () => {
        try {
          const p = objectJSON(params);
          if (control.value === '') delete p[key];
          else p[key] = ['number', 'integer'].includes(spec.type) ? Number(control.value) : control.value;
          params.value = JSON.stringify(p, null, 2);
          config.value = '';
        } catch (err) {
          toast(err.message, true);
        }
      };
      structured.append(field(labels[key] || key, control));
    }
    params.oninput = () => {
      config.value = '';
      syncFields();
    };
    config.addEventListener('change', syncFields);
    function saveParameters() {
      try {
        const p = objectJSON(params);
        savedConfig(ctx, 'engine', p, {
          model_id: model.id,
          operation: cap.operation,
          engine_id: cap.engine_id,
        });
      } catch (err) {
        toast(err.message, true);
      }
    }
    const scenarios = ctx.data.scenarios.filter(
      (s) => s.model_id === model?.id && (!s.data_kind || s.data_kind === kind)
    );
    scenario = select(
      [['', '引擎登记的输入'], ...scenarios.map((s) => [s.id, s.name])],
      '',
      null,
      '任务场景'
    );
    const schemaRows = Object.entries(fields).map(([k, s]) => [
      k,
      s.enum?.join(' / ') ||
        [
          s.type,
          s.minimum != null ? '≥ ' + s.minimum : null,
          s.maximum != null ? '≤ ' + s.maximum : null,
          s.default != null ? '默认 ' + s.default : null,
        ]
          .filter(Boolean)
          .join(' · '),
    ]);
    body.replaceChildren(
      kv([
        ['目标模型', model?.name],
        ['模型 ID', model?.id],
        ['数据种类', domain(kind)],
        ['引擎版本', cap.version || cap.engine_version],
      ]),
      field('已保存的参数', config),
      field('任务场景', scenario),
      structured,
      details('编辑参数 JSON', field('引擎参数（JSON）', params, '空对象使用该引擎的登记默认值。')),
      btn('保存引擎参数', saveParameters, { glyph: 'save', kind: 'mini' }),
      details('可用参数与范围', schemaRows.length ? kv(schemaRows) : text('此引擎未指定可调参数。'))
    );
  }
  change();
  modal('提交计算任务', stack(field('注册引擎', capControl), body), '提交到后台', async () => {
    if (!model || !cap || cap.availability !== 'runnable_verified')
      throw new Error('当前模型与引擎不匹配。');
    if (kind === 'field') {
      const gate = await ctx.get('/models/' + pathID(model.id) + '/gate');
      if (!(gate.field_ready || gate.field_solver_ready)) throw new Error('请选择已登记的工程正演模型。');
    }
    const parameters = objectJSON(params);
    const result = await ctx.write('/jobs', {
      project_id: ctx.project.id,
      model_id: model.id,
      operation: cap.operation,
      engine_id: cap.engine_id,
      data_kind: kind,
      parameters,
      ...(config.value ? { config_id: config.value } : {}),
      ...(scenario.value ? { scenario_id: scenario.value } : {}),
    });
    if (ctx.signal.aborted) return;
    toast('已提交后台任务');
    ctx.next('jobs', { tab: 'list', job: result.job_id || result.id || result.job?.id, status: 'all' });
  });
}
export async function gatePanel(ctx) {
  const m = ctx.modelFor('field') || ctx.modelFor('real_index') || ctx.model;
  if (!m) return empty('尚未选择模型', '登记模型后可读取服务端检查结果。', 'shield');
  const g = await ctx.get('/models/' + pathID(m.id) + '/gate');
  const ready = g.field_ready ?? g.field_solver_ready ?? g.ready;
  return stack(
    badge(ready ? '现场物理就绪' : '现场计算阻塞', ready ? 'good' : 'warn'),
    kv([
      ['模型', m.name],
      ['PV', g.PV],
      ['Tflow / Tex', [g.Tflow, g.Tex]],
      ['WI', g.WI],
    ]),
    ...(g.blockers || []).map((b) => note(b.reason || b.required_input || b.code, 'warn')),
    source(g, '计算记录')
  );
}
export function provenance(ctx, extra = []) {
  return kv([
    ['项目', ctx.project.name],
    ['研究域', ctx.scope?.name],
    ['选定模型', ctx.model?.name],
    ...extra,
  ]);
}
