import { btn, div, empty, field, fmt, jsonBox, kv, loading, panel, row, select, stack, table, text, details, pathID, why } from './ui-core.js';
import { chart } from './ui-plots.js';
import {configurationButton, editControl} from './ui-s03.js';
import {reviewDownload} from './ui-field-review.js';
import {fitMatrix, ensembleMatrix} from './ui-history-plots.js';
import { downloadLink, workbench } from './ui-workspace.js';
import { mountViewer } from './ui-viewer-bridge.js';

const phases = [['water', '水', '#377EB8'], ['oil', '油', '#198C76'], ['gas', '气', '#C47722']];
const lines = phases.map(([key, label, color]) => ({key, label, color}));
const baseQuery = ctx => ({project_id: ctx.project.id});
const scientificPath = ctx => `/models/${pathID(ctx.model.id)}/scientific`;
const viewPath = id => `/jobs/${pathID(id)}/view`;
const scopeText = '名义米制井震坐标，现场配准待核验。';

export function scienceSummary(model) {
  const counts = model.counts || {};
  return kv([['储层节点', counts.nodes], ['井', counts.wells], ['完井连接', counts.completions],
    ['主流动连接', counts.flow], ['介质交换连接', counts.exchange], ['坐标类型', model.coordinate_domain],
    ['坐标状态', model.coordinate_status], ['参数状态', model.parameter_status], ['算法版本', model.algorithm_version],
    ['来源', model.source_job_id || (model.scientific_type === 's04_field_prior' ? '已登记的英买井震和工程资料' : 'D01 冻结合成先验')], ['上游模型', model.parent_id],
    ['计算条件', model.engineering_forward ? '可运行工程正演' : model.scientific_type === 's04_field_prior' ? '初态映射版本' : model.sample_id ? '已审核合成算例可提交' : '已登记的静态网络']]);
}

function sceneHost(ctx, scene, onPick) {
  const host = div('viewerbox tall');
  let viewer;
  requestAnimationFrame(() => { if (!ctx.signal.aborted) viewer = mountViewer(host, scene, {onPick}); });
  ctx.onDispose(() => viewer?.destroy());
  return {host, update: scene => viewer?.setScene(scene)};
}

function objectDetail(key, data) {
  if (!data) return empty('请选择科学对象', '点击图元或选择查询列表中的编号。');
  const rows = [['对象编号', key], ...[['PV (m³)', 'pv'], ['Tflow', 'Tflow'], ['Tex', 'Tex'], ['WI', 'WI'],
    ['端点 A', 'a'], ['端点 B', 'b'], ['井名', 'well'], ['宿主节点', 'node'], ['来源几何块', 'geometry_patch'],
    ['油水气相量（地面体积/天）', 'phase_rate_sm3_d'], ['井底压力 (MPa)', 'bhp_mpa']]
    .filter(([, prop]) => data[prop] != null).map(([label, prop]) => [label, typeof data[prop] === 'object' ? JSON.stringify(data[prop]) : data[prop]])];
  return stack(kv(rows), details('原始对象记录', jsonBox(data), true));
}

export async function scienceNetwork(ctx, detailMode = 'model') {
  const data = await ctx.get(scientificPath(ctx), baseQuery(ctx));
  const detail = div('stack', objectDetail());
  let serial = 0, selectedId;
  async function pick(id) {
    selectedId = id;
    const revision = ++serial;
    try {
      const answer = await ctx.get(scientificPath(ctx), {...baseQuery(ctx), id});
      if (!ctx.signal.aborted && revision === serial) detail.replaceChildren(objectDetail(id, answer.object));
    } catch (error) { if (!ctx.signal.aborted && revision === serial) detail.replaceChildren(text(why(error))); }
  }
  let entries = Object.entries(data.objects).filter(([id]) => !id.startsWith('轨迹:'));
  if (detailMode === 'contacts') entries = entries.filter(([, value]) => value.a != null || value.WI != null);
  if (detailMode === 'units') entries = entries.filter(([, value]) => typeof value.id === 'number');
  const picker = select([['', '请选择对象'], ...entries.map(([id, n]) => [id, `${id} · ${n.role || n.type || n.well || ''}`])],
    '', value => value && pick(value), '科学对象编号');
  const view = sceneHost(ctx, data.scene, hit => { picker.value = hit.id; pick(hit.id); });
  const binds = ctx.model.artifact_bindings || {};
  const forward = ctx.data.models.find(m => m.parent_id === ctx.model.id && m.scientific_type === 'seismic_forward');
  return workbench(stack(panel('模型版本', scienceSummary(ctx.model)), panel('来源工件', stack(
    text(scopeText),
    ...(ctx.model.scientific_type === 's04_field_prior'
      ? ['network','vtp','inventory','completion_trace','well_registration'].map(role=>reviewDownload(ctx,role))
      : ['network','network_vtp','source_mapping','well_trajectory','posterior_network'].filter(k => binds[k]).map(k =>
        downloadLink(ctx, binds[k].relative_path, `/artifacts/${pathID(binds[k].artifact_id)}/download`))),
    forward ? btn('选择关联 60 天合成版本', () => ctx.pickVersion(forward.id)) : null))),
    panel('Seismic-NODSIM 三维储渗网络', view.host),
    panel('科学对象属性', stack(field('对象编号', picker), detail, ctx.model.scientific_type === 's04_field_prior' ? null : editControl(ctx, data, () => selectedId),
      detailMode === 'contacts' ? text('等效连接端点与参数来自标准网络。共享面仅在登记了原生接触证据的旧模型中显示。') : null)));
}

