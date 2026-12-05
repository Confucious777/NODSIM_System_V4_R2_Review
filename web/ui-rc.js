import {btn,el,field,fmt,kv,row,select,stack,panel,table,text,pathID,why,exportJSON} from './ui-core.js';
import {input,modal,textarea,downloadLink,writable} from './ui-workspace.js';
import {chart} from './ui-plots.js';

const roles = [['cavity','洞穴属性'],['vug','孔洞属性'],['fracture','裂缝属性'],['fault','断裂属性'],['trajectory','井轨迹 CSV'],['completion','完井 CSV']];
const thresholds = [['cavity_min','洞穴阈值'],['vug_min','孔洞阈值'],['fracture_high','裂缝高阈值'],['fracture_joint','裂缝联合阈值'],['fault_joint','断裂联合阈值']];
const modes=[['shut','关井'],['produce_bhp','定井底压力采出'],['produce_oil_rate','定产油'],['produce_liquid_rate','定产液'],['produce_gas_rate','定产气'],
  ['inject_water_rate','定注水量'],['inject_water_bhp','定压注水'],['inject_gas_rate','定注气量'],['inject_gas_bhp','定压注气']];
const num=(v, attrs={})=>input(v,'number',{step:'any',...attrs});
const pf=(label,control)=>field(label,control);

export function importButton(ctx) {
  return writable(ctx) ? btn('导入新区块并建网',()=>openImport(ctx),{glyph:'folder'}) : null;
}

function openImport(ctx) {
  const crs=input('', 'text', {required:true,'aria-label':'坐标参考系'});
  const z0=num('',{required:true,'aria-label':'首样点深度'});
  const dz=num('',{required:true,min:.001,'aria-label':'深度采样间距'});
  const nodes=num(8,{min:1,max:256,required:true,'aria-label':'节点预算'});
  const edges=Object.fromEntries(thresholds.map(([k,label])=>[k,num('',{required:true,'aria-label':label})]));
  const files={}; const selected={};
  for(const [role,label] of roles) {
    const known=(ctx.data.assets||[]).filter(a=>a.role===`rc_${role}`);
    selected[role]=select([['','选择已登记资料'],...known.map(a=>[a.id,a.name])],'',null,`已登记${label}`);
    files[role]=input('', 'file', {accept:roles.slice(0,4).some(([k])=>k===role)?'.sgy,.segy':'.csv','aria-label':label});
  }
  const progress=text('');
  modal('新区块原始资料导入',stack(
    text('四个地震体须使用同一米制深度网格。轨迹表使用 well,md,x,y,z，完井表使用 well,md_in,md_out。'),
    row(pf('坐标参考系',crs),pf('首样点深度 (m)',z0),pf('深度采样间距 (m)',dz),pf('节点预算',nodes)),
    row(...thresholds.map(([k,label])=>pf(label,edges[k]))),
    ...roles.map(([role,label])=>row(pf(label,files[role]),pf('已登记资料',selected[role]))),progress),
  '导入并提交建网',async()=>{
    const sources={};
    for(const [role,label] of roles) {
      if(!files[role].files[0]&&!selected[role].value) throw new Error(`请选择${label}`);
    }
    for(const [role,label] of roles) {
      const file=files[role].files[0];
      if(!file || (selected[role].value && files[role].dataset.imported === 'yes')) {sources[role]=selected[role].value;continue;}
      progress.textContent=`正在登记${label}`;
      const response=await fetch(ctx.url(`/projects/${pathID(ctx.project.id)}/seismic-upload`,{role,name:file.name}),
        {method:'POST',headers:{'Content-Type':'application/octet-stream'},body:file});
      const data=await response.json();
      if(!response.ok) throw new Error(data.message||`${label}登记失败`);
      sources[role]=data.id;
      selected[role].append(el('option',{value:data.id},file.name));
      selected[role].value=data.id;
      files[role].dataset.imported='yes';
      files[role].onchange=()=>{delete files[role].dataset.imported;};
    }
    const job=await ctx.write(`/projects/${pathID(ctx.project.id)}/seismic-build`,{
      crs:crs.value,z0_m:Number(z0.value),dz_m:Number(dz.value),nodes:Number(nodes.value),sources,
      thresholds:Object.fromEntries(thresholds.map(([k])=>[k,Number(edges[k].value)])),
    });
    ctx.next('jobs',{tab:'list',job:job.id,status:'all'});
  });
}

