import { btn, div, el, exportCSV, exportJSON, field, fmt, kv, row, select, stack, table, text } from './ui-core.js';
import { downloadLink, input } from './ui-workspace.js';
import { outputEngines, paint, viewerGroup } from './v3-science.js';
import { readScene } from './viewer-geometry.js';

const metrics = {
  oil_component_sm3: {label: '油组分库存', unit: 'sm³'},
  oil_saturation: {label: '含油饱和度', unit: '1'},
};

function inventoryDomain(data) {
  const {times,step,day,rows,scene,ranges}=data;
  if(!Array.isArray(times)||!times.length||!times.every((value,i)=>Number.isFinite(value)&&(i===0||value>times[i-1]))||
    !Number.isSafeInteger(step)||step<0||step>=times.length||day!==times[step])throw Error('库存成果时间轴不一致。');
  const stock=ranges?.oil_component_sm3;
  const saturation=ranges?.oil_saturation;
  if(!Array.isArray(stock)||stock.length!==2||stock[0]!==0||!Number.isFinite(stock[1])||stock[1]<0||
    !Array.isArray(saturation)||saturation.length!==2||saturation[0]!==0||saturation[1]!==1||
    data.volume_reference!=='surface'||!/^[a-f0-9]{64}$/.test(data.network_sha256))throw Error('库存成果色标、体积基准或网络摘要无效。');
  const domain=readScene(scene);
  const stored=new Set();
  for(const layer of domain.layers) {
    if(layer.primitive!=='points')continue;
    for(const id of layer.ids??[]) {
      if(!Number.isSafeInteger(id))continue;
      if(stored.has(id))throw Error('库存几何包含重复的储集单元编号。');
      stored.add(id);
    }
  }
  const rowIds=new Set();
  const valueIn=(value,low,high)=>value===null||(Number.isFinite(value)&&value>=low&&value<=high);
  if(!domain.domainId||!Array.isArray(rows)||!rows.length||rows.length!==stored.size)throw Error('库存与登记的节点轴不一致。');
  for(const row of rows) {
    if(!row||!stored.has(row.id)||rowIds.has(row.id)||typeof row.medium!=='string'||
      !valueIn(row.pv_m3,0,Infinity)||!valueIn(row.oil_component_sm3,0,stock[1])||
      !valueIn(row.oil_saturation,-1e-6,1+1e-6))throw Error('库存节点编号、油组分库存或饱和度无效。');
    rowIds.add(row.id);
  }
  const complete=rows.every(row=>row.oil_component_sm3!==null);
  const stockTotal=rows.reduce((sum,row)=>sum+(row.oil_component_sm3??0),0);
  const total=data.total_oil_component_sm3;
  if(complete ? !Number.isFinite(total)||Math.abs(stockTotal-total)>1e-12*Math.max(1,stockTotal) : total!==null)
    throw Error('全网库存合计与有效节点不一致。');
}

