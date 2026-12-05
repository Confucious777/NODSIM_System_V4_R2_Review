import { btn, div, el, empty, field, kv, loading, row, select, stack, table, text, why } from './ui-core.js';
import { input } from './ui-workspace.js';

const referenceLabels = {
  children: '子模型', jobs: '计算任务', configurations: '配置与快照', scenarios: '开发方案', artifacts: '发布成果',
};

function referenceTable(ctx, group, records) {
  const jobLink = id => btn(id, () => ctx.next('v3/44', {job: id}), {kind: 'mini'});
  if (group === 'jobs') {
    return table(['任务', '引擎', '操作', '状态'], records.map(item => [jobLink(item.id), item.engine_id, item.operation, item.status]));
  }
  if (group === 'artifacts') {
    return table(['成果', '任务', '类型', '字节数'], records.map(item => [
      el('a', {class: 'btn mini', href: ctx.url(`/artifacts/${encodeURIComponent(item.id)}/download`, {project_id: ctx.project.id})}, item.id),
      jobLink(item.job_id), item.role, item.size_bytes,
    ]));
  }
  if (group === 'children') {
    return table(['模型版本', '名称', '版本', '登记时间'], records.map(item => [
      btn(item.id, () => ctx.pickVersion(item.id), {kind: 'mini'}), item.name, item.version, item.created_at,
    ]));
  }
  if (group === 'scenarios') {
    return table(['方案 ID', '名称', '版本', '登记时间'], records.map(item => [item.id, item.name, item.version, item.created_at]));
  }
  return table(['配置 ID', '名称', '类型', '登记时间'], records.map(item => [item.id, item.name, item.kind, item.created_at]));
}

export function modelReferenceButton(ctx) {
  if (!ctx.model) return null;
  return btn('查看版本引用', () => {
    const group = select(Object.entries(referenceLabels), 'jobs', () => show(0), '版本引用类型');
    const content = stack();
    const dialog = el('dialog', {class: 'v3-model-references', 'aria-label': '模型版本引用'},
      div('dialogtop', el('h2', {}, '模型版本引用'), btn('关闭', () => dialog.close(), {kind: 'mini'})),
      div('dialogbody stack', field('引用类型', group), content));
    dialog.addEventListener('close', () => dialog.remove(), {once: true});
    document.body.append(dialog);
    dialog.showModal();
    ctx.onDispose(() => { if (dialog.open) dialog.close(); });
    const model = ctx.model.id;
    let revision = 0;
    async function show(offset) {
      const request = ++revision;
      const category = group.value;
      content.replaceChildren(loading('正在读取版本引用…'));
      try {
        const data = await ctx.get(`/models/${encodeURIComponent(model)}/references`, {
          project_id: ctx.project.id, offset, limit: 25,
        });
        if (ctx.signal.aborted || !dialog.open || request !== revision) return;
        if (data.model_id !== model) throw Error('引用记录与当前模型不一致。');
        const {items, total} = data.groups[category];
        const summary = Object.entries(referenceLabels).map(([key, label]) => [label, data.groups[key].total]);
        const paging = row(btn('上一页引用', () => show(Math.max(0, offset - data.limit)), {disabled: offset === 0}),
          text(`${items.length ? offset + 1 : 0}–${offset + items.length} / ${total}`),
          btn('下一页引用', () => show(offset + data.limit), {disabled: offset + data.limit >= total}));
        const task = data.source_job && btn('查看建成任务', () => ctx.next('v3/44', {job: data.source_job.id}));
        content.replaceChildren(kv([['模型', model], ['父版本', data.parent_model_id], ['建成任务', data.source_job?.id], ...summary]),
          task || document.createDocumentFragment(), referenceTable(ctx, category, items), paging);
      } catch (error) {
        if (!ctx.signal.aborted && dialog.open && request === revision) {
          content.replaceChildren(empty('版本引用读取失败', why(error)), btn('重试读取', () => show(offset)));
        }
      }
    }
    show(0);
  });
}

export async function modelMappingPane(ctx) {
  const model = ctx.model;
  if (!model?.edit_namespace) return empty('当前版本没有已登记的拓扑所有权映射');
  const parent = input('', 'number', {min: 1, step: 1, 'aria-label': '映射父节点'});
  const child = input('', 'number', {min: 1, step: 1, 'aria-label': '映射子节点'});
  const results = stack();
  const limit = 25;
  let filters = {};
  let revision = 0;
  async function show(offset) {
    const request = ++revision;
    const applied = filters;
    results.replaceChildren(loading('正在读取体素映射…'));
    try {
      const data = await ctx.get(`/models/${encodeURIComponent(model.id)}/mappings`, {
        project_id: ctx.project.id, namespace: model.edit_namespace, limit, offset, ...applied,
      });
      if (ctx.signal.aborted || request !== revision) return;
      if (data.model_id !== model.id || data.parent_model_id !== model.parent_id) throw Error('映射与当前父子版本不一致。');
      results.replaceChildren(kv([['模型 ID', data.model_id], ['父版本 ID', data.parent_model_id], ['坐标域', data.domain],
        ['版本摘要', data.version_hash], ['映射记录数', data.total]]),
        ...Object.keys(applied).map(key => text(key === 'parent_id' ? '父节点筛选已应用' : '子节点筛选已应用')),
        table(['父节点', '子节点', '重叠体素'], data.items.map(item => [item.parent_id, item.child_id, item.voxels])),
        row(btn('上一页映射', () => show(Math.max(0, offset - limit)), {disabled: !offset}),
          text(`${data.items.length ? offset + 1 : 0}–${offset + data.items.length} / ${data.total}`),
          btn('下一页映射', () => show(offset + limit), {disabled: offset + limit >= data.total})));
    } catch (error) {
      if (!ctx.signal.aborted && request === revision) {
        results.replaceChildren(empty('映射记录读取失败', why(error)), btn('重试读取', () => show(offset)));
      }
    }
  }
  const search = btn('检索映射', () => {
    if (!parent.reportValidity() || !child.reportValidity()) return;
    filters = Object.fromEntries([['parent_id', parent], ['child_id', child]]
      .filter(([, control]) => control.value !== '').map(([key, control]) => [key, control.valueAsNumber]));
    show(0);
  });
  await show(0);
  return stack(row(field('父节点', parent), field('子节点', child), search), results);
}