function formScenario(ctx, restart, wells, plan=null, edit=false) {
  const name=input(plan ? plan.name+(edit?'':' 副本') : '', 'text', {required:true,'aria-label':'方案名'});
  const days=num(plan?.rc_plan.days ?? 90,{required:true,min:.01,max:3650,'aria-label':'预测天数'});
  const controls=el('div',{class:'stack'});
  const list=[];
  const options=wells.map(w=>[w,w]);
  function add(event={}) {
    const well=select(options,event.well??wells[0],null,'井名');
    const day=num(event.day??0,{required:true,min:0,'aria-label':'相对预测日'});
    const mode=select(modes,event.mode??'produce_liquid_rate',null,'井控方式');
    const target=num(event.target??0,{required:true,min:0,'aria-label':'目标值'});
    const limit=num(event.bhp_limit??'',{min:.001,'aria-label':'压力约束'});
    const entry={well,day,mode,target,limit};
    const line=row(pf('相对预测日',day),pf('井',well),pf('井控方式',mode),pf('目标值 (sm³/d 或 MPa)',target),pf('压力约束 (MPa)',limit),
      btn('删除事件',()=>{list.splice(list.indexOf(entry),1);line.remove();}));
    list.push(entry);
    controls.append(line);
  }
  (plan?.rc_plan.events??[]).forEach(add);
  modal(edit?'修改开发方案':'创建开发方案',stack(
    kv([['模型',ctx.model.name],['Restart 任务',restart.job_id],['历史截止 (d)',restart.cutoff]]),
    row(pf('方案名',name),pf('预测天数',days)),controls,btn('添加井控事件',()=>add())), '保存方案',async()=>{
      await ctx.write(`/projects/${pathID(ctx.project.id)}/forecast-scenarios`,{name:name.value,days:Number(days.value),
        model_id:ctx.model.id,source_job_id:restart.job_id,parent_id:plan?.id,
        events:list.map(e=>({day:Number(e.day.value),well:e.well.value,mode:e.mode.value,target:Number(e.target.value),
          ...(e.limit.value ? {bhp_limit:Number(e.limit.value)}:{})}))});
      ctx.update({rcRestart:restart.job_id});
  });
}

function orderConfig(ctx, mode, selections, wells) {
  const objective=select([['oil','累计产油最大'],['oil_per_water','产油／(1＋注水) 最大'],['min_water_production','累计产水最少']],'oil',null,'目标函数');
  const workers=num(2,{min:1,max:4,step:1,required:true,'aria-label':'并行进程数'});
  const evaluations=num(8,{min:4,max:32,step:1,required:true,'aria-label':'候选计算次数'});
  const constraints=[['min_pressure_MPa','最低节点压力 (MPa)'],['max_pressure_MPa','最高节点压力 (MPa)'],['max_water_sm3','最大累计注水 (sm³)'],['max_gas_sm3','最大累计注气 (sm³)']];
  const limits=constraints.map(([key,label])=>({key,label,control:num('',{min:0,'aria-label':label})}));
  const fields=el('div',{class:'stack'});
  const variables=[];
  function variable() {
    if(variables.length>=3) return;
    const well=select(wells.map(w=>[w,w]),wells[0],null,'优化井名');
    const field=select([['target','井控目标'],['bhp_limit','井底压力约束']],'target',null,'优化参数');
    const low=num('',{required:true,min:0,'aria-label':'优化下限'});
    const high=num('',{required:true,min:0,'aria-label':'优化上限'});
    const item={well,field,low,high};
    const line=row(pf('井名',well),pf('参数',field),pf('下限',low),pf('上限',high),
      btn('删除变量',()=>{variables.splice(variables.indexOf(item),1);line.remove();}));
    variables.push(item);
    fields.append(line);
  }
  if(mode==='bayes') variable();
  modal(mode==='bayes'?'自动开发优化':'并行开发方案预测',stack(
    text(selections.map(x=>x.name).join('、')),
    row(pf('目标函数',objective),mode==='bayes'?pf('候选计算次数',evaluations):pf('并行进程数',workers)),
    row(...limits.map(x=>pf(x.label,x.control))),
    mode==='bayes'?stack(fields,btn('添加优化变量',variable),text('可对预测起始日有效的井控参数设置范围。变更后的显式井控事件沿用已保存制度。')):null),
    mode==='bayes'?'运行贝叶斯优化':'提交并行预测',async()=>{
      const constraints=Object.fromEntries(limits.filter(item=>item.control.value!=='')
        .map(item=>[item.key,Number(item.control.value)]));
      if(constraints.min_pressure_MPa>constraints.max_pressure_MPa)throw Error('最高压力须大于或等于最低压力。');
      const kind=ctx.model.data_kind==='synthetic'?'synthetic':'field';
      const job=await ctx.write('/jobs',{project_id:ctx.project.id,model_id:ctx.model.id,operation:'simulate',
        engine_id:`seismic_nodsim.rc_plans_${kind}`,data_kind:kind,
        parameters:{scenario_ids:selections.map(x=>x.id),method:mode,objective:objective.value,workers:Number(workers.value),evaluations:Number(evaluations.value),
          constraints,
          ...(mode==='bayes'?{variables:variables.map(x=>({well:x.well.value,field:x.field.value,low:Number(x.low.value),high:Number(x.high.value)}))}:{})}});
      ctx.next(ctx.rcModern?'v3/44':'jobs',{tab:'list',job:job.id,status:'all'});
  });
}

