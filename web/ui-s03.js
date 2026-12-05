import {btn, div, field, kv, panel, row, select, stack, text, pathID, why} from './ui-core.js';
import {input, modal, textarea, writable} from './ui-workspace.js';
import {scheduleVersions,validateSchedule} from './v3-schedule-contract.js';
import {FORWARD_PLAN_MODULE} from './v3-forward-plans.js';
import {historyInputAudit} from './v3-history-review.js';

const OPERATIONS = {build:'build_network', edit:'parameterize', forward:'simulate', history:'history_match', future:'simulate'};
const controls = [
  ['shut','关井'], ['produce_bhp','定井底压力生产'], ['produce_oil_rate','定产油'],
  ['produce_liquid_rate','定产液'], ['produce_gas_rate','定产气'], ['inject_water_rate','定注水量'], ['inject_water_bhp','定压注水'],
  ['inject_gas_rate','定注气量'], ['inject_gas_bhp','定压注气'],
];
const coordinates = '允许已审核的英买井震几何，合成工况计算按所选模型版本登记。';
const scientific = ctx => ctx.get(`/models/${pathID(ctx.model.id)}/scientific`, {project_id:ctx.project.id});
const parse = (element, label) => {
  try { return JSON.parse(element.value); }
  catch { throw new Error(`${label} JSON 格式无效`); }
};

async function submit(ctx, type, parameters) {
  const job = await ctx.write('/jobs', {project_id:ctx.project.id, model_id:ctx.model.id,
    operation:OPERATIONS[type], engine_id:`seismic_nodsim.s03_${type}`,
    data_kind:type === 'build' || type === 'edit' ? 'real_index' : 'synthetic', parameters});
  const target = ctx.solverWorkbench || /^\d{2}$/.test(ctx.key) ? 'v3/44' : 'jobs';
  ctx.next(target, {tab:'list', job:job.id, status:'all'});
  return job;
}

function imported(label, defaultValue) {
  const content = textarea(defaultValue === undefined ? '' : JSON.stringify(defaultValue, null, 2),
    {rows:8, spellcheck:false, 'aria-label':label});
  const file = input('', 'file', {accept:'.json,application/json', 'aria-label':`导入${label}`});
  file.onchange = async () => {
    const selected = file.files?.[0];
    if (!selected) return;
    try { content.value = JSON.stringify(JSON.parse(await selected.text()), null, 2); }
    catch { content.setCustomValidity('请选择可解析的 JSON 文件'); content.reportValidity(); content.setCustomValidity(''); }
  };
  return {content, root:stack(field(label, content),field(`导入${label}`,file))};
}

export function builderPanel(ctx) {
  if (ctx.model?.id !== `${ctx.project.id}-static` || !writable(ctx)) return null;
  return panel('地震储渗网络构建', stack(text(coordinates),btn('设置建网参数', () => {
    const candidate = select([['carrier','裂缝载体'],['full','全域'],['near','井周及通道'],['remote','井周及远区储集']],
      'carrier',null,'建网候选策略');
    const radius = input(500,'number',{required:true,min:10,max:5000,'aria-label':'井周距离'});
    const flow = input(10,'number',{required:true,min:1,max:40,'aria-label':'输运状态数'});
    const penalty = input(25,'number',{required:true,min:0,max:1000,'aria-label':'介质跨界代价'});
    const remote = input(3,'number',{required:true,min:1,max:80,'aria-label':'远区等效储集上限'});
    const roles = ['C','F','Mv'].map((role,i) => [role,input([7,10,7][i],'number',{min:1,max:80,'aria-label':`${role} 目标节点数`})]);
    const vug = input(6,'number',{required:true,min:0,max:80,'aria-label':'孔洞池上限'});
    candidate.onchange = () => {
      const carrier = candidate.value === 'carrier';
      flow.disabled = !carrier;
      remote.disabled = candidate.value !== 'remote';
      vug.disabled = carrier;
      for (const [, control] of roles) control.disabled = carrier;
    };
    candidate.onchange();
    modal('通用地震建网设置', stack(kv([['研究域',ctx.scope?.name || '英买原生研究域'],['来源','已登记英买地震属性及井轨迹、完井几何']]),
      field('建网候选策略',candidate),row(field('井周距离 (m)',radius),field('输运状态数',flow)),
      field('介质跨界代价',penalty),row(...roles.map(([role,control])=>field(`${role} 目标节点数`,control))),
      row(field('孔洞池上限',vug),field('远区等效储集上限',remote))), '提交通用建网', () => submit(ctx,'build',{
      candidate:candidate.value,builder:{nominal_radius_m:Number(radius.value),medium_interface_penalty:Number(penalty.value),
        ...(flow.disabled ? {} : {flow_states:Number(flow.value)}),
        ...(roles[0][1].disabled ? {} : {primary_role_counts:Object.fromEntries(roles.map(([role,control])=>[role,Number(control.value)]))}),
        ...(vug.disabled ? {} : {vug_pool_limit:Number(vug.value)}),
        ...(remote.disabled ? {} : {remote_reservoir_limit:Number(remote.value)})}}));
  },{kind:'primary',glyph:'play'})));
}