async function runPicker(ctx, allowed, label) {
  const jobs = (await ctx.get('/jobs', baseQuery(ctx))).items.filter(j =>
    j.model_id === ctx.model.id && j.status === 'succeeded' && allowed.includes(j.engine_id));
  const id = jobs.some(j => j.id === ctx.options.scienceJob) ? ctx.options.scienceJob : jobs[0]?.id;
  return {id, control: field(label, select(jobs.map(j => [j.id, `${j.id} · ${j.engine_id.split('.').at(-1)}`]),
    id, value => ctx.update({scienceJob: value, scienceStep: 0}), label))};
}

const exportFor = (ctx, id) => downloadLink(ctx, '下载成果清单', `/jobs/${pathID(id)}/manifest`);
async function artifacts(ctx, id, roles) {
  const res = await ctx.get(`/jobs/${pathID(id)}/artifacts`);
  return row(...res.items.filter(a => roles.includes(a.role)).map(a =>
    downloadLink(ctx, a.relative_path, `/artifacts/${pathID(a.id)}/download`)));
}

export async function scienceForward(ctx) {
  const future = ctx.model.scientific_type === 's03_posterior';
  const engineering = ctx.model.engineering_forward;
  const launch = engineering ? panel('英买工程正演', stack(scienceSummary(ctx.model),
    kv([['起算日期', engineering.start_date], ['结束日期', engineering.end_date], ['时长 (d)', engineering.duration_days]]),
    row(btn('运行英买黑油正演', async () => {
      const job = await ctx.write('/jobs', {project_id:ctx.project.id, model_id:ctx.model.id,
        operation:'simulate', engine_id:'seismic_nodsim.tn_forward', data_kind:'field', parameters:{}});
      ctx.next(ctx.solverWorkbench?'v3/44':'jobs', {tab:'list', job:job.id, status:'all'});
    }), reviewDownload(ctx,'engineering_initial_state'), reviewDownload(ctx,'engineering_control_trace'))))
    : panel(future ? '未来注采方案' : '通用黑油配置', stack(scienceSummary(ctx.model),
    kv([['配置版本', ctx.model.configuration_id], ['运行方式', future ? (ctx.model.replay_mode === 'checkpoint_restart' ? '历史截止状态续算' : '完整历史回放后连续预测') : '用户配置合成正演']]),
    configurationButton(ctx, future ? 'future' : 'forward')));
  const run = await runPicker(ctx, ['seismic_nodsim.tn_forward','seismic_nodsim.s03_forward','seismic_nodsim.s03_future','seismic_nodsim.blackoil60','seismic_nodsim.posterior96'], '正演成果');
  if (!run.id) return stack(launch, empty('此模型暂无正演成果', '提交该模型支持的计算后即可查看当前结果。'));
  const data = await ctx.get(viewPath(run.id), {...baseQuery(ctx), scientific: 'forward', well: ctx.options.scienceWell});
  ctx.onForwardDetails?.(data);
  const well = ctx.options.scienceWell || data.axes.well_names[0];
  const modeEvents = data.rows.filter((r, i, all) => i === 0 || r.mode !== all[i-1].mode);
  const opts = {x:'day', xLabel:'模拟时间 (d)', shade:data.history_end, shadeLabel:'未来预测',
    source:{源任务:run.id,模型:ctx.model.id,井名:well}};
  const cumulative = suffix => lines.map(s => ({...s, key: s.key + suffix}));
  return stack(launch, panel('本轮黑油正演', stack(row(run.control,
    field('井名', select(data.axes.well_names.map(w => [w,w]), well, value => ctx.update({scienceWell: value}), '井名')),
    exportFor(ctx, run.id), btn('查看本轮三相动态场', () => ctx.solverWorkbench ? ctx.next('v3/48',{job:run.id}) : ctx.next('dynamic', {tab:'state', scienceJob:run.id}))),
    text('按求解器实际保存时间点显示。地面相量正值注入，负值采出。'),
    chart('逐井油水气地面相量', data.rows, lines, {...opts, yLabel:'sm³/d'}),
    chart('井底压力', data.rows, [{key:'bhp',label:'BHP',color:'#235A79'}], {...opts,yLabel:'MPa'}),
    chart('累计生产', data.rows, cumulative('_produced'), {...opts,yLabel:'sm³'}),
    chart('累计注入', data.rows, cumulative('_injected'), {...opts,yLabel:'sm³'}),
    await artifacts(ctx, run.id, ['solver_arrays','solver_axes','solver_network','solver_status','schedule_input','parameters_input']))),
    panel('井控及求解诊断', stack(kv(Object.entries(data.metrics).filter(([,v])=>typeof v==='number')),
      table(['日期 (d)','工况','井底压力 (MPa)'], modeEvents.map(r => [r.day,r.mode,r.bhp])),
      details(data.schedule.preview ? `井控制度预览（${data.schedule.event_count} 个事件）` : '原始井控制度',jsonBox(data.schedule)),
      details(`实际步长及组分守恒（显示 ${data.steps.length}/${data.step_count ?? data.steps.length} 条）`,table(['时间 (d)','步长 (d)','迭代','残差','饱和闭合','水/油/气相对组分误差'],
        data.steps.map(s => [s.day,s.dt,s.iterations,s.residual,s.closure,s.relative_balance.join(' / ')]))),
      details('求解器迭代及失败步',jsonBox(data.attempts)))));
}

