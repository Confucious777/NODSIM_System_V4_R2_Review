import {
  btn, details, div, el, empty, field, items, jsonBox, kv, note, pathID, row,
  select, stack, status, table, text, why,
} from './ui-core.js';
import { input, textarea, writable } from './ui-workspace.js';
import { blockersView } from './ui-v2-preparation.js';

const actions = [
  ['set_node_status', '设置节点状态'], ['set_edge_status', '设置连接状态'],
  ['close_edge', '关闭连接'], ['restore_edge', '恢复连接'],
  ['add_edge_candidate', '登记候选连接'], ['merge', '合并节点'], ['split', '拆分节点'],
  ['set_parameter', '调整参数'],
];
const modelPath = (ctx, suffix) => `/models/${pathID(ctx.model.id)}/${suffix}`;
const editPath = (id, suffix = '') => `/edit-drafts/${pathID(id)}${suffix ? '/' + suffix : ''}`;

export function editButton(ctx, point) {
  const button = btn(point ? '编辑所选对象' : '编辑模型', () => openModelEditor(ctx, point), {
    glyph: 'plus', disabled: !ctx.model,
  });
  if (!point) button.id = 'v2-edit-model';
  return button;
}

function editForm(source, picked, changed) {
  const operation = select(actions, picked?.edge ? 'set_edge_status' : 'set_node_status', draw, '编辑操作');
  const reason = textarea('', { rows: 2, 'aria-label': '编辑原因' });
  const evidence = textarea('', { rows: 2, 'aria-label': '编辑证据' });
  const body = stack();
  let controls = {};
  function labeled(key, label, node) {
    controls[key] = node;
    node.setAttribute('aria-label', label);
    node.addEventListener('input', changed);
    node.addEventListener('change', changed);
    return field(label, node);
  }
  const number = (value = '') => input(value, 'number', { step: 1 });
  const nodeID = () => labeled('node_id', '节点 ID', number(picked?.node));
  const edgeID = () => labeled('edge_id', '连接 ID', input(picked?.edge));
  function draw() {
    controls = {};
    const op = operation.value;
    const approval = () => labeled('approved', '已核实并批准连接状态变更', el('input', { type: 'checkbox' }));
    const states = (options) => labeled('status', '目标状态', select(options, 'candidate'));
    let fields;
    switch (op) {
      case 'set_node_status':
        fields = [nodeID(), states([['candidate', '候选'], ['active', '启用']])];
        break;
      case 'set_edge_status':
        fields = [edgeID(), states([['candidate', '候选'], ['closed', '关闭'], ['active', '启用']]), approval()];
        break;
      case 'close_edge':
      case 'restore_edge':
        fields = [edgeID(), approval()];
        break;
      case 'add_edge_candidate':
        fields = [labeled('src', '起点节点 ID', number(picked?.node)), labeled('dst', '终点节点 ID', number()),
          labeled('kind', '连接类型', select([['', '按来源确定'], ['flow', '流动'], ['exchange', '交换']], ''))];
        break;
      case 'merge':
        fields = [labeled('node_ids', '待合并节点 ID（逗号分隔）', input(picked?.node))];
        break;
      case 'split':
        fields = [nodeID(), labeled('axis', '拆分轴', select(['IL', 'XL', 'k'], 'k')),
          labeled('index', '拆分索引', number()),
          labeled('groups', '或输入精确归属分组 JSON', textarea('', { rows: 2 }))];
        break;
      case 'set_parameter': {
        const parameter = labeled('parameter', '参数', select(['PV', 'Tflow', 'Tex', 'WI'], picked?.edge ? 'Tflow' : 'PV', syncParameter));
        const n = nodeID(), e = edgeID();
        fields = [parameter, n, e, ...[
          ['value', '参数值'], ['minimum', '允许下限'], ['maximum', '允许上限'],
        ].map(([key, label]) => labeled(key, label, input('', 'number', { step: 'any' }))),
        labeled('unit', '参数单位', input()), labeled('source', '物性资料来源', input())];
        function syncParameter() {
          const param = controls.parameter.value;
          n.style.display = param === 'PV' ? '' : 'none';
          e.style.display = param !== 'PV' ? '' : 'none';
          const unit = (source.parameter_units || source.units || {})[param];
          controls.unit.value = typeof unit === 'string' ? unit : unit?.unit || '';
        }
        syncParameter();
        break;
      }
    }
    body.replaceChildren(...fields);
    changed();
  }
  reason.addEventListener('input', changed);
  evidence.addEventListener('input', changed);
  draw();
  function read() {
    const op = operation.value;
    const value = (key) => controls[key]?.value.trim() || '';
    const numberValue = (key, positiveInteger = false) => {
      const val = value(key);
      const result = Number(val);
      if (!val || !Number.isFinite(result) || (positiveInteger && (!Number.isSafeInteger(result) || result < 1)))
        throw new Error(`请填写有效的${controls[key].getAttribute('aria-label')}。`);
      return result;
    };
    const nonempty = (key) => {
      if (!value(key)) throw new Error(`请填写${controls[key].getAttribute('aria-label')}。`);
      return value(key);
    };
    const common = { op, reason: reason.value.trim(), evidence: evidence.value.trim() };
    if (!common.reason || !common.evidence) throw new Error('请填写编辑原因和证据。');
    if (op === 'set_node_status') return { ...common, node_id: numberValue('node_id', true), status: value('status') };
    if (['set_edge_status', 'close_edge', 'restore_edge'].includes(op)) {
      const approval = controls.approved.checked;
      if (!approval && (op !== 'set_edge_status' || value('status') !== 'candidate'))
        throw new Error('请确认连接状态变更已获批准。');
      return { ...common, edge_id: nonempty('edge_id'), ...(approval ? { approved: true } : {}),
        ...(op === 'set_edge_status' ? { status: value('status') } : {}) };
    }
    if (op === 'add_edge_candidate') return { ...common, src: numberValue('src', true), dst: numberValue('dst', true),
      ...(value('kind') ? { kind: value('kind') } : {}) };
    if (op === 'merge') {
      const ids = value('node_ids').split(/[,，\s]+/).filter(Boolean).map(Number);
      if (ids.length < 2 || new Set(ids).size !== ids.length || ids.some((id) => !Number.isSafeInteger(id) || id < 1))
        throw new Error('请填写至少两个不同的正整数节点 ID。');
      return { ...common, node_ids: ids };
    }
    if (op === 'split') {
      const node_id = numberValue('node_id', true);
      return value('groups') ? { ...common, node_id, groups: JSON.parse(value('groups')) } :
        { ...common, node_id, axis: value('axis'), index: numberValue('index') };
    }
    const param = value('parameter');
    return { ...common, parameter: param, value: numberValue('value'), unit: nonempty('unit'),
      bounds: [numberValue('minimum'), numberValue('maximum')], source: nonempty('source'),
      ...(param === 'PV' ? { node_id: numberValue('node_id', true) } : { edge_id: nonempty('edge_id') }) };
  }
  return { root: stack(field('编辑操作', operation), body, field('编辑原因', reason), field('编辑证据', evidence)), read };
}