export function editControl(ctx, data, selected) {
  if (!writable(ctx) || ctx.model.scientific_type === 'seismic_prior') return null;
  return btn('编辑网络物理参数', () => {
    const objects = Object.entries(data.objects).flatMap(([key,value]) => {
      if (value.pv != null) return [{key, id:value.id, parameter:'PV', value:value.pv}];
      if (value.WI != null) return [{key, id:value.id, parameter:'WI',value:value.WI}];
      if (value.a != null && value.type) return [{key,id:`${value.a}:${value.b}`,parameter:value.type==='exchange'?'Tex':'Tflow',
        value:value[value.type==='exchange'?'Tex':'Tflow']}];
      return [];
    });
    let editing = new Map();
    const undoStack = [], redoStack = [];
    const listing = div('stack');
    const code = select(objects.map((item,i)=>[i,`${item.parameter} · ${item.id}`]),
      Math.max(0, objects.findIndex(item => item.key === selected())),null,'参数对象');
    const replacement = input('', 'number', {step:'any',min:0,'aria-label':'新参数值'});
    const refresh = () => {
      const item = objects[Number(code.value)];
      replacement.value = editing.get(item.key)?.value ?? item.value;
      listing.replaceChildren(...Array.from(editing.values(), item => text(`${item.parameter} ${item.id} → ${item.value}`)));
      undo.disabled = !undoStack.length;
      redo.disabled = !redoStack.length;
    };
    const restoreDraft = (source, destination) => {
      if (!source.length) return;
      destination.push(editing);
      editing = source.pop();
      refresh();
    };
    const undo = btn('撤销', () => restoreDraft(undoStack, redoStack));
    const redo = btn('重做', () => restoreDraft(redoStack, undoStack));
    code.onchange=refresh;
    refresh();
    modal('网络物理参数编辑',stack(field('参数与科学对象',code),field('新参数值',replacement),
      text('PV 使用 m³。Tflow、Tex、WI 使用 m³/(d·MPa)。'),row(btn('添加到修改表',()=>{
        if (replacement.value === '' || !replacement.reportValidity()) return;
        const item = objects[Number(code.value)];
        const value = replacement.valueAsNumber;
        if ((item.parameter==='PV'||item.parameter==='WI')&&value<=0) {
          ctx.notify(`${item.parameter} 必须大于零。`,true);
          return;
        }
        undoStack.push(editing);
        redoStack.length = 0;
        editing = new Map(editing);
        editing.set(item.key,{parameter:item.parameter,id:item.id,value});
        refresh();
      }),undo,redo),listing),'保存参数子版本',()=>{
        if (!editing.size) throw new Error('请先添加修改');
        return submit(ctx,'edit',{edits:[...editing.values()]});
      });
  },{glyph:'edit'});
}