export async function scienceHistory(ctx, tab) {
  const run = await runPicker(ctx, ['seismic_nodsim.s03_history','seismic_nodsim.history96'], '历史拟合成果');
  const lead = panel('全历史自动拟合', stack(scienceSummary(ctx.model),
    ctx.model.scientific_type !== 's03_posterior' ? configurationButton(ctx,'history') : null));
  if (!run.id) return stack(lead, empty('此模型暂无历史拟合成果'));
  const data = await ctx.get(viewPath(run.id), {...baseQuery(ctx), scientific:'history'});
  const posterior = ctx.data.models.find(m => ['seismic_posterior','s03_posterior'].includes(m.scientific_type) && m.source_job_id === run.id);
  const groups = data.groups.map((g,i) => [g.name || g.id || (i+1), ...(data.bands.prior || []).map(x => x[i]), ...(data.bands.posterior || []).map(x => x[i])]);
  const producing = data.rows.filter(record => ['water_rate','oil_rate','gas_rate'].includes(record.kind));
  const wells = data.axes.well_names.filter(well => producing.some(record => record.location === well));
  const hasBothPeriods = (location, kind) => new Set(data.rows.filter(record =>
    record.location === location && record.kind === kind).map(record => record.period)).size === 2;
  const fullHistory = data.summary.mode === 'all_history';
  const sharedSeries = producing.find(record => record.kind === 'oil_rate' &&
    ['oil_rate','water_rate','gas_rate'].every(kind => hasBothPeriods(record.location, kind)));
  const well = wells.includes(ctx.options.histWell) ? ctx.options.histWell : (sharedSeries?.location ?? wells[0]);
  const kinds = [...new Set(data.rows.filter(record => record.location === well).map(record => record.kind))];
  const kind = kinds.includes(ctx.options.histKind) ? ctx.options.histKind :
    (kinds.find(value => hasBothPeriods(well, value)) ?? kinds[0]);
  const chosen = data.rows.filter(r => r.location === well && r.kind === kind);
  const members = tab === 'compare' && well
    ? await ctx.get(viewPath(run.id), {...baseQuery(ctx), scientific:'history_members', well})
    : null;
  const view = period => chart(period === 'history' ? '历史同化期' : '独立留出期',chosen.filter(r => r.period === period), [
    {key:'value',label:'合成观测',color:'#21344B'}, {key:'prior_mean',label:'先验均值',color:'#B97C28'},
    {key:'posterior_p05',label:'后验 P05',color:'#72A5D1'},{key:'posterior_p50',label:'后验 P50',color:'#1A876E'},
    {key:'posterior_p95',label:'后验 P95',color:'#4B74A2'}],{x:'day',xLabel:'模拟时间 (d)',yLabel:chosen[0]?.unit});
  return stack(lead, panel(fullHistory ? '本轮全历史拟合成果' : '归档拟合及留出成果', stack(row(run.control, exportFor(ctx,run.id),
    posterior ? btn('选择本轮后验并打开正演',async () => { await ctx.pickVersion(posterior.id); ctx.go('simulation'); }) : null),
    kv([['历史加权 RMSE',`${fmt(data.summary.history.prior.mean_model_nrmse,6)} → ${fmt(data.summary.history.posterior.mean_model_nrmse,6)}`],
      ...(fullHistory ? [['历史截止日', data.summary.history_end], ['实际采用独立观测',data.summary.history.posterior.count]] : [
        ['留出加权 RMSE',`${fmt(data.summary.prediction.prior.mean_model_nrmse,6)} → ${fmt(data.summary.prediction.posterior.mean_model_nrmse,6)}`],
        ['后验留出 P05–P95 覆盖率', `${fmt(data.summary.prediction.posterior.coverage_p05_p95*100,4)} %`]]),
      ['并行配置', `${data.axes.fit?.workers} 进程，持久池 ${data.axes.fit?.persistent_pool ? '开启' : '关闭'}`]]),
    tab === 'compare' ? stack(
      field('井名',select(wells.map(w=>[w,w]),well,v=>ctx.update({histWell:v,histKind:null}),'拟合对象')),
      panel('产量拟合与累计', fitMatrix(well, data.rows, members, data.summary)),
      panel('ES-MDA 集合扰动响应', ensembleMatrix(members, data.summary)),
      details(fullHistory ? '按观测量查看全历史拟合' : '按观测量查看拟合及留出', stack(field('观测量',
        select(kinds.map(k=>[k,k]),kind,v=>ctx.update({histKind:v}),'观测量')),view('history'),fullHistory ? null : view('prediction')))) : null,
    await artifacts(ctx,run.id,['forecast_responses','posterior_network','forecast_plan','forecast_summary','history_ensembles','forecast_ensemble_responses','sensitivity_screen','observations_audit']))),
    panel('反演与观测诊断', stack(
      details('参数分布 P05 / P50 / P95（核心参数轴）', table(['参数组','先验 P05','先验 P50','先验 P95','后验 P05','后验 P50','后验 P95'],groups),tab==='params'),
      details('ES-MDA 迭代误差',jsonBox(data.audit),true), details('敏感性及可辨识性记录',jsonBox(data.sensitivity)),
      details('逐井拟合误差及有效区间累计偏差',jsonBox(data.errors)), details('观测及控制区分审计',jsonBox(data.observations),tab==='obs'))));
}

