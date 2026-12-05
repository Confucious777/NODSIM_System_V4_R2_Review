import {
  badge, btn, details, div, domain, el, empty, field, items, jsonBox, kv, note,
  panel, pathID, row, select, stack, status, table, text, why,
} from './ui-core.js';
import { downloadLink, input, modal, objectJSON, operationName, textarea, writable } from './ui-workspace.js';

const kinds = {
  registration: '资料与配准', static_model: '静态模型', connections: '连接证据',
  reduction: '网络降阶', physics: '物性与初态', simulation: '正演设置',
  assimilation: '历史拟合', scenario: '开发方案', optimization: '方案优选', ai_plugin: 'AI 插件',
};
const pageKinds = {
  overview: Object.keys(kinds), seismic: ['registration'], units: ['static_model'],
  contacts: ['connections'], model: ['static_model', 'connections'], reduction: ['reduction'],
  simulation: ['physics', 'simulation', 'scenario'], history: ['assimilation'],
  dynamic: ['scenario', 'optimization', 'ai_plugin'], jobs: Object.keys(kinds),
};
const pageOperations = {
  seismic: ['inspect_data', 'register_data'], units: ['build_network'],
  contacts: ['refine_connectivity', 'graph_inspect'], model: ['build_network', 'graph_inspect', 'refine_connectivity'],
  reduction: ['reduce_network'], simulation: ['parameterize', 'simulate'], history: ['history_match'],
  dynamic: ['optimize', 'ai_plugin', 'dynamic_analysis', 'simulate'],
};
const pageNotes = {
  overview: '登记项目配置、核对模型与资料依赖，或转到任务页提交和续接工作流。',
  seismic: '登记资料引用、原生索引、坐标变换、掩膜、ROI 和列映射。',
  units: '登记 W / C / F / M 提取配置、适用范围、阈值与输入证据。',
  contacts: '登记端点支持、候选路径、连接类型及证据引用。',
  model: '登记模型相关设置、核对父子版本和来源。手工变更从模型编辑入口提交。',
  reduction: '登记保留节点、目标级别、精度阈值与细图来源。',
  simulation: '登记 PV、T、Tex、WI、PVT、相渗、初态、井控及求解器设置。',
  history: '登记独立观测、井控制度、历史起止时刻、先验边界及集合设置。',
  dynamic: '登记开发方案、比较指标、约束及候选插件设置。',
  jobs: '核对任务使用的配置、模型版本及资料摘要。',
};
const digestPattern = /^[a-f0-9]{64}$/i;
const kindLabel = (kind) => kinds[kind] || kind;
const messageFor = (value) => typeof value === 'string' ? value : value?.reason || value?.message || value?.code;

export function blockersView(gate) {
  if (typeof gate === 'string') return text(gate);
  const list = Array.isArray(gate) ? gate : gate?.blockers || [];
  return stack(
    (gate?.status || gate?.state) && status(gate.status || gate.state),
    gate?.reason && note(gate.reason, 'warn'),
    ...list.map((blocker) => note([messageFor(blocker), blocker?.required_input].filter(Boolean).join(' · ') || JSON.stringify(blocker), 'warn'))
  );
}

export function assetPicker(assets, legend, requiredRoles = [], prefix = '') {
  const roles = new Set(requiredRoles);
  const choices = assets.filter((asset) => asset.id && asset.role && digestPattern.test(asset.sha256 || ''))
    .sort((a, b) => Number(roles.has(b.role)) - Number(roles.has(a.role)));
  const checks = choices.map((asset) => [asset, el('input', { type: 'checkbox', value: asset.id })]);
  const body = checks.length ? el(
    'fieldset', { id: prefix || null }, el('legend', {}, '已登记资产'),
    ...checks.map(([asset, control]) => el('label', { class: 'row', title: asset.sha256 },
      control, el('span', {}, `${asset.name || asset.id} · ${asset.role}`)))
  ) : empty('没有可引用的登记资产', '资产须有用途和 SHA-256。可在项目资料页登记资产。');
  return {
    root: details(legend, body),
    read: () => checks.filter(([, control]) => control.checked)
      .map(([asset]) => ({ asset_id: asset.id, role: asset.role, sha256: asset.sha256 })),
  };
}

