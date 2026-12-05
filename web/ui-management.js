import {
  api,
  items,
  pathID,
  div,
  el,
  btn,
  row,
  stack,
  text,
  badge,
  status,
  note,
  empty,
  loading,
  panel,
  icon,
  tiles,
  kv,
  table,
  tabs,
  select,
  field,
  fmt,
  domain,
  why,
  toast,
} from './ui-core.js';
import {
  two,
  source,
  sceneView,
  allLegend,
  operationName,
  provenance,
  input,
  textarea,
  objectJSON,
  modal,
  writable,
  downloadLink,
  blocker,
  fill,
} from './ui-workspace.js';

import { engineeringPreview } from './ui-tabular.js';

export function createProject(onDone) {
  const name = input('', 'text', { required: true, maxlength: 120, placeholder: '项目名称' }),
    description = textarea('', { rows: 3, maxlength: 3000 });
  const origin = select(
    [
      ['', '空白项目'],
      ['yingmai', '导入英买基线'],
    ],
    '',
    null,
    '初始资料'
  );
  modal(
    '新建项目',
    stack(
      field('项目名称', name),
      field('初始资料', origin, '导入基线会为新项目登记独立的研究域、模型和只读源资产。'),
      field('项目说明', description)
    ),
    '创建项目',
    async () => {
      const result = await api('/projects', {
        body: {
          name: name.value.trim(),
          description: description.value,
          ...(origin.value ? { import_from: origin.value } : {}),
        },
      });
      toast('项目已创建');
      await onDone(result.id || result.project?.id);
    }
  );
}
function projectEditor(ctx) {
  const name = input(ctx.project.name, 'text', { required: true, maxlength: 120 }),
    desc = textarea(ctx.project.description, { maxlength: 3000 });
  const state = select(
    [
      ['active', '使用中'],
      ['archived', '已归档（只读）'],
    ],
    ctx.project.status,
    null,
    '项目状态'
  );
  modal(
    '项目设置',
    stack(field('项目名称', name), field('项目说明', desc), field('项目状态', state)),
    '保存设置',
    async () => {
      await ctx.write(
        '/projects/' + pathID(ctx.project.id),
        { name: name.value.trim(), description: desc.value, status: state.value },
        'PATCH'
      );
      toast('项目设置已更新');
      await ctx.refresh();
    }
  );
}
export function newScope(ctx, parent, defaults = {}) {
  const name = input(parent?.name || '', 'text', { required: true, maxlength: 120 });
  const type = select(
    [
      ['native_index', '原生索引域'],
      ['geological', '独立地质域'],
    ],
    parent?.coordinate_domain || 'native_index',
    null,
    '坐标域'
  );
  const roi = select(
    [['', '自定义范围'], ...(ctx.catalog?.rois || []).filter((r) => r !== 'full').map((r) => [r, r])],
    defaults.roi ?? parent?.roi ?? '',
    null,
    '关联资料 ROI'
  );
  const bounds = ['IL 下界', 'IL 上界', 'XL 下界', 'XL 上界', 'k 下界', 'k 上界'].map((l, i) => [
    l,
    input((defaults.bounds ?? parent?.bounds)?.flat()?.[i] ?? '', 'number', { step: 1 }),
  ]);
  const crs = input(parent?.crs || ''),
    evidence = textarea(defaults.evidence ?? parent?.evidence ?? '', { rows: 2 });
  modal(
    parent ? '派生研究域' : '登记研究域',
    stack(
      field('研究域名称', name),
      field('坐标域', type),
      field('关联资料 ROI', roi),
      div(
        'fieldpair',
        bounds.map(([l, n]) => field(l, n))
      ),
      field('坐标参考系（已确认时填写）', crs),
      field('地质边界与标定证据', evidence)
    ),
    '保存研究域版本',
    async () => {
      const b = bounds.map(([, n]) => (n.value === '' ? null : Number(n.value)));
      if (b.some((x) => x != null) && (b.some((x) => x == null) || [0, 2, 4].some((i) => b[i] > b[i + 1])))
        throw new Error('请填写三轴完整且有序的索引范围。');
      if (type.value === 'geological' && !evidence.value.trim())
        throw new Error('请登记独立地质边界的证据。');
      await ctx.write(ctx.projectPath('scopes'), {
        name: name.value.trim(),
        parent_id: parent?.id || null,
        coordinate_domain: type.value,
        roi: roi.value || null,
        bounds:
          b[0] == null
            ? null
            : [
                [b[0], b[1]],
                [b[2], b[3]],
                [b[4], b[5]],
              ],
        crs: crs.value || null,
        evidence: evidence.value,
      });
      toast('研究域版本已登记');
      await ctx.refresh();
    }
  );
}
function newModel(ctx) {
  const name = input('', 'text', { required: true, maxlength: 120, placeholder: '模型版本名称' });
  const parent = select(
    [['', '建立独立版本'], ...ctx.data.models.map((m) => [m.id, m.name])],
    ctx.model?.id || '',
    (id) => {
      const m = ctx.data.models.find((x) => x.id === id);
      if (m) kind.value = m.data_kind;
    },
    '父模型'
  );
  const kind = select(
    [
      ['real_index', '真实索引域'],
      ['synthetic', '合成验证'],
      ['field', '现场资料'],
    ],
    ctx.model?.data_kind || 'real_index',
    null,
    '数据种类'
  );
  modal(
    '登记模型版本',
    stack(
      field('版本名称', name),
      field('父模型', parent),
      field('数据种类', kind),
      note('每次保存生成独立版本。已有计算成果可从任务清单追溯。')
    ),
    '创建版本',
    async () => {
      await ctx.write(ctx.projectPath('models'), {
        name: name.value.trim(),
        parent_id: parent.value || null,
        data_kind: kind.value,
        scope_id: ctx.scope?.id || null,
      });
      toast('模型版本已登记');
      await ctx.refresh();
    }
  );
}
export function newScenario(ctx, kind = 'real_index') {
  const model = ctx.modelFor(kind) || ctx.model;
  const name = input('', 'text', { required: true, maxlength: 120 });
  const parameters = textarea('{}', { rows: 5 }),
    objective = input(''),
    constraints = input('');
  modal(
    '新建方案版本',
    stack(
      field('方案名称', name),
      kv([
        ['目标模型', model?.name],
        ['数据种类', domain(model?.data_kind)],
      ]),
      field('方案目标', objective),
      field('约束条件', constraints),
      field('设置（JSON）', parameters)
    ),
    '保存方案',
    async () => {
      await ctx.write(ctx.projectPath('scenarios'), {
        name: name.value.trim(),
        model_id: model?.id || null,
        data_kind: model?.data_kind || kind,
        scope_id: ctx.scope?.id || null,
        objective: objective.value,
        constraints: constraints.value,
        parameters: objectJSON(parameters),
      });
      toast('方案版本已保存');
      await ctx.refresh();
    }
  );
}
export const roleNames = {
  trajectory: '井轨迹',
  completion: '完井',
  production: '生产动态',
  observation: '观测',
  injection: '注入',
  pvt: 'PVT',
  relperm: '相对渗透率',
  registration: '井震配准',
  schedule: '井控',
  initial_state: '初始状态',
  reference_bundle: '来源档案',
  roi24: '局部提取输入',
};
export async function assetForm(ctx, initialRole) {
  try {
    const templates = items(await ctx.get('/engineering/templates'));
    if (ctx.signal.aborted) return;
    if (!templates.length) throw new Error('服务未登记工程表格式。');
    const name = input('', 'text', { required: true, maxlength: 120, placeholder: '工程表.csv' }),
      data = textarea('', { rows: 7, required: true, spellcheck: 'false' }),
      upload = input('', 'file', { accept: '.csv,text/csv' });
    const roles = select(
      templates.map((t) => [t.role, roleNames[t.role] || t.role]),
      templates.find((t) => t.role === initialRole)?.role || templates[0].role,
      change,
      '资料用途'
    );
    const tip = div('stack'),
      units = select([], null, null, '导入单位');
    function change() {
      const t = templates.find((x) => x.role === roles.value);
      units.replaceChildren(...t.units.map((u) => el('option', { value: u }, u)));
      units.disabled = false;
      data.placeholder = t.columns.join(',');
      tip.replaceChildren(
        note('必需表头　' + t.columns.join(', ')),
        downloadLink(ctx, '下载空白表头', '/engineering/templates/' + pathID(t.role), null, t.role + '.csv')
      );
    }
    change();
    upload.onchange = async () => {
      const file = upload.files[0];
      if (!file) return;
      if (file.size > 4 * 1024 ** 2) {
        upload.value = '';
        toast('CSV 上限为 4 MiB', true);
        return;
      }
      try {
        data.value = new TextDecoder('utf-8', { fatal: true }).decode(await file.arrayBuffer());
        name.value = file.name;
      } catch {
        toast('请使用 UTF-8 编码的 CSV 文件', true);
      }
    };
    modal(
      '导入工程 CSV',
      stack(
        div('fieldpair', field('资料用途', roles), field('原始单位', units)),
        tip,
        field('选择本地 UTF-8 CSV（最多 4 MiB）', upload),
        field('资产名称（含 .csv）', name),
        field('CSV 内容', data)
      ),
      '校验并导入',
      async () => {
        if (!/\.csv$/i.test(name.value.trim()) || !data.value.trim())
          throw new Error('请填写 .csv 文件名和数据行。');
        if (new Blob([data.value]).size > 4 * 1024 ** 2) throw new Error('文本超过 4 MiB 上限。');
        await ctx.write(ctx.projectPath('assets'), {
          name: name.value.trim(),
          role: roles.value,
          unit: units.value,
          content: data.value,
        });
        toast('已校验并登记工程表');
        await ctx.refresh();
      }
    );
  } catch (err) {
    if (!ctx.signal.aborted) toast(why(err), true);
  }
}
export function assetBrowser(ctx, roleGroup) {
  const list = ctx.data.assets.filter((a) => !roleGroup || roleGroup.includes(a.role));
  const chosen = div('stack', empty('选择资产以查看来源和质控记录'));
  const preview = div('stack');
  const filter = input('', 'search', { placeholder: '按名称、用途或摘要筛选', 'aria-label': '筛选资产' }),
    grid = div('stack');
  function inspect(a) {
    preview._request = Symbol();
    preview.replaceChildren();
    if (a.format === 'csv' && a.storage === 'workspace') {
      preview.replaceChildren(loading('正在读取已登记的工程表…'));
      fill(ctx, preview, () => engineeringPreview(ctx, a));
    }
    const qc = div('stack');
    chosen.replaceChildren(
      kv([
        ['名称', a.name],
        ['用途', roleNames[a.role] || a.role],
        ['数据种类', domain(a.data_kind)],
        ['原始单位', a.unit],
        ['字节数', a.size_bytes],
        ['相对来源', a.source_ref],
        ['SHA-256', a.sha256],
      ]),
      a.qc ? source(a.qc, '导入质控记录') : text('原始档案按登记摘要核验。'),
      row(
        downloadLink(ctx, '下载原件', '/assets/' + pathID(a.id) + '/download', null, a.name),
        btn(
          '核验原件',
          () =>
            fill(ctx, qc, async () => {
              const v = await ctx.write('/assets/' + pathID(a.id) + '/validate', {});
              return stack(badge(v.valid ? '摘要一致' : '摘要不符', v.valid ? 'good' : 'warn'), source(v));
            }),
          { glyph: 'shield' }
        )
      ),
      qc
    );
  }
  function draw() {
    const q = filter.value.trim().toLowerCase();
    const found = list.filter((a) => [a.name, a.role, a.sha256].join(' ').toLowerCase().includes(q));
    if (!found.length) {
      chosen.replaceChildren(empty('尚无匹配资产'));
      preview._request = Symbol();
      preview.replaceChildren();
    } else inspect(found[0]);
    grid.replaceChildren(
      table(
        ['数据资产', '用途', '格式', '单位'],
        found.map((a) => [a.name, roleNames[a.role] || a.role, a.format, a.unit]),
        { onRow: (i) => inspect(found[i]), message: '没有符合条件的资产' }
      )
    );
  }
  filter.oninput = draw;
  draw();
  return two(
    panel(
      '登记资产',
      stack(
        div(
          'filterbar asset-filter',
          filter,
          btn('导入工程表', () => assetForm(ctx, roleGroup?.[0]), {
            kind: 'primary',
            glyph: 'plus',
            disabled: !writable(ctx),
          })
        ),
        grid,
        preview
      ),
      { glyph: 'folder' }
    ),
    panel('来源与质控', chosen, { glyph: 'shield' })
  );
}
function scopePage(ctx) {
  const scopes = ctx.data.scopes;
  const scope = ctx.scope;
  return two(
    panel(
      '项目研究域',
      stack(
        btn('登记研究域', () => newScope(ctx), { glyph: 'plus', disabled: !writable(ctx) }),
        table(
          ['名称', '坐标域', '资料 ROI'],
          scopes.map((s) => [s.name, domain(s.coordinate_domain), s.roi]),
          {
            onRow: (i) => ctx.selectScope(scopes[i].id),
            select: scopes.findIndex((s) => s.id === scope?.id),
          }
        )
      ),
      { glyph: 'pin' }
    ),
    panel(
      '域边界与证据',
      scope
        ? stack(
            kv([
              ['研究域', scope.name],
              ['资料 ROI', scope.roi],
              ['索引范围', scope.bounds],
              ['坐标参考系', scope.crs],
              ['证据', scope.evidence],
            ]),
            btn('派生新版本', () => newScope(ctx, scope), { disabled: !writable(ctx) }),
            source(scope)
          )
        : empty('未登记研究域')
    )
  );
}
function versions(ctx) {
  const models = ctx.data.models,
    chosen = ctx.model;
  const other = select(
    models.filter((m) => m.id !== chosen?.id).map((m) => [m.id, m.name]),
    null,
    compare,
    '比较版本'
  );
  const diff = div('stack');
  function compare() {
    const b = models.find((m) => m.id === other.value);
    diff.replaceChildren(
      b && chosen
        ? table(
            ['字段', '选定版本', '对照版本'],
            ['name', 'data_kind', 'stage', 'version', 'parent_id', 'scope_id', 'source_job_id']
              .filter((k) => chosen[k] !== b[k])
              .map((k) => [k, chosen[k], b[k]]),
            { message: '显示字段一致' }
          )
        : text('至少需要两个版本才能比较。')
    );
  }
  compare();
  return two(
    panel(
      '不可变模型版本',
      stack(
        row(btn('登记 / 派生版本', () => newModel(ctx), { glyph: 'plus', disabled: !writable(ctx) })),
        table(
          ['名称', '版本', '数据种类', '父版本'],
          models.map((m) => [m.name, m.version, domain(m.data_kind), m.parent_id]),
          {
            onRow: (i) => ctx.selectModel(models[i].id),
            select: models.findIndex((m) => m.id === chosen?.id),
          }
        ),
        source(chosen, '所选版本登记记录')
      ),
      { glyph: 'layers' }
    ),
    panel('版本差异', stack(field('与选定版本对照', other), diff))
  );
}
export async function overview(ctx) {
  const tab = ctx.options.tab || 'board';
  const menu = tabs(
    [
      ['board', '项目总览'],
      ['scopes', '研究域'],
      ['versions', '模型版本'],
      ['assets', '数据资产'],
    ],
    tab,
    (v) => ctx.update({ tab: v })
  );
  if (tab === 'scopes') return stack(menu, scopePage(ctx));
  if (tab === 'versions') return stack(menu, versions(ctx));
  if (tab === 'assets') return stack(menu, assetBrowser(ctx));
  if (!ctx.project.dataset && !ctx.model) {
    const {importButton} = await import('./ui-rc.js');
    return stack(menu,panel('新区块建模',importButton(ctx)));
  }
  if (ctx.model?.scientific_type) {
    const {scienceSummary} = await import('./ui-scientific.js');
    return stack(menu, panel(ctx.model.name, stack(scienceSummary(ctx.model),
      btn('打开三维模型工作台', () => ctx.go('model'), {glyph:'model'}))));
  }
  const reason = blocker(ctx);
  const namespace = ctx.scope?.roi ? ctx.scope.roi + '__block16' : 'full__block16';
  const full = ctx.catalog?.models?.find((m) => m.id === namespace);
  const counts = reason ? {} : full?.counts || ctx.catalog?.counts || {};
  const gated = ctx.catalog?.gate?.field_solver_ready;
  const summary = tiles([
    ['储层单元', counts.nodes, '完整源模型 · 节点', 'units'],
    ['候选连接', counts.edges, '主流动 / 介质交换', 'contacts'],
    [
      '孤立节点',
      counts.isolated,
      counts.nodes && counts.isolated != null
        ? `占全部节点 ${fmt((100 * counts.isolated) / counts.nodes, 4)}%`
        : '按完整图统计',
      'model',
    ],
    [
      '现场物理模型',
      gated == null ? '待核实' : gated ? '已就绪' : '未就绪',
      '工程计算条件',
      'shield',
      'warn',
    ],
  ]);
  const pick = div('viewer-meta');
  const viewer = sceneView(
    ctx,
    'network',
    { model: namespace },
    {
      cls: 'tall',
      onPick: (hit) => {
        pick.replaceChildren(
          badge('已选对象', 'info'),
          el('span', {}, `${hit.namespace} · ${hit.id}`),
          btn(
            '打开对象查询',
            () =>
              ctx.next('model', {
                namespace,
                type: hit.primitive === 'lines' ? 'edges' : 'nodes',
                id: String(hit.id),
              }),
            { kind: 'mini' }
          )
        );
      },
    }
  );
  const caps = ctx.capabilities;
  const matrix = table(
    ['注册能力', '数据种类', '状态'],
    caps.map((c) => [
      operationName(c.operation),
      domain(c.supported_data_kinds?.[0]),
      status(c.availability),
    ]),
    {
      compact: true,
      onRow: (i) =>
        modal(
          '引擎登记记录',
          stack(
            kv([
              ['引擎', caps[i].engine_id],
              ['版本', caps[i].version],
              ['说明', caps[i].description],
              ['状态原因', caps[i].reason],
            ]),
            source(caps[i])
          ),
          '关闭',
          () => {}
        ),
    }
  );
  const latest = ctx.data.jobs.slice(0, 5);
  const projectStatus = badge(status(ctx.project.status), ctx.project.status === 'active' ? 'good' : 'muted');
  const projectSummary = div(
    'project-facts',
    el('div', {}, el('small', {}, '项目'), el('strong', {}, ctx.project.name)),
    el('div', {}, el('small', {}, '研究域'), el('strong', {}, ctx.scope?.name || '全区研究域')),
    el('div', {}, el('small', {}, '模型版本'), el('strong', {}, `${ctx.data.models.length} 个已登记版本`)),
    el('div', {}, el('small', {}, '数据资产'), el('strong', {}, `${ctx.data.assets.length} 项可追溯资产`))
  );
  const projectActions = row(
    btn('项目设置', () => projectEditor(ctx), { kind: 'primary', glyph: 'file' }),
    downloadLink(ctx, '导出项目 ZIP', ctx.projectPath('export'), null, ctx.project.name + '.zip')
  );
  const readiness = div(
    'readiness-block',
    div(
      'readiness-title',
      el('strong', {}, gated ? '现场物理资料已就绪' : '现场物理资料待完善'),
      badge(gated ? '已就绪' : '计算状态', gated ? 'good' : 'warn')
    ),
    text(gated ? '当前模型有可运行的工程正演。' : '选择「英买 30 天工程正演」可提交计算。')
  );
  return div(
    'stack page-overview',
    menu,
    summary,
    two(
      panel((ctx.scope?.roi || '全区') + '候选网络 · 三维预览', stack(viewer.root, allLegend(), pick), {
        glyph: 'model',
        cls: 'overview-viewer-panel',
        action: btn('进入工作台', () => ctx.next('model'), { kind: 'mini', glyph: 'arrow' }),
      }),
      stack(
        panel('当前项目', stack(projectSummary, provenance(ctx), readiness, projectActions), {
          glyph: 'folder',
          cls: 'current-project-panel',
          action: projectStatus,
        }),
        panel('运行概览', div('overview-task-summary', icon('clock', 24), el('div', {}, el('strong', {}, `${ctx.data.jobs.length} 个已登记任务`), text(latest.length ? '可查看最近任务及其运行来源。' : '尚未提交计算任务，可从正演或拟合页面发起。')), btn('查看任务', () => ctx.go('jobs'), { kind: 'mini', glyph: 'arrow' })), { glyph: 'clock', cls: 'overview-activity-panel' })
      )
    ),
    div(
      'overview-secondary',
      panel('算法能力与就绪状态', stack(text('按数据种类核对引擎状态；资料阻塞与接口预留不作为可运行能力。'), matrix), {
        glyph: 'shield',
        cls: 'capability-panel',
      }),
      panel(
        '最近任务',
        table(
          ['任务', '引擎', '状态', '提交时间'],
          latest.map((j) => [operationName(j.operation), j.engine_id, status(j.status), j.created_at]),
          {
            onRow: (i) => ctx.next('jobs', { tab: 'list', job: latest[i].id }),
            message: '项目尚未提交计算任务',
          }
        ),
        { glyph: 'clock', action: btn('全部任务', () => ctx.go('jobs'), { kind: 'mini' }) }
      )
    )
  );
}

export function importProject(onDone) {
  const picker = input('', 'file', { accept: '.zip,application/zip', required: true });
  const dialog = modal(
    '导入项目 ZIP',
    stack(field('选择已导出的项目包', picker), text('导入会生成独立项目。保持此窗口打开可自动进入新项目。')),
    '导入并打开',
    async () => {
      const file = picker.files[0];
      if (!file || !file.name.toLowerCase().endsWith('.zip')) throw new Error('请选择项目 ZIP 文件。');
      if (file.size > 64 * 1024 ** 2) throw new Error('项目包超过当前导入接口的 64 MiB 上限。');
      const response = await fetch('/api/v1/projects/import', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/zip', Accept: 'application/json' },
        body: file,
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok)
        throw Object.assign(new Error(result.message || `导入失败（HTTP ${response.status}）`), {
          payload: result,
        });
      const id = result.id || result.project?.id;
      if (!id) throw new Error('服务未返回新项目编号。');
      const opened = dialog.open && await onDone(id, () => dialog.open);
      toast(opened ? '项目包已导入' : '项目包已导入，可刷新项目列表后打开。');
    }
  );
}