export async function publishedOilInventory(ctx, fallback) {
  const jobs = ctx.data.jobs.filter(item => item.model_id === ctx.model?.id && item.status === 'succeeded' && outputEngines.has(item.engine_id));
  if (!jobs.length) return fallback;
  const job = jobs.find(item => item.id === ctx.options.oilJob) ?? jobs[0];
  const query = {project_id: ctx.project.id, scientific: 'oil_inventory'};
  if (Number.isSafeInteger(ctx.options.oilStep)) query.step = ctx.options.oilStep;
  const data = await ctx.get(`/jobs/${encodeURIComponent(job.id)}/view`, query);
  if (data.model_id !== ctx.model.id || data.job_id !== job.id || data.scene?.model !== ctx.model.id || data.scene?.source !== job.id)
    throw Error('库存结果与选定模型或任务不一致。');
  inventoryDomain(data);
  const metric = Object.hasOwn(metrics, ctx.options.oilMetric) ? ctx.options.oilMetric : 'oil_component_sm3';
  const {label, unit} = metrics[metric];
  const full = [...data.rows].sort((a, b) => (b[metric] ?? -Infinity) - (a[metric] ?? -Infinity) || a.id-b.id);
  const manual = ctx.options.oilScale?.metric === metric;
  const bound = manual ? ctx.options.oilScale.range : data.ranges[metric];
  const minimum = ctx.options.oilThreshold?.metric === metric ? ctx.options.oilThreshold.minimum : 0;
  const candidates = full.filter(item => item[metric] !== null && item[metric] >= minimum);
  const rows = new Map(data.rows.map(item => [String(item.id), item]));
  const layers = new Map(data.scene.layers.filter(layer => layer.primitive === 'points')
    .flatMap(layer => layer.ids.filter(id => rows.has(String(id))).map(id => [String(id), layer.name])));
  data.scene.legend = {label, unit, min: bound[0], max: bound[1]};
  const objects = Object.fromEntries(data.rows.map(item => [item.id, {oil: item[metric]}]));
  const scene = paint(data.scene, objects, 'oil');
  if (minimum > 0) {
    for (const layer of scene.layers) {
      if (layer.primitive !== 'points' || !layer.colors) continue;
      for (const [index, id] of Array.from(layer.ids).entries()) {
        const node = rows.get(String(id));
        if (node && node[metric] !== null && node[metric] < minimum) layer.colors.splice(index * 3, 3, 0.62, 0.66, 0.7);
      }
    }
  }
  const probe = div('v3-object', text('可从视窗或表格选择储集单元。'));
  const view = viewerGroup(ctx, [{name: label, scene}], {pick: hit => selectNode(hit.id)});
  function selectNode(key) {
    const selected = rows.get(String(key));
    if (!selected) return;
    view.viewers[0]?.selectObject(layers.get(String(selected.id)), selected.id);
    probe.replaceChildren(kv([['所选节点', selected.id], ['介质', selected.medium], ['孔隙体积 (m³)', selected.pv_m3],
      ['油组分库存 (sm³)', selected.oil_component_sm3], ['含油饱和度 (1)', selected.oil_saturation]]));
  }
  const stepBox = input(data.step, 'number', {min: 0, max: data.times.length - 1, step: 1, 'aria-label': '剩余油时间步'});
  const stepSlider = input(data.step, 'range', {min: 0, max: data.times.length - 1, step: 1, 'aria-label': '剩余油时间轴'});
  const updateStep = next => {
    if (Number.isSafeInteger(next) && next >= 0 && next < data.times.length && next !== data.step) ctx.update({oilStep: next});
  };
  const dayValue = el('output', {'aria-live': 'polite'}, `${fmt(data.day)} d`);
  stepSlider.oninput = () => { dayValue.textContent = `${fmt(data.times[stepSlider.valueAsNumber])} d`; };
  stepSlider.onchange = () => updateStep(stepSlider.valueAsNumber);
  stepBox.onchange = () => updateStep(stepBox.valueAsNumber);
  stepBox.onkeydown = event => {
    if (event.key === 'Enter') { event.preventDefault(); updateStep(stepBox.valueAsNumber); }
  };
  const timeline = row(field('发布时刻', stepSlider), dayValue, field('时间步', stepBox),
    btn('起始时刻', () => updateStep(0), {disabled: data.step === 0}),
    btn('最后时刻', () => updateStep(data.times.length - 1), {disabled: data.step === data.times.length - 1}));
  timeline.classList.add('v3-oil-timeline');
  const body = stack(view.body, timeline);
  body.classList.add('v3-oil-inventory');
  body.dataset.step = String(data.step);
  body.dataset.metric = metric;
  body.dataset.colorRange = JSON.stringify(bound);

  const low = input(minimum, 'number', {min: 0, step: 'any', 'aria-label': '剩余油筛选下限'});
  const minColor = input(bound[0], 'number', {min: 0, step: 'any', 'aria-label': '剩余油色标下限'});
  const maxColor = input(bound[1], 'number', {min: 0, step: 'any', 'aria-label': '剩余油色标上限'});
  const applyFilter = btn('应用下限', () => {
    if (low.valueAsNumber >= 0) ctx.update({oilThreshold: {metric, minimum: low.valueAsNumber}});
  });
  const applyScale = btn('应用色标', () => {
    if (minColor.valueAsNumber >= 0 && minColor.valueAsNumber < maxColor.valueAsNumber &&
      (metric !== 'oil_saturation' || maxColor.valueAsNumber <= 1)) {
      ctx.update({oilScale: {metric, range: [minColor.valueAsNumber, maxColor.valueAsNumber]}});
    } else ctx.notify(metric === 'oil_saturation' ? '饱和度色标须在 0 到 1 范围内，上限须大于下限。' : '色标上限须大于下限。', true);
  });
  const source = () => kv([['源任务', data.job_id], ['模型', data.model_id], ['数据类型', data.data_kind],
    ['发布数组', data.array_source], ['网络摘要', data.network_sha256], ['色标依据', manual ? '自定义' : '任务全时间轴']]);
  const resultRows = shown => table(['节点', '介质', `${label} (${unit})`], shown.map(item => [
    btn(String(item.id), () => selectNode(item.id), {kind: 'mini'}), item.medium, item[metric],
  ]));
  const algorithm = '油组分库存取该时间步的孔隙体积与油组分浓度的乘积，按地面标准体积计。含油饱和度读取同一时间步的油相体积分数。';
  return {
    body, status: '已发布时刻库存',
    side: stack(field('计算任务', select(jobs.map(item => [item.id, item.id]), job.id,
      oilJob => ctx.update({oilJob, oilStep: null, oilScale: null, oilThreshold: null}), '剩余油计算任务')),
      field('指标', select(Object.entries(metrics).map(([key, item]) => [key, item.label]), metric,
        oilMetric => ctx.update({oilMetric}), '剩余油指标')),
      row(field(`筛选下限 (${unit})`, low), applyFilter),
      row(field('色标下限', minColor), field('色标上限', maxColor)), row(applyScale,
        btn('自动色标', () => ctx.update({oilScale: null}), {disabled: ctx.options.oilScale?.metric !== metric})),
      probe, source()),
    actions: [...fallback.actions, downloadLink(ctx, '导出成果清单', `/jobs/${job.id}/manifest`),
      btn('导出当前时刻', () => exportJSON('剩余油时刻', {
        job_id: data.job_id, model_id: data.model_id, step: data.step, day: data.day, metric, unit,
        volume_reference: data.volume_reference, array_source: data.array_source, network_sha256: data.network_sha256,
        color_range: bound, color_range_basis: manual?'user':'published_task', filter: {minimum}, rows: candidates,
      })),
      btn('导出剩余油 CSV', () => exportCSV(`剩余油-${data.job_id}-${data.step}-${metric}`,[
        'project_id','model_id','job_id','network_sha256','array_source','step','day','node_id','medium','pv_m3',
        'oil_component_sm3','oil_saturation','selected_metric','unit','minimum','color_min','color_max','volume_reference',
      ],candidates.map(item=>[ctx.project.id,data.model_id,data.job_id,data.network_sha256,data.array_source,data.step,data.day,item.id,item.medium,
        item.pv_m3,item.oil_component_sm3,item.oil_saturation,metric,unit,minimum,bound[0],bound[1],data.volume_reference])),{disabled:!candidates.length})],
    resultTabs: {
      '富集区列表': () => stack(text(`数值下限筛选 · ${candidates.length} / ${full.length} 个储集单元`), resultRows(candidates)),
      '剩余油统计': () => stack(kv([['发布时刻 (d)', data.day], ['油组分库存合计 (sm³)', data.total_oil_component_sm3],
        ['库存有效节点', `${rows.size - full.filter(item=>item.oil_component_sm3===null).length} / ${rows.size}`]]), resultRows(full)),
      '算法说明': () => stack(text(algorithm), source()),
    },
  };
}
