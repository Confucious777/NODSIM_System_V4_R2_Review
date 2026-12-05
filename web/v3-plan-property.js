import { btn, div, field, kv, select, stack, table, text } from './ui-core.js';
import { chart } from './ui-plots.js';
import { configurationButton } from './ui-s03.js';
import { forwardPlanControl } from './v3-forward-plans.js';
import { chartSemantic } from './v3-theme.js';

function intervalStatus(actual, domain) {
  return actual[0] >= domain[0] && actual[1] <= domain[1] ? '处于表格范围内' : '超出表格范围';
}

export async function planPropertyScene(ctx, fallback) {
  const {plan, control} = forwardPlanControl(ctx);
  if (!plan) {
    const source = await fallback();
    return {...source, side: stack(control, source.side)};
  }
  const stored = ctx.options.planPropertySelection;
  const previous = stored?.planId === plan.id ? stored : {};
  const data = await ctx.get('/s03/plan-properties', {
    project_id: ctx.project.id, model_id: ctx.model.id, plan_id: plan.id, group: previous.group ?? 0,
  });
  if (data.model_id !== ctx.model.id || data.plan_id !== plan.id || data.plan_sha256 !== plan.plan_sha256) {
    throw Error('物性结果与选定方案不一致。');
  }
  const group = data.groups[data.selected];
  const branch = Number.isSafeInteger(previous.branch) && data.oil[previous.branch] ? previous.branch : 0;
  const oil = data.oil[branch];
  const oilRows = oil.pressure.map((pressure, index) => ({pressure, volume: oil.volume[index], viscosity: oil.viscosity[index]}));
  const convert = rows => rows.map(([saturation, displacing, oil, capillary]) => ({saturation, displacing, oil, capillary}));
  const water = convert(data.relative_permeability.water);
  const gas = convert(data.relative_permeability.gas);
  const pvtSource = data.property_source === 'table' ? '方案输入 PVT 表' : '求解器合成 PVT';
  const relpermSource = data.relative_permeability.source === 'table' ? '方案相渗表' : '方案 Corey 参数曲线';
  const source = {方案: plan.id, 介质: group.medium, 分区: group.region};
  const relPlot = (name, points, phase) => chart(`${name}相对渗透率`, points,
    [{key: 'oil', label: '油相', v3Color: chartSemantic.schemeA},
      {key: 'displacing', label: phase, v3Color: phase === '水相' ? chartSemantic.schemeB : chartSemantic.schemeC}],
    {x: 'saturation', xLabel: phase === '水相' ? 'Sw (1)' : 'Sg (1)', yLabel: '相对渗透率 (1)', small: true,
      source: {...source, 来源: relpermSource}, fromZero: true});
  const oilPlot = (name, key, unit) => chart(name, oilRows, [{key, label: name, v3Color: chartSemantic.schemeA}], {
    x: 'pressure', xLabel: '压力 (MPa)', yLabel: unit, small: true, source: {...source, 来源: pvtSource, Rs: oil.rs},
  });
  const groupControl = select(data.groups.map(item => [item.id, `${item.medium} · ${item.region || '默认'} · ${item.nodes} 节点`]),
    data.selected, value => ctx.update({planPropertySelection: {planId: plan.id, group: Number(value), branch: 0}}), '方案物性分区');
  const branchControl = select(data.oil.map((item, index) => [index, `Rs = ${item.rs} sm³/sm³`]),
    branch, value => ctx.update({planPropertySelection: {planId: plan.id, group: data.selected, branch: Number(value)}}), '油相 PVT 分支');
  const plotGrid = div('v3-plan-property-grid', relPlot('油水', water, '水相'), relPlot('油气', gas, '气相'),
    oilPlot('油相体积系数', 'volume', '地层体积／标准体积'), oilPlot('油相黏度', 'viscosity', 'cP'));
  const rows = () => stack(
    table(['压力 (MPa)', 'Rs (sm³/sm³)', '油相体积系数', '油相黏度 (cP)'], oilRows.map(item => [item.pressure, oil.rs, item.volume, item.viscosity])),
    table(['Sw', 'Krw', 'Kro', '油水毛管压力 (MPa)'], water.map(item => [item.saturation, item.displacing, item.oil, item.capillary])),
    table(['Sg', 'Krg', 'Kro', '油气毛管压力 (MPa)'], gas.map(item => [item.saturation, item.displacing, item.oil, item.capillary])));
  const selectedOilRange = [oil.pressure[0], oil.pressure.at(-1)];
  const waterRange = [water[0].saturation, water.at(-1).saturation];
  const gasRange = [gas[0].saturation, gas.at(-1).saturation];
  const units = () => stack(kv([['初始压力范围 (MPa)', data.initial_pressure_range], ['黏度单位', 'cP'], ['饱和度与相渗单位', '1']]),
    table(['检查对象', '初态范围', '分支或表格范围', '状态'], [
      ['当前油相分支 (MPa)', data.initial_pressure_range, selectedOilRange, intervalStatus(data.initial_pressure_range, selectedOilRange)],
      ['气相 PVT (MPa)', data.initial_pressure_range, data.gas_pressure_range, intervalStatus(data.initial_pressure_range, data.gas_pressure_range)],
      ['Sw', data.initial_water_range, waterRange, intervalStatus(data.initial_water_range, waterRange)],
      ['Sg', data.initial_gas_range, gasRange, intervalStatus(data.initial_gas_range, gasRange)],
    ]), text('范围对照使用当前分区的初始状态。油相行对应选中的 Rs 分支。'));
  const provenance = () => stack(kv([['方案', plan.name], ['模型', data.model_id], ['方案摘要', data.plan_sha256],
    ['PVT 来源', pvtSource], ['相渗来源', relpermSource]]), table(['登记资料', '用途', '摘要'],
      (plan.parameters.input_sources ?? []).map(item => [item.name, item.purpose, item.sha256]), {message: '没有额外登记资料'}));
  return {
    body: plotGrid,
    side: stack(control, field('物性分区', groupControl), field('油相 PVT 分支', branchControl), kv([
      ['当前介质', group.medium], ['节点', group.nodes], ['溶解气', data.disgas ? '启用' : '关闭'], ['挥发油', data.vapoil ? '启用' : '关闭'],
      ['岩石压缩系数 (1/MPa)', data.rock_compressibility], ['PVT 来源', pvtSource], ['相渗来源', relpermSource],
    ])),
    resultTabs: {'物性表': rows, '单位校验': units, '配置记录': provenance},
    actions: [configurationButton(ctx, 'forward', {savePlan: true, parent: plan}),
      btn('查看方案初态', () => ctx.next('v3/27', {forwardPlanId: plan.id}))],
    status: '已核验方案物性',
  };
}