export async function readPublishedComparison(ctx, selected) {
  if(!selected)return null;
  const query={project_id:ctx.project.id};
  const [chosen, records]=await Promise.all([
    ctx.get(`/jobs/${pathID(selected.id)}`,query),ctx.get(`/jobs/${pathID(selected.id)}/artifacts`,query)
  ]);
  if(chosen.model_id!==ctx.model.id||chosen.status!=='succeeded')return null;
  const comparison=records.items.find(x=>x.role==='comparison');
  const arrays=records.items.find(x=>x.role==='scenario_arrays');
  if(!comparison||!arrays)return null;
  const response=await fetch(ctx.url(`/artifacts/${pathID(comparison.id)}/download`,query),{signal:ctx.signal});
  if(!response.ok)throw Error('方案对比文件无法读取');
  const result=await response.json();
  return {chosen,comparison,arrays,result};
}

async function forecasts(ctx, jobs) {
  if(!jobs.length)return null;
  const outcome=await readPublishedComparison(ctx,jobs.find(j=>j.id===ctx.options.rcResult)||jobs[0]);
  if(!outcome)return null;
  const {chosen,comparison,arrays,result}=outcome;
  const colors=['#255B81','#228675','#B5722F','#8D557C','#546E7B'];
  const series=result.trials.filter(t=>t.days).slice(0,8);
  if(result.selected!==null && result.selected>=8 && result.trials[result.selected]?.days)
    series.push(result.trials[result.selected]);
  const days=[...new Set(series.flatMap(t=>t.days))].sort((a,b)=>a-b);
  function interpolation(t,prop,x) {
    const last=t.days.length-1;
    if(x<t.days[0]||x>t.days[last]) return null;
    let a=0,b=last;
    while(b-a>1) {const c=(a+b)>>1;if(t.days[c]<=x) a=c;else b=c;}
    if(a===b||x===t.days[a]) return t[prop][a];
    return t[prop][a]+(t[prop][b]-t[prop][a])*(x-t.days[a])/(t.days[b]-t.days[a]);
  }
  const data=days.map(day=>({day,...Object.fromEntries(series.flatMap((t,i)=>[
    [`oil${i}`,interpolation(t,'oil_sm3',day)],[`p${i}`,interpolation(t,'mean_pressure_MPa',day)]]))}));
  const scenarioIds=chosen.request?.config?.scenario_ids ?? [];
  const lines=prefix=>series.map((t,i)=>({key:prefix+i,label:t.name,
    seriesId:result.method==='batch' ? scenarioIds[result.trials.indexOf(t)] ?? t.name : `${chosen.id}:${t.name}`,
    color:colors[i%colors.length]}));
  const scope={x:'day',xLabel:'预测时间 (d)'};
  return panel('开发方案计算成果',stack(
    pf('成果任务',select(jobs.map(x=>[x.id,x.id]),chosen.id,x=>ctx.update({rcResult:x}),'成果任务')),
    kv([['Restart 截止 (d)',result.cutoff_day],['推荐方案',result.trials[result.selected]?.name??'—'],
      ['推荐独立复算',result.independent ? '已通过' : '—']]),
    table(['方案','累计产油 (sm³)','累计注水 (sm³)','累计注气 (sm³)','目标函数','约束检查','搜索'],result.trials.map(t=>[
      t.name,fmt(t.produced_sm3?.oil),fmt(t.injected_sm3?.water),fmt(t.injected_sm3?.gas),fmt(t.objective),
      t.feasible?'通过':t.reason||t.violations?.join('、'),({initial_sample:'初始采样',gaussian_process_expected_improvement:'高斯过程',feasibility_search:'可行域采样'})[t.search]??'并行预测'])),
    series.length?chart('累计产油对比',data,lines('oil'),{...scope,yLabel:'sm³'}):null,
    series.length?chart('孔隙体积加权压力',data,lines('p'),{...scope,yLabel:'MPa'}):null,
    row(downloadLink(ctx,'导出方案 JSON',`/artifacts/${pathID(comparison.id)}/download`,null,'comparison.json'),
      downloadLink(ctx,'导出方案数值与井控',`/artifacts/${pathID(arrays.id)}/download`,null,'scenarios.zip'))));
}