export function csvInput(ctx, kind, onParsed, {future = false, calendar = null, base = null, resources = []} = {}) {
  const labels = {schedule:'井控制度',production:'历史生产',pressure:'压力观测',pvt:'PVT',relperm:'相渗',initial:'逐节点初态'};
  const label = labels[kind];
  const choices = ctx.data.assets.filter(asset => asset.format === 'csv' && asset.status === 'validated' &&
    [kind, kind === 'initial' ? 'initial_state' : kind === 'pressure' ? 'observation' : kind].includes(asset.role));
  const registered = select([['','上传 CSV'],...choices.map(asset=>[asset.id,asset.name])],'',null,`已登记${label}`);
  const upload = input('','file',{accept:'.csv,text/csv','aria-label':`导入${label} CSV`});
  const action = btn(`预览${label} CSV`,async()=>{
    try {
      const selected = upload.files[0];
      if (!registered.value && !selected) throw new Error('请选择 CSV 文件或登记资料');
      if (!registered.value && selected.size>4*1024**2) throw new Error('CSV 最大 4 MiB');
      const ref = registered.value ? {asset_id:registered.value} : {text:await selected.text()};
      const request = {project_id:ctx.project.id,model_id:ctx.model.id};
      if (base) Object.assign(request,{kind:'physics',base:base(),tables:{[kind]:ref}});
      else Object.assign(request,{kind,table:ref,origin:calendar.origin.value,end_date:calendar.end.value,future});
      const {data} = await ctx.write('/s03/table-preview',request);
      onParsed(data);
      const source = registered.value ? choices.find(asset => asset.id === registered.value) : null;
      resources.push(source ? {id:source.id, name:source.name, sha256:source.sha256, purpose:kind} :
        {name:selected.name, purpose:kind});
    } catch (error) {ctx.notify(why(error),true);}
  });
  return row(field(label+'数据源',registered),field('本机 CSV',upload),action);
}

function scheduleInputs(ctx, wells, cutoff) {
  const start = cutoff || 0;
  const end = input(start+12,'number',{step:'any',min:start,'aria-label':'模拟结束日'});
  const schedule = imported('注采制度', {end_day:start+12,events:[{day:start,wells:Object.fromEntries(wells.map(well=>[well,{mode:'shut'}]))}]});
  const calendar = {origin:input('', 'date', {'aria-label':'日历起算日期'}),
    end:input('', 'date', {'aria-label':'日历结束日期'})};
  const resources = [];
  const versions=scheduleVersions(ctx,cutoff!=null?'future':'forward');
  const saved=versions.length?select([['','选择已登记制度'],...versions.map(item=>[item.id,item.name])],'',id=>{
    if(!id)return;
    try {
      const record=versions.find(item=>item.id===id);
      const value=validateSchedule(record.parameters.schedule,wells,start);
      schedule.content.value=JSON.stringify(value,null,2);
      end.value=String(value.end_day);
      for(let index=resources.length-1;index>=0;index--)if(resources[index].purpose==='schedule')resources.splice(index,1);
      resources.push(...(record.parameters.input_sources??[]),{name:`${record.id} · ${record.name}`,purpose:'schedule'});
    } catch(error) {ctx.notify(why(error),true);}
  },'载入注采制度版本'):null;
  const scheduleCsv = csvInput(ctx,'schedule',value=>{
    schedule.content.value=JSON.stringify(value,null,2);end.value=value.end_day;
  },{future:cutoff != null,calendar,resources});
  const day = input(start,'number',{min:start,step:'any','aria-label':'井控事件日'});
  const well = select(wells.map(name=>[name,name]),wells[0],null,'制度井名');
  const mode = select(controls,'produce_bhp',null,'井控方式');
  const target = input(18,'number',{min:0,step:'any','aria-label':'井控目标'});
  const record = btn('写入井控事件',()=>{
    const plan = parse(schedule.content,'注采制度');
    const time = Number(day.value);
    const events = plan.events || [];
    let event = events.find(record=>record.day===time);
    if (!event) {
      const prior = events.filter(record=>record.day<time).sort((a,b)=>a.day-b.day).at(-1);
      event = {day:time,wells:prior ? structuredClone(prior.wells) : Object.fromEntries(wells.map(w=>[w,{mode:'shut'}]))};
      events.push(event);
    }
    event.wells[well.value] = mode.value === 'shut' ? {mode:'shut'} : {mode:mode.value,target:Number(target.value)};
    schedule.content.value=JSON.stringify({...plan,end_day:Number(end.value),events:events.sort((a,b)=>a.day-b.day)},null,2);
  });
  end.onchange=()=>{
    const value=parse(schedule.content,'注采制度'); value.end_day=Number(end.value);
    schedule.content.value=JSON.stringify(value,null,2);
  };
  return {root:stack(kv([['起算时刻 (d)',start]]),saved?field('载入注采制度版本',saved):null,field('模拟结束日 (d)',end),
    row(field('井控事件日 (d)',day),field('井名',well),field('井控方式',mode),field('目标 (MPa 或 sm³/d)',target),record),
    row(field('CSV 日历起算日期',calendar.origin),field('CSV 日历结束日期',calendar.end)),scheduleCsv,schedule.root),
    value:()=>parse(schedule.content,'注采制度'),load:value=>{
      schedule.content.value=JSON.stringify(value,null,2);end.value=String(value.end_day);
    },calendar,resources};
}

