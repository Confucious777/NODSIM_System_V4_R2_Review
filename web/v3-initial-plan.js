import { btn, div, empty, exportJSON, field, kv, row, select, stack, table, text } from './ui-core.js';
import { input, modal, writable } from './ui-workspace.js';
import { dynamicFields, paint, viewerGroup } from './v3-science.js';
import { FORWARD_PLAN_MODULE, forwardPlanControl } from './v3-forward-plans.js';

const variables = [['pressure', '初始压力'], ['water', '含水饱和度'], ['oil', '含油饱和度'], ['gas', '含气饱和度']];
const stateColumns = ['节点', '压力 (MPa)', 'Sw', 'So', 'Sg'];
const stateValues = item => [item.id, item.pressure, item.water, item.oil, item.gas];

function editNode(ctx, plan, data, selected) {
  const initial = plan.parameters.parameters.initial;
  const index = data.rows.findIndex(item => item.id === selected.id);
  const valueAt = source => Array.isArray(source) ? (source.length === 1 ? source[0] : source[index]) : source;
  const name = input('', 'text', {required: true, maxlength: 120, 'aria-label': '初态子方案名称'});
  const pressure = input(valueAt(initial.pressure), 'number', {required: true, min: 0, step: 'any', 'aria-label': '节点初始压力'});
  const water = input(valueAt(initial.sw), 'number', {required: true, min: 0, max: 1, step: 'any', 'aria-label': '节点初始含水饱和度'});
  const gas = input(valueAt(initial.sg), 'number', {required: true, min: 0, max: 1, step: 'any', 'aria-label': '节点初始含气饱和度'});
  modal('编辑节点初态', stack(
    kv([['父方案', plan.name], ['节点', selected.id]]),
    field('子方案名称', name),
    row(field('压力 (MPa)', pressure), field('Sw', water), field('Sg', gas)),
    text('含油饱和度按 1−Sw−Sg 计算。保存时由求解器复核。')
  ), '保存初态子方案', async () => {
    const parameters = structuredClone(plan.parameters);
    const edited = parameters.parameters.initial;
    for (const [key, control] of [['pressure', pressure], ['sw', water], ['sg', gas]]) {
      const scalar = edited[key];
      const values = data.rows.map((_, offset) => Array.isArray(scalar) ? (scalar.length === 1 ? scalar[0] : scalar[offset]) : scalar);
      values[index] = control.valueAsNumber;
      edited[key] = values;
    }
    const child = await ctx.write(ctx.projectPath('configs'), {
      name: name.value.trim(), module: FORWARD_PLAN_MODULE, model_id: ctx.model.id,
      scope_id: plan.scope_id ?? null, parent_id: plan.id, parameters,
    });
    ctx.options.forwardPlanId = child.id;
    ctx.options.initialSelection = {planId: child.id, nodeId: selected.id};
    await ctx.refresh();
  });
}

export async function initialScene(ctx) {
  const {plan, control} = forwardPlanControl(ctx);
  if (!plan) {
    const published = await dynamicFields(ctx, '27');
    return {...published, side: stack(control, published.side)};
  }
  const [variable, label] = variables.find(([key]) => key === ctx.options.initialVariable) ?? variables[0];
  const data = await ctx.get('/s03/initial-state', {
    project_id: ctx.project.id, model_id: ctx.model.id, plan_id: plan.id, field: variable,
  });
  if (data.model_id !== ctx.model.id || data.plan_id !== plan.id || data.plan_sha256 !== plan.plan_sha256) {
    throw Error('初态结果与选定方案不一致。');
  }
  const rows = new Map(data.rows.map(item => [String(item.id), item]));
  const layers = new Map(data.scene.layers.filter(layer => layer.primitive === 'points')
    .flatMap(layer => layer.ids.filter(id => rows.has(String(id))).map(id => [String(id), layer.name])));
  const inspector = div('v3-object', text('选择储集单元查看求解器初态。'));
  let selected;
  const nodeControl = select([['', '选择储集单元'], ...data.rows.map(item => [item.id, `${layers.get(String(item.id))} · ${item.id}`])],
    '', key => selectNode(key), '初态储集单元');
  let editControl;
  if (writable(ctx)) {
    editControl = btn('编辑节点初态', () => editNode(ctx, plan, data, selected), {disabled: true});
  }
  const view = viewerGroup(ctx, [{name: label, scene: paint(data.scene, data.objects, variable)}], {
    ready: () => {
      const prior = ctx.options.initialSelection;
      if (prior?.planId === plan.id) selectNode(prior.nodeId);
    },
    pick: hit => { if (rows.has(String(hit.id))) selectNode(hit.id); },
  });
  function selectNode(key) {
    selected = rows.get(String(key));
    ctx.options.initialSelection = selected ? {planId: plan.id, nodeId: selected.id} : null;
    if (editControl) editControl.disabled = !selected;
    nodeControl.value = selected ? String(selected.id) : '';
    if (!selected) {
      view.viewers.forEach(viewer => viewer.selectObjects([]));
      inspector.replaceChildren(text('选择储集单元查看求解器初态。'));
      return;
    }
    view.viewers[0]?.selectObject(layers.get(String(selected.id)), selected.id);
    inspector.replaceChildren(kv([['所选节点', selected.id], ['初始压力 (MPa)', selected.pressure],
      ['Sw', selected.water], ['So', selected.oil], ['Sg', selected.gas], ['闭合差', selected.closure]]));
  }
  const summary = () => kv([['方案', plan.name], ['方案版本', plan.revision], ['初始化时刻 (d)', data.day],
    ['模型坐标状态', data.coordinate_status], ['重力', data.gravity ? '已启用' : '未启用'],
    ['深度来源状态', data.gravity ? (data.depth_status ?? data.coordinate_status) : '不参与重力计算']]);
  const initial = () => table(stateColumns, data.rows.map(stateValues), {onRow: index => selectNode(data.rows[index].id)});
  const closure = () => stack(kv([['最大绝对闭合差', data.max_closure]]),
    table([...stateColumns, '闭合差'], data.rows.map(item => [...stateValues(item), item.closure]), {
      onRow: index => selectNode(data.rows[index].id),
    }));
  const inventory = () => stack(kv([['水组分合计 (sm³)', data.inventory.total_sm3.water],
    ['油组分合计 (sm³)', data.inventory.total_sm3.oil], ['气组分合计 (sm³)', data.inventory.total_sm3.gas]]),
    table(['节点', '水组分 (sm³)', '油组分 (sm³)', '气组分 (sm³)'], data.inventory.rows.map(item => [item.id, item.water, item.oil, item.gas]), {
      onRow: index => selectNode(data.inventory.rows[index].id),
    }), btn('导出初始存量', () => exportJSON('方案初始存量', {
      plan_id: data.plan_id, model_id: data.model_id, plan_sha256: data.plan_sha256, day: data.day, ...data.inventory,
    })));
  return {
    body: view.body,
    side: stack(control, field('显示变量', select(variables, variable, initialVariable => ctx.update({initialVariable}), '初态显示变量')),
      field('储集单元', nodeControl), summary(), inspector),
    resultTabs: {'初始状态表': initial, '饱和度检查': closure, '存量检查': inventory},
    actions: [editControl, btn('使用此方案计算', () => ctx.next('v3/29', {forwardPlanId: plan.id}))],
    status: '求解器方案初态',
  };
}