export async function planWorkspace(ctx, tab) {
  if(!ctx.model?.scientific_type) return null;
  const [available, jobs]=await Promise.all([
    ctx.get(`/models/${pathID(ctx.model.id)}/restarts`,{project_id:ctx.project.id}),ctx.get('/jobs',{project_id:ctx.project.id})]);
  const entries=available.items;
  if(!entries.length) return panel('开发方案',text('请选择已保存 Restart 状态的模型。'));
  const restart=entries.find(x=>x.job_id===ctx.options.rcRestart)||entries[0];
  const modeled=await ctx.get(`/models/${pathID(ctx.model.id)}/scientific`,{project_id:ctx.project.id});
  const wells=Object.values(modeled.objects||{}).filter(x=>x.marker==='首个登记完井点').map(x=>x.well);
  const scenarios=(await ctx.get(`/projects/${pathID(ctx.project.id)}/scenarios`)).items.filter(x=>x.rc_plan&&x.model_id===ctx.model.id&&x.source_job_id===restart.job_id);
  ctx.onPlanDetails?.({restart,scenarios,wells});
  const selected=new Set();
  const pick=scenarios.map(p=>{const check=el('input',{type:'checkbox','aria-label':`选择方案 ${p.name}`});
    check.onchange=()=>{if(check.checked) selected.add(p.id);else selected.delete(p.id);};return check;});
  const launch=mode=>{
    const items=scenarios.filter(p=>selected.has(p.id));
    if(!items.length||mode==='bayes'&&items.length!==1){ctx.notify(mode==='bayes'?'请选择一个优化基础方案':'请选择待预测方案',true);return;}
    orderConfig(ctx,mode,items,wells);
  };
  return stack(panel('Restart 与方案版本',stack(
    row(pf('历史截止状态',select(entries.map(e=>[e.job_id,`${e.job_id} · ${fmt(e.cutoff)} d`]),restart.job_id,x=>ctx.update({rcRestart:x}),'历史截止状态')),
      writable(ctx)?btn('创建开发方案',()=>formScenario(ctx,restart,wells)):null),
    table(['选择','方案','版本','预测天数','井控事件','管理'],scenarios.map((p,i)=>[pick[i],p.name,p.version,p.rc_plan.days,p.rc_plan.events.length,
      row(btn('复制',()=>formScenario(ctx,restart,wells,p)),btn('修改',()=>formScenario(ctx,restart,wells,p,true)))])),
    writable(ctx)?row(btn('并行预测',()=>launch('batch'),{kind:'primary'}),btn('设置贝叶斯优化',()=>launch('bayes'))):null)),
    ctx.rcModern?null:await forecasts(ctx,jobs.items.filter(j=>j.status==='succeeded'&&j.model_id===ctx.model.id&&j.engine_id.startsWith('seismic_nodsim.rc_plans_'))));
}

export function importedSeismic(ctx) {
  const attr=select(roles.slice(0,4),'fracture',()=>redraw(true),'地震属性');
  const axis=select([['0','Inline'],['1','Crossline'],['2','深度切片']],'2',()=>redraw(true),'剖面方向');
  const index=num('',{min:0,step:1,'aria-label':'切片索引'});
  const info=text('');
  const holder=el('div',{class:'stack'});
  let request=0;
  async function redraw(center=false) {
    const token=++request;
    try {
      const image=await ctx.get(`/models/${pathID(ctx.model.id)}/attribute`,{project_id:ctx.project.id,role:attr.value,axis:axis.value,
         ...(center||index.value===''?{}:{index:index.value})});
      if(token!==request) return;
      const array=image.values;
      const values=array.flat();
      const min=Math.min(...values),max=Math.max(...values);
      const scale=max-min||1;
      const canvas=el('canvas',{'aria-label':'地震属性原值切片'});
      canvas.width=array[0].length;
      canvas.height=array.length;
      canvas.style.width='min(100%, 560px)'; canvas.style.imageRendering='pixelated';
      const graphics=canvas.getContext('2d');
      const pixels=graphics.createImageData(canvas.width,canvas.height);
      for(let i=0;i<values.length;i++) {
        const u=(values[i]-min)/scale;
        pixels.data.set([25+211*u,58+146*u,92+40*u,255],i*4);
      }
      graphics.putImageData(pixels,0,0);
      holder.replaceChildren(canvas);
      info.textContent=`原网格 ${image.shape.join(' × ')} · 切片 ${image.position} · 蓝低黄高 ${fmt(min)}–${fmt(max)}`;
      index.value=image.position; index.max=image.shape[Number(axis.value)]-1;
    } catch(e) { if(!ctx.signal.aborted) ctx.notify(why(e),true); }
  }
  redraw(true);
  return panel('新区块属性切片',stack(row(pf('属性',attr),pf('切片方向',axis),pf('索引',index),btn('读取切片',()=>redraw())),info,holder));
}