function configDialog(ctx, schemas, after) {
  const name = input('', 'text', { required: true, maxlength: 120, 'aria-label': 'V2 配置名称' });
  const kind = select(schemas.map((schema) => [schema.kind, schema.label || kindLabel(schema.kind)]),
    schemas[0].kind, drawSchema, 'V2 配置类型');
  const model = select([['', '不绑定模型'], ...ctx.data.models.map((record) => [record.id, record.name || record.id])],
    ctx.model?.id || '', () => {
      const record = ctx.data.models.find((m) => m.id === model.value);
      if (record?.data_kind) dataKind.value = record.data_kind;
      dataKind.disabled = !!record;
    }, 'V2 配置模型版本');
  const dataKind = select(['real_index', 'synthetic', 'field'].map((value) => [value, domain(value)]),
    ctx.model?.data_kind || 'real_index', null, 'V2 配置数据类型');
  dataKind.disabled = !!model.value;
  const parameters = textarea('{}', { rows: 8, spellcheck: 'false', 'aria-label': 'V2 配置参数 JSON' });
  const meta = stack();
  let picker;
  function drawSchema() {
    const schema = schemas.find((value) => value.kind === kind.value);
    const roles = schema.required_roles || [];
    picker = assetPicker(ctx.data.assets, '配置输入资产', roles, 'v2-config-inputs');
    meta.replaceChildren(
      text('要求的资料用途 · ' + (roles.join('、') || '无必填用途')),
      details('参数 Schema', jsonBox(schema.parameter_schema || {})),
      picker.root
    );
  }
  drawSchema();
  modal('新建 V2 配置', stack(
    field('配置名称', name),
    div('fieldpair', field('配置类型', kind), field('模型版本', model), field('数据类型', dataKind)),
    field('参数 JSON', parameters, '按服务端参数 Schema 填写。保存后可检查输入与计算配置。'), meta
  ), '保存 V2 配置', async () => {
    if (!name.value.trim()) throw new Error('请填写配置名称。');
    const response = await ctx.write(ctx.projectPath('v2-configs'), {
      name: name.value.trim(), kind: kind.value,
      ...(model.value ? { model_id: model.value } : {}), data_kind: dataKind.value,
      parameters: objectJSON(parameters), inputs: picker.read(),
    });
    if (ctx.signal.aborted) return;
    ctx.notify('V2 配置已登记');
    after(response?.item || response?.config || response);
  });
}

function configDetail(ctx, record) {
  const inputs = record.inputs || [];
  return stack(kv([
    ['配置 ID', record.id], ['配置类型', kindLabel(record.kind)],
    ['模型版本', record.model_id], ['数据类型', domain(record.data_kind)],
    ['配置 SHA-256', record.config_hash],
  ]), blockersView(record.gate),
  details('配置参数', jsonBox(record.parameters || {}), true),
  details('配置来源', table(['登记资产', '用途', 'SHA-256'], inputs.map((ref) => {
    const asset = ctx.data.assets.find((current) => current.id === ref.asset_id);
    return [asset ? downloadLink(ctx, asset.name || asset.id, `/assets/${pathID(asset.id)}/download`) : ref.asset_id,
      ref.role, ref.sha256];
  }), { compact: true, message: '该配置没有绑定资产' }), true),
  details('计算记录', jsonBox(record.gate ?? null)));
}

function capabilitiesView(records, operations, baseline = false) {
  const scoped = operations ? records.filter((cap) => operations.includes(cap.operation)) : records;
  const relevant = scoped.length || baseline ? scoped : records;
  return stack(...relevant.map((cap) => details(
    `${operationName(cap.operation)} · ${cap.engine_id} · ${cap.version || '版本待登记'}`, stack(
      row(status(cap.availability), badge((cap.supported_data_kinds || []).map(domain).join(' / ') || '适用资料待登记')),
      cap.description && text(cap.description), cap.reason && note(cap.reason, 'warn'),
      kv([['输入用途', (cap.required_roles || []).join('、') || '无必填用途']]),
      details('参数 Schema', jsonBox(cap.parameter_schema || {}))
    )
  )), !relevant.length && empty('当前模块没有登记的算法'));
}