async function openConfigured(ctx,type,{savePlan=false,parent=null}={}) {
  const data = await scientific(ctx);
  const wells = data.scene.layers.find(layer=>layer.name==='W · 井')?.ids || [];
  const future = type==='future';
  const history = type==='history';
  const schedule = scheduleInputs(ctx,wells,future ? ctx.model.history_end : null);
  const planName = savePlan ? input('', 'text', {required:true,maxlength:120,'aria-label':'正演方案名称'}) : null;
  const title = future ? '未来注采预测配置' : history ? '全历史 ES-MDA 配置' : '通用黑油正演配置';
  if (future) {
    modal(title,stack(text('预测从完整历史回放所得的截止状态接续。'),schedule.root),
      '提交连续未来预测',()=>submit(ctx,type,{schedule:schedule.value(),input_sources:schedule.resources}));
    return;
  }
  const properties = imported('流体 PVT、相渗及初态');
  const opts = imported('求解参数',{dt:1,min_dt:0.00001,tol:2e-10,max_newton:24});
  const pvt = input(20,'number',{step:'any',min:0.01,'aria-label':'初始压力'});
  const sw = input(0.28,'number',{step:'any',min:0,max:1,'aria-label':'初始含水饱和度'});
  const sg = input(0.025,'number',{step:'any',min:0,max:1,'aria-label':'初始含气饱和度'});
  const applyInitial = btn('写入初态',()=>{
    const value=parse(properties.content,'物性');
    value.initial={pressure:Number(pvt.value),sw:Number(sw.value),sg:Number(sg.value)};
    properties.content.value=JSON.stringify(value,null,2);
  });
  const useSyntheticPvt = input('', 'checkbox', {'aria-label':'采用核心合成 PVT 关系'});
  const example = btn('载入标注的合成物性样例',async()=>{
    try {
      const sample = await ctx.get('/s03/physics-example');
      properties.content.value = JSON.stringify(sample.parameters, null, 2);
      useSyntheticPvt.checked = true;
    }
    catch (error) {ctx.notify(why(error),true);}
  });
  const obs = imported('独立历史观测',[]);
  const physicalTables = ['pvt','relperm','initial'].map(kind=>csvInput(ctx,kind,data=>{
    properties.content.value=JSON.stringify(data,null,2);
    if (kind==='pvt') useSyntheticPvt.checked=false;
  },{base:()=>properties.content.value ? parse(properties.content,'物性及初态') : {physics:{gravity:false,disgas:true,vapoil:true}},
    resources:schedule.resources}));
  const observationTables = ['production','pressure'].map(kind=>csvInput(ctx,kind,data=>{
    const existing = parse(obs.content,'独立历史观测');
    obs.content.value=JSON.stringify([...existing,...data],null,2);
  },{calendar:schedule.calendar,resources:schedule.resources}));
  const groups = imported('参数分组',[]);
  const fit = {};
  for (const [key,label,value] of [['members','集合成员',8],['workers','CPU 进程',2],['iterations','同化轮数',3],['seed','随机种子',2026]])
    fit[key]={label,control:input(value,'number',{required:true,min:key==='seed'?0:1,'aria-label':label})};
  function applyPlan(record) {
    const saved=record.parameters;
    properties.content.value=JSON.stringify(saved.parameters,null,2);
    opts.content.value=JSON.stringify(saved.options??{},null,2);
    schedule.load(saved.schedule);
    const observations=schedule.resources.filter(item=>['production','pressure'].includes(item.purpose));
    schedule.resources.splice(0,schedule.resources.length,...observations,...(saved.input_sources??[]));
    if(history)schedule.resources.push({name:`${record.id} · ${record.name}`,purpose:'forward_plan'});
    useSyntheticPvt.checked=saved.synthetic_pvt===true;
  }
  if(parent)applyPlan(parent);
  const forwardPlans=history?ctx.data.configs.filter(item=>item.module===FORWARD_PLAN_MODULE&&item.model_id===ctx.model.id):[];
  const planSelector=forwardPlans.length?field('载入正演方案',select([['','手动配置'],...forwardPlans.map(item=>[item.id,item.name])],
    '',id=>{const record=forwardPlans.find(item=>item.id===id);if(record)applyPlan(record);},'载入正演方案')):null;
  function requestParameters() {
    return {
      parameters:parse(properties.content,'物性及初态'),synthetic_pvt:useSyntheticPvt.checked,
      schedule:schedule.value(),options:parse(opts.content,'求解参数'),input_sources:schedule.resources.map(item=>({...item})),
      ...(history ? {groups:parse(groups.content,'参数分组'),observations:parse(obs.content,'独立历史观测'),
        fit:{...Object.fromEntries(Object.entries(fit).map(([key,{control}])=>[key,Number(control.value)])),threads:1}} : {})
    };
  }
  const preflight=parameters=>ctx.write('/s03/history-preflight',{project_id:ctx.project.id,model_id:ctx.model.id,parameters});
  const audit=div('v3-history-preflight');
  const check=btn('检查拟合配置',async()=>{
    check.disabled=true;
    try {
      const parameters=requestParameters();
      const signature=JSON.stringify(parameters);
      audit.replaceChildren(text('正在核验拟合配置…'));
      const result=await preflight(parameters);
      if(signature!==JSON.stringify(requestParameters())) {
        audit.replaceChildren(text('配置已更改，请重新检查。'));
      } else {
        audit.replaceChildren(historyInputAudit(result));
        audit.scrollIntoView({block:'start'});
      }
    } catch(error) {
      if(!ctx.signal.aborted)audit.replaceChildren(text(why(error)));
    } finally {check.disabled=false;}
  });
  const dialog=modal(title,stack(planName?field('正演方案名称',planName):null,planSelector,text('压力使用 MPa，黏度使用 cP。初始含油饱和度由 1−Sw−Sg 得到。相渗支持 Corey 参数及介质分区。'),example,field('采用核心合成 PVT 关系',useSyntheticPvt),
    row(field('初始压力 (MPa)',pvt),field('初始含水饱和度',sw),field('初始含气饱和度',sg),applyInitial),properties.root,...physicalTables,schedule.root,opts.root,
    history ? stack(row(...Object.values(fit).map(({label,control})=>field(label,control))),text('持久进程池使用单 BLAS 线程。'),
      groups.root,obs.root,...observationTables,check,audit) : null),history ? '提交全历史拟合' : savePlan ? '保存方案版本' : '提交通用正演',async()=>{
      const parameters=requestParameters();
      if(history)await preflight(parameters);
      if(!savePlan)return submit(ctx,type,parameters);
      const record=await ctx.write(ctx.projectPath('configs'),{module:FORWARD_PLAN_MODULE,name:planName.value.trim(),
        model_id:ctx.model.id,scope_id:ctx.scope?.id??null,parent_id:parent?.id??null,parameters});
      ctx.options.forwardPlanId=record.id;
      await ctx.refresh();
    });
  if(history&&/^\d{2}$/.test(ctx.key))dialog.classList.add('v3-history-config');
}

export function configurationButton(ctx,type,{savePlan=false,parent=null}={}) {
  if (!writable(ctx) || (type!=='future' && !ctx.model?.source_job_id)) return null;
  const label = savePlan ? (parent?'派生正演方案':'保存正演方案') : {forward:'配置通用黑油正演',history:'配置全历史 ES-MDA',future:'配置未来注采预测'}[type];
  return btn(label,async()=>{
    try {await openConfigured(ctx,type,{savePlan,parent});} catch(error) {ctx.notify(why(error),true);}
  },{kind:'primary',glyph:'play'});
}