export async function scienceDynamic(ctx) {
  const run = await runPicker(ctx, ['seismic_nodsim.tn_forward','seismic_nodsim.s03_forward','seismic_nodsim.s03_future','seismic_nodsim.s03_history','seismic_nodsim.blackoil60','seismic_nodsim.posterior96','seismic_nodsim.history96'], '三相动态成果');
  if (!run.id) return empty('此模型暂无三相动态成果', '请选择已计算的 S02 模型和任务。');
  const query = {...baseQuery(ctx), scientific:'dynamic', field: ctx.options.scienceField || 'pressure'};
  let step = ctx.options.scienceStep || 0;
  let data = await ctx.get(viewPath(run.id), {...query,step});
  const picked = div('stack',objectDetail());
  let id;
  const renderPick = value => { id = value; picked.replaceChildren(objectDetail(id,data.objects[id])); };
  const view = sceneHost(ctx,data.scene, hit => { objects.value = hit.id; renderPick(hit.id); });
  const objects = select([['','请选择对象'],...Object.keys(data.objects).map(k=>[k,k])],'',renderPick,'动态对象');
  const time = select(data.times.map((t,i)=>[i,`${fmt(t,6)} d${data.history_end != null && t > data.history_end ? ' · 未来预测' : ''}`]),step,value=>setStep(Number(value)),'保存时刻');
  let serial=0, timer=null;
  async function setStep(value) {
    const token=++serial;
    try {
      const next = await ctx.get(viewPath(run.id),{...query,step:value});
      if (token !== serial || ctx.signal.aborted) return;
      data=next; step=value; time.value=value; ctx.options.scienceStep=value;
      view.update(data.scene); if (id) renderPick(id);
    } catch (error) { if (!ctx.signal.aborted && token===serial) ctx.notify(why(error),true); }
  }
  const play = btn('播放',()=>{
    if(timer){clearInterval(timer);timer=null;play.textContent='播放';return;}
    play.textContent='暂停'; timer=setInterval(()=>setStep((step+1)%data.times.length),900);
  });
  ctx.onDispose(()=>clearInterval(timer));
  return workbench(panel('三相动态选择',stack(run.control,field('字段',select([
    ['pressure','节点压力 (MPa)'],['oil','含油饱和度'],['water','含水饱和度'],['gas','含气饱和度']
  ],query.field,v=>ctx.update({scienceField:v}),'动态字段')),field('实际保存时刻',time),play,
  text('压力采用本次运行全时段色标。饱和度色标为 0–1。边相量以 A → B 为正，井和完井以注入为正。'),exportFor(ctx,run.id))),
  panel('三相动态场',view.host),panel('当前时刻对象读数',stack(field('动态对象',objects),picked)));
}