export function openModelEditor(ctx, point) {
  if (!ctx.model) return;
  const projectParams = { project_id: ctx.project.id };
  const read = (suffix, params) => ctx.get(modelPath(ctx, suffix), { ...projectParams, ...params });
  const write = (route, body) => ctx.write(route, body, 'POST', projectParams);
  const editor = stack(), result = div('stack'), error = div('errslot');
  result.id = 'v2-edit-preview';
  result.setAttribute('aria-live', 'polite');
  const dialog = el('dialog', { id: 'v2-model-editor', 'aria-label': '模型手工编辑' },
    div('dialogtop', el('h2', {}, '模型手工编辑'), btn('关闭', () => dialog.close(), { kind: 'mini' })),
    div('dialogbody stack', editor, result, error));
  dialog.addEventListener('close', () => dialog.remove(), { once: true });
  document.body.append(dialog);
  dialog.showModal();
  let task = 0, inFlight = false;
  const live = (generation) => dialog.open && !ctx.signal.aborted && generation === task;
  async function run(button, work) {
    if (button.disabled || inFlight) return;
    inFlight = true;
    const generation = ++task;
    button.disabled = true;
    error.replaceChildren();
    try {
      const value = await work();
      return live(generation) ? value : undefined;
    } catch (err) {
      if (live(generation)) error.replaceChildren(note(why(err), 'warn'));
      return undefined;
    } finally {
      inFlight = false;
      if (live(generation)) button.disabled = false;
    }
  }
  const storageKey = `nodsim.edit-draft.${ctx.project.id}.${ctx.model.id}`;
  function storedId(id) {
    try {
      if (id === undefined) return sessionStorage.getItem(storageKey) || '';
      if (id) sessionStorage.setItem(storageKey, id);
      else sessionStorage.removeItem(storageKey);
    } catch { /* The draft can still be opened by ID. */ }
    return '';
  }
  const draftID = input(storedId(), 'text', { 'aria-label': '已有编辑草稿 ID' });
  const actor = input('', 'text', { 'aria-label': '编辑操作者' });
  let source, draft, sourceData, queue = [], preview, form;
  const sourceState = stack(), draftState = stack(), queueView = stack();
  const create = btn('创建编辑草稿', async () => {
    const value = await run(create, () => write(modelPath(ctx, 'edit-drafts'), {
      namespace: source.namespace, base_hash: source.base_hash, ...(actor.value.trim() ? { actor: actor.value.trim() } : {}),
    }));
    if (value) useDraft(value);
  }, { kind: 'primary' });
  const restore = btn('载入编辑草稿', async () => {
    const value = await run(restore, async () => {
      if (!draftID.value.trim()) throw new Error('请填写已有编辑草稿 ID。');
      const saved = await ctx.get(editPath(draftID.value.trim()), projectParams);
      if (saved.base_model_id !== ctx.model.id) throw new Error('此草稿属于其他模型版本。');
      if (saved.status !== 'draft') throw new Error('此草稿状态为 ' + saved.status + '。');
      if (saved.namespace !== source.namespace) {
        const nextSource = await read('edit-source', { namespace: saved.namespace });
        if (dialog.open && !ctx.signal.aborted) { source = nextSource; drawSource(); }
      }
      return saved;
    });
    if (value) useDraft(value);
  });
  const changeNS = select([], '', async () => {
    if (inFlight) { changeNS.value = source.namespace; return; }
    const generation = ++task;
    create.disabled = true;
    restore.disabled = true;
    error.replaceChildren();
    try {
      const next = await read('edit-source', { namespace: changeNS.value });
      if (!live(generation)) return;
      source = next;
      drawSource();
    } catch (err) {
      if (live(generation)) {
        drawSource();
        error.replaceChildren(note(why(err), 'warn'));
      }
    }
  }, '编辑空间命名空间');
  const provenance = details('模型编辑来源与版本映射', stack());
  provenance.addEventListener('toggle', async () => {
    if (!provenance.open || !source) return;
    const host = provenance.lastElementChild;
    const namespace = source.namespace;
    host.replaceChildren(text('正在读取版本来源…'));
    const [history, mapping] = await Promise.allSettled([
      read('edit-history', { namespace }), read('mappings', { namespace, offset: 0, limit: 50 }),
    ]);
    if (!dialog.open || ctx.signal.aborted || namespace !== source.namespace) return;
    host.replaceChildren(
      history.status === 'fulfilled' ? details('版本来源与编辑记录', jsonBox(items(history.value)), true) : note(why(history.reason), 'warn'),
      mapping.status === 'fulfilled' ? details(`粗细与所有权映射 · 前 ${items(mapping.value).length} / ${mapping.value.total} 条`,
        table(['父节点', '子节点', '体素数'], items(mapping.value).map((m) => [m.parent_id, m.child_id, m.voxels])), true) : note(why(mapping.reason), 'warn')
    );
  });
  function drawSource() {
    const namespaces = source.namespaces?.length ? source.namespaces : [source.namespace].filter(Boolean);
    changeNS.replaceChildren(...namespaces.map((ns) => el('option', { value: ns }, ns)));
    changeNS.value = source.namespace || '';
    changeNS.disabled = !!draft || namespaces.length < 2;
    create.disabled = !source.editable || !writable(ctx) || !!draft;
    restore.disabled = !writable(ctx) || !!draft;
    if (provenance.open) provenance.open = false;
    sourceState.replaceChildren(...[kv([
      ['当前父模型', ctx.model.name || ctx.model.id], ['当前工作链最新模型', source.head_model_id],
      ['父模型摘要', source.base_hash], ['所有权坐标', 'IL / XL / k'],
    ]), field('编辑空间命名空间', changeNS), blockersView(source),
    source.head_model_id && source.head_model_id !== ctx.model.id ?
      btn('选择工作链最新版本', () => ctx.pickVersion(source.head_model_id)) : null,
    details('原始范围、计数与单位', jsonBox({
      bounds: source.bounds, counts: source.counts, units: source.parameter_units || source.units,
      parameter_blockers: source.parameter_blockers, source_manifest: source.source_manifest,
    })),
    provenance,
    !draft ? stack(field('编辑操作者', actor), create, field('已有编辑草稿 ID', draftID), restore) : null].filter(Boolean));
  }
  function drawPreview(value) {
    result.replaceChildren(el('h3', {}, '编辑预览'),
      kv([['预览摘要', value.expected_hash], ['基线摘要', value.base_hash]]),
      details('影响对象、体积与邻接变化', jsonBox({ before: value.before, after: value.after }), true),
      details('原值、新值与证据', jsonBox(value.events || [])),
      details('所有权变化与失效成果', jsonBox({ mappings: value.mappings, invalidation: value.invalidation })));
  }
  function useDraft(value) {
    draft = value;
    storedId(draft.id);
    drawSource();
    const queueKey = `${storageKey}.${draft.id}.pending`;
    let lastPreviewHash = value.preview?.expected_hash ?? null;
    const removePendingQueue = () => {
      try { sessionStorage.removeItem(queueKey); } catch { /* Draft preview stays on the server. */ }
    };
    const persistQueue = () => {
      try {
        sessionStorage.setItem(queueKey, JSON.stringify({
          baseHash: draft.base_hash, serverPreview: lastPreviewHash, operations: queue,
        }));
      } catch { /* Preview remains available if browser storage is disabled. */ }
    };
    let pending;
    try { pending = JSON.parse(sessionStorage.getItem(queueKey) || 'null'); } catch { /* Ignore unusable browser state. */ }
    const restored = pending && pending.baseHash === value.base_hash && pending.serverPreview === lastPreviewHash &&
      Array.isArray(pending.operations) && pending.operations.length <= 40;
    if(pending && !restored) removePendingQueue();
    queue = restored ? pending.operations : value.preview?.operations || [];
    preview = null;
    result.replaceChildren();
    const compatible = point && [source.namespace, source.model_id].includes(point.namespace);
    const readOnly = !writable(ctx);
    let running = false;
    const undoStack = [], redoStack = [];
    const remember = () => {undoStack.push(queue.slice()); redoStack.length=0;};
    const move = (from,to) => {
      if (inFlight || running || !from.length) return;
      to.push(queue.slice());
      queue = from.pop();
      invalidate();
      drawQueue();
    };
    const undo = btn('撤销',()=>move(undoStack,redoStack));
    const redo = btn('重做',()=>move(redoStack,undoStack));
    const add = btn('添加操作', () => {
      if (inFlight) return;
      try {
        if (queue.length >= 40) throw new Error('同一个草稿最多包含 40 项操作。');
        const next = form.read();
        remember();
        queue.push(next);
        invalidate();
        drawQueue();
        error.replaceChildren();
      } catch (err) { error.replaceChildren(note(why(err), 'warn')); }
    }, { disabled: readOnly });
    const check = btn('预览编辑', async () => {
      if (inFlight) return;
      running = true;
      const operationSnapshot = queue.slice();
      const next = await run(check, () => write(editPath(draft.id, 'preview'), { operations: operationSnapshot }));
      running = false;
      if (!dialog.open || !next) { drawQueue(); return; }
      lastPreviewHash = next.expected_hash;
      removePendingQueue();
      preview = next;
      commit.disabled = !preview.expected_hash || readOnly;
      drawPreview(next);
      drawQueue();
    }, { glyph: 'eye' });
    const commit = btn('提交模型版本', async () => {
      if (inFlight) return;
      running = true;
      const saved = await run(commit, () => write(editPath(draft.id, 'commit'), { expected_hash: preview.expected_hash }));
      running = false;
      if (saved?.child_model_id) {
        removePendingQueue();
        finish(saved);
      }
    }, { kind: 'primary', disabled: true });
    function invalidate() {
      if (preview) result.replaceChildren(text('操作列表已变更，请重新预览。'));
      preview = null;
      commit.disabled = true;
      persistQueue();
    }
    function drawQueue() {
      check.disabled = readOnly || running || !queue.length;
      undo.disabled = readOnly || running || !undoStack.length;
      redo.disabled = readOnly || running || !redoStack.length;
      queueView.replaceChildren(table(['操作', '原因', '操作列表'], queue.map((op, i) => [
        actions.find(([key]) => key === op.op)?.[1] || op.op, op.reason,
        btn(`移除操作 ${i + 1}`, () => {
          if (running) return;
          remember();
          queue.splice(i, 1);
          invalidate();
          drawQueue();
        }, { kind: 'mini', disabled: readOnly }),
      ]), { compact: true, message: '请添加一项编辑操作后预览' }));
    }
    form = editForm(source, compatible ? point : null, () => {});
    draftState.replaceChildren(...[kv([['草稿 ID', draft.id], ['状态', status(draft.status)]]),
      point && !compatible ? note('所选对象与编辑来源的命名空间不同。请核对编辑来源后输入对象编号。', 'warn') : null,
      form.root, row(add,undo,redo), queueView, row(check, commit, btn('取消编辑草稿', async (event) => {
        const saved = await run(event.currentTarget, () => write(editPath(draft.id, 'cancel'), {}));
        if (saved) {
          removePendingQueue();
          finish(saved);
        }
      }, { disabled: readOnly }))].filter(Boolean));
    drawQueue();
    if (restored) {
      result.replaceChildren(text('已恢复本标签页的操作，请预览后提交。'));
    } else if (value.preview) {
      preview = value.preview;
      commit.disabled = !preview.expected_hash || readOnly;
      drawPreview(preview);
    }
  }
  function finish(saved) {
    storedId('');
    draft = null;
    queue = [];
    preview = null;
    draftState.replaceChildren();
    create.disabled = true;
    restore.disabled = true;
    result.replaceChildren(saved.child_model_id ? stack(
      note('编辑已提交并登记子模型版本。'), kv([['新模型版本', saved.child_model_id]]),
      btn('选择新版本', () => ctx.pickVersion(saved.child_model_id), { kind: 'primary' })
    ) : note('编辑草稿已取消。'));
    ctx.notify(saved.child_model_id ? '模型子版本已登记' : '编辑草稿已取消');
  }
  editor.append(sourceState, draftState);
  sourceState.replaceChildren(text('正在读取编辑来源…'));
  read('edit-source').then(async (value) => {
    if (!dialog.open || ctx.signal.aborted) return;
    sourceData = value;
    const aliases = [point?.namespace, point?.namespace?.replace(/__block16$/, '__baseline')];
    const preferred = aliases.find((namespace) => value.namespaces?.includes(namespace)) || '';
    source = preferred && preferred !== value.namespace ? await read('edit-source', { namespace: preferred }) : value;
    if (dialog.open && !ctx.signal.aborted) drawSource();
  }).catch((err) => {
    if (dialog.open && !ctx.signal.aborted) {
      if (sourceData) { source = sourceData; drawSource(); }
      else sourceState.replaceChildren(empty('当前模型没有可用编辑来源', why(err)));
    }
  });
  return dialog;
}