function sources(ctx) {
  return details('项目资料来源', table(['资产', '用途', '单位', 'SHA-256'], ctx.data.assets.map((asset) => [
    asset.name || asset.id, asset.role, asset.unit || asset.units, asset.sha256,
  ]), { compact: true, message: '当前项目没有登记资产' }));
}

export function preparation(ctx) {
  const allowed = pageKinds[ctx.key];
  const root = details('V2 配置与算法状态', null, !!ctx.options.v2Preparation);
  root.id = 'v2-preparation';
  const configs = stack(), capabilities = stack(), view = stack();
  const actions = row(ctx.key === 'overview' && btn('计算工作流', () => ctx.next('jobs', { tab: 'workflows' }), { glyph: 'jobs' }));
  const openButton = btn('新建 V2 配置', () => configDialog(ctx, schemas, (saved) => refresh(saved?.id)), {
    kind: 'primary', glyph: 'plus', disabled: true,
  });
  const refreshButton = btn('刷新 V2 登记', () => refresh(), { glyph: 'refresh' });
  actions.append(openButton, refreshButton);
  root.append(panel('资料及配置准备', stack(text(pageNotes[ctx.key]), actions, configs, view,
    ctx.key === 'seismic' || ctx.key === 'overview' ? sources(ctx) : null, capabilities), { glyph: 'layers' }));
  let schemas = [], generation = 0, loaded = false, picked = '';
  async function refresh(savedId) {
    const request = ++generation;
    loaded = true;
    if (savedId) picked = savedId;
    configs.replaceChildren(text('正在读取 V2 登记…'));
    openButton.disabled = true;
    refreshButton.disabled = true;
    const [schema, registry, values] = await Promise.allSettled([
      ctx.get('/v2/config-schema'), ctx.get('/v2/capabilities'), ctx.get(ctx.projectPath('v2-configs')),
    ]);
    if (ctx.signal.aborted || request !== generation) return;
    refreshButton.disabled = false;
    schemas = schema.status === 'fulfilled' ? items(schema.value).filter((entry) => allowed.includes(entry.kind)) : [];
    openButton.disabled = !writable(ctx) || !schemas.length;
    const records = values.status === 'fulfilled' ? items(values.value).filter((entry) =>
      allowed.includes(entry.kind) && (!entry.project_id || entry.project_id === ctx.project.id)
    ) : [];
    const modelName = (id) => ctx.data.models.find((model) => model.id === id)?.name || id || '项目级';
    function drawSelection() {
      const selected = records.find((record) => record.id === picked);
      view.replaceChildren(...(selected ? [configDetail(ctx, selected)] : []));
    }
    configs.replaceChildren(...[
      schema.status === 'rejected' ? note('读取 V2 参数 Schema 失败 · ' + why(schema.reason), 'warn') : null,
      values.status === 'rejected' ? note('读取 V2 配置失败 · ' + why(values.reason), 'warn') :
        table(['配置', '类型', '模型版本', '状态'], records.map((entry) => [
          btn(entry.name || entry.id, () => { picked = entry.id; drawSelection(); }, { kind: 'mini' }),
          kindLabel(entry.kind), modelName(entry.model_id), status(entry.gate?.state || entry.gate?.status || 'registered'),
        ]), { compact: true, message: '当前模块暂无已登记 V2 配置' })
    ].filter(Boolean));
    drawSelection();
    capabilities.replaceChildren(
      details('V2 计算配置', stack(
        note('本轮仅开放配置与已有能力的调用。延期的 V2 算法保留接口，启用时间待定。'),
        registry.status === 'fulfilled' ? capabilitiesView(items(registry.value), pageOperations[ctx.key]) :
          note('读取 V2 能力登记失败 · ' + why(registry.reason), 'warn')
      ), true),
      details('V1 基线引擎', capabilitiesView(ctx.capabilities, pageOperations[ctx.key], true))
    );
  }
  root.addEventListener('toggle', () => {
    if (ctx.signal.aborted) return;
    ctx.options.v2Preparation = root.open;
    if (root.open && !loaded) refresh();
  });
  if (root.open) refresh();
  return root;
}
