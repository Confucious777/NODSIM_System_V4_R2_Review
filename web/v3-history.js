import { btn, details, div, el, empty, exportCSV, exportJSON, field, fmt, kv, row, select, stack, table, text } from './ui-core.js';
import { downloadLink } from './ui-workspace.js';
import { chart } from './ui-plots.js';
import { fitMatrix, liquidFitRows, withIntervalBreaks } from './ui-history-plots.js';
import { uncertaintyWorkbench } from './v3-uncertainty.js';
import { historyStyle } from './v3-theme.js';
import { compareModelParameters } from './v3-model-comparison.js';
import { modelData } from './v3-science.js';
import { historyHealthView } from './v3-history-review.js';

const eligible = new Set(['seismic_nodsim.s03_history','seismic_nodsim.history96']);
const displayWells = (data) => [...new Set(data.rows.filter(r=>['oil_rate','water_rate','gas_rate'].includes(r.kind)).map(r=>r.location))];

async function noWork(ctx,id) {
  const {configurationButton}=await import('./ui-s03.js');
  const configuration=ctx.model?.scientific_type && !['s04_field_prior','s03_posterior'].includes(ctx.model.scientific_type)
    ? configurationButton(ctx,'history') : null;
  const actions=[];
  if(configuration) actions.push(configuration);
  else if(id==='32')actions.push(el('button',{class:'btn primary',disabled:true},'提交拟合'));
  if(ctx.model?.scientific_type==='s04_field_prior') {
    const {reviewDownload}=await import('./ui-field-review.js');
    actions.push(reviewDownload(ctx,'independent_observations'));
  }
  return {body:empty(id==='32'?'所选版本尚无拟合配置':'所选模型尚无历史拟合成果',
    '使用可追溯的独立观测和模型版本。英买工程正演可在模拟模块查看。','history'),actions,
    results:kv([['所选模型',ctx.model?.name],['可用成果',null]]),status:'未计算'};
}

async function fittingInputs(ctx) {
  const initial=await noWork(ctx,'32');
  const jobs=ctx.data.jobs.filter(item=>item.model_id===ctx.model?.id&&item.engine_id==='seismic_nodsim.s03_history');
  if(!jobs.length)return initial;
  const selected=jobs.find(item=>item.id===ctx.options.job)??jobs[0];
  const task=await ctx.get(`/jobs/${selected.id}`,{project_id:ctx.project.id});
  if(task.model_id!==ctx.model.id)return initial;
  const input=task.request?.config;
  if(!input?.observations||!input.groups)return initial;
  const describe=()=>kv([['任务',task.id],['模型',task.model_id],['状态',task.status],['源配置摘要',task.request_hash],
    ['集合规模',input.fit?.members],['CPU 进程',input.fit?.workers],['同化次数',input.fit?.iterations],
    ['观测条数',input.observations.length],['参数组数',input.groups.length]]);
  return {...initial,body:stack(el('h3',{},'已提交拟合配置'),describe(),
    text('打开配置对话框可准备新的拟合任务。')),
    side:field('任务配置',select(jobs.map(item=>[item.id,item.id]),task.id,job=>ctx.update({job}),'拟合配置任务')),
    status:'已登记任务配置',resultTabs:{
      '观测权重':()=>table(['位置','指标','时间 (d)','观测值','观测标准差','单位'],input.observations.slice(0,250).map(record=>[
        record.location,record.kind,record.day,record.value,record.sigma,record.unit
      ])),'参数上下界':()=>table(['参数组','参数','下界','上界','对数标准差'],input.groups.map(group=>[
        group.name,group.kind,group.lower,group.upper,group.log_std
      ])),'配置检查':describe,
    },actions:[...initial.actions,btn('查看来源任务',()=>ctx.next('v3/44',{job:task.id}))]};
}

export async function historyScene(ctx,id) {
  if(id==='32')return fittingInputs(ctx);
  const jobs=(await ctx.get('/jobs',{project_id:ctx.project.id})).items.filter(j=>j.status==='succeeded'&&eligible.has(j.engine_id)&&
    (j.model_id===ctx.model?.id||j.id===ctx.model?.source_job_id));
  if(!jobs.length)return noWork(ctx,id);
  const current=jobs.find(j=>j.id===ctx.options.job)||jobs[0];
  const read=(scientific,params={})=>ctx.get(`/jobs/${current.id}/view`,{scientific,project_id:ctx.project.id,...params});
  const data=await read('history');
  const wells=displayWells(data);
  const selected=wells.includes(ctx.options.well) ? ctx.options.well : wells[0];
  const chooseJob=field('拟合任务',select(jobs.map(j=>[j.id,j.id]),current.id,v=>ctx.update({job:v,well:null,fitDays:null,fitWells:null,uncertaintyPeriod:null}),'拟合任务'));
  const selector=field('井名',select(wells.map(w=>[w,w]),selected,v=>ctx.update({well:v}),'拟合井'));
  const runs=kv([['计算任务',current.id],['来源模型',current.model_id],['历史截止 (d)',data.summary.history_end],['数据性质',data.summary.scope||ctx.model?.data_kind]]);
  const actions=[downloadLink(ctx,'导出成果清单',`/jobs/${current.id}/manifest`)];
  const ensembleSummary=()=>stack(text('参数组对数倍率分位数（无量纲）'),
    table(['参数组','先验 P05','先验 P50','先验 P95','后验 P05','后验 P50','后验 P95'],data.groups.map((g,i)=>[
      g.name??g.id??i,...data.bands.prior.map(p=>p[i]),...data.bands.posterior.map(p=>p[i])])));
  const audit=()=>{
    const rows=data.audit??[];
    const columns=Array.from(new Set(rows.flatMap(row=>Object.keys(row))));
    return table(columns,rows.slice(0,100).map(row=>columns.map(name=>row[name])),{message:'该任务暂无登记的同化迭代'});
  };
  const scores=()=>{
    const keyOf=row=>JSON.stringify([row.location,row.kind,row.period]);
    const bySeries=new Map();
    for(const row of data.rows) {
      if(!Number.isFinite(row.value))continue;
      const key=keyOf(row);
      if(!bySeries.has(key))bySeries.set(key,[]);
      bySeries.get(key).push(row);
    }
    function statistics(entry) {
      const samples=bySeries.get(keyOf(entry))??[];
      const paired=samples.filter(row=>Number.isFinite(row[`${entry.stage}_mean`]));
      const unit=paired[0]?.unit;
      if(paired.length!==entry.count||paired.length<2)return {unit,rSquared:null};
      const mean=paired.reduce((sum,row)=>sum+row.value,0)/paired.length;
      const variance=paired.reduce((sum,row)=>sum+(row.value-mean)**2,0);
      const residual=paired.reduce((sum,row)=>sum+(row.value-row[`${entry.stage}_mean`])**2,0);
      return {unit,rSquared:variance>0?1-residual/variance:null};
    }
    const bars=new Map();
    const errors=data.errors??[];
    for(const entry of errors) {
      if(entry.location!==selected || entry.period!=='history' || !['prior','posterior'].includes(entry.stage)
        || !Number.isFinite(entry.normalized_rmse))continue;
      if(!bars.has(entry.kind))bars.set(entry.kind,{indicator:entry.kind});
      bars.get(entry.kind)[entry.stage]=entry.normalized_rmse;
    }
    const stats=table(['井或节点','指标','时段','状态','样点','单位','RMSE','MAE','R²'],errors.map(row=>{
      const {unit,rSquared}=statistics(row);
      return [row.location,row.kind,row.period,row.stage,row.count,unit,row.rmse,row.mae,rSquared];
    }));
    if(!bars.size)return stats;
    const errorPlot=chart('先验与后验归一化误差',[...bars.values()],[
      {key:'prior',label:'先验',v3Color:historyStyle.prior},{key:'posterior',label:'后验',v3Color:historyStyle.posterior}
    ],{x:'indicator',xLabel:'指标',yLabel:'归一化 RMSE',category:true,bars:true,small:true,
      source:{源任务:current.id,模型:current.model_id,井名:selected,区间:'历史同化期'}});
    return stack(details('查看先验和后验误差图',errorPlot),stats);
  };
  const observations=()=>table(['井','指标','模拟日','原值','单位','观测标准差','使用状态'],(data.observations??[])
    .filter(row=>!selected||row.location===selected).slice(0,250).map(row=>[
      row.location,row.kind,row.day,row.value,row.unit,row.sigma,row.status
    ]));
  const forecast=()=>{
    const rows=data.rows.filter(row=>row.location===selected&&['holdout','prediction','forecast'].includes(row.period));
    if(!rows.length)return empty('该任务未发布独立预测时段','全历史拟合使用实际有效观测。可运行独立预测任务查看预测成果。');
    return table(['模拟日','井','指标','单位','观测','后验均值','时段'],rows.slice(0,250).map(row=>[
      row.day,row.location,row.kind,row.unit,row.value,row.posterior_mean,row.period
    ]));
  };
  let body, inverseControls, fitControls, uncertaintyControls;
  const resultTabs={
    '33':{'拟合指标':scores,'观测明细':observations,'迭代日志':audit},
    '34':{'参数变化':()=>empty('后验模型尚未登记'),'反演日志':()=>stack(audit(),ensembleSummary())},
    '35':{'集合健康度':async()=>historyHealthView(await read('history_health')),'参数分布':ensembleSummary,'盲预测':forecast},
  }[id];
  if(id==='33') {
    const many=ctx.options.multi ?? true;
    const chosenWells=new Set(ctx.options.fitWells??wells.slice(0,8));
    const plotted=many?wells.filter(well=>chosenWells.has(well)):wells.filter(well=>well===selected);
    const labels={liquid_rate:'日产液',oil_rate:'日产油',water_rate:'日产水',gas_rate:'日产气'};
    const pickedMetrics=new Set(ctx.options.fitMetrics??['liquid_rate','oil_rate','water_rate']);
    const metrics=Object.entries(labels).filter(([key])=>pickedMetrics.has(key));
    const availableDays=[...new Set(data.rows.map(row=>row.day).filter(Number.isFinite))].sort((a,b)=>a-b);
    const range=ctx.options.fitDays??[availableDays[0],availableDays.at(-1)];
    const dayChoices=availableDays.map(day=>[day,`${fmt(day)} d`]);
    const start=select(dayChoices,range[0],null,'拟合时间起点');
    const end=select(dayChoices,range[1],null,'拟合时间终点');
    const apply=btn('应用拟合时间范围',()=>{
      const times=[Number(start.value),Number(end.value)];
      if(times[0]>times[1])return ctx.notify('拟合时间终点需晚于起点。',true);
      ctx.update({fitDays:times});
    },{disabled:!availableDays.length});
    function checkboxes(list,selected,key,prefix) {
      return list.map(([value,name])=>{
        const check=el('input',{type:'checkbox',checked:selected.has(value),'aria-label':`${prefix} ${name}`});
        check.onchange=()=>{
          if(check.checked)selected.add(value);else selected.delete(value);
          ctx.update({[key]:[...selected]});
        };
        return el('label',{class:'v3-scheme-check'},check,name);
      });
    }
    fitControls=stack(el('fieldset',{},el('legend',{},'显示指标'),checkboxes(Object.entries(labels),pickedMetrics,'fitMetrics','显示拟合指标')),
      many?details('井组设置',stack(checkboxes(wells.map(well=>[well,well]),chosenWells,'fitWells','显示井'))):null,
      row(field('时间起点',start),field('时间终点',end)),apply);
    const plots=[];
    const cursor=text('在任一图中选取时间可联动当前井组。');
    const now={x:'day',xLabel:'模拟时间 (d)',small:true,fromZero:true,shade:data.summary.mode==='all_history'?undefined:data.summary.history_end,
      xRange:range.every(Number.isFinite)&&range[0]<range[1]?range:undefined,
      source:{模型:current.model_id,源任务:current.id,数据性质:data.summary.scope||ctx.model?.data_kind},onPick:record=>{
        if(!Number.isFinite(record.day))return;
        cursor.textContent=`同一模拟时刻 ${fmt(record.day)} d`;
        plots.forEach(plot=>plot._chart?.cursorAt(record.day));
      }};
    const series=[{key:'value',label:'观测',pointsOnly:true,v3Color:historyStyle.observed},{key:'prior_mean',label:'先验',dash:'6 4',v3Color:historyStyle.prior},
      {key:'posterior_mean',label:'后验',v3Color:historyStyle.posterior}];
    const selectedRows=[...data.rows,...liquidFitRows(data.rows)].filter(row=>
      row.day>=range[0]&&row.day<=range[1]&&plotted.includes(row.location)&&pickedMetrics.has(row.kind));
    actions.push(btn('导出拟合矩阵原值 CSV',()=>exportCSV(`拟合矩阵-${current.id}`,[
      'project_id','model_id','job_id','scope','well','metric','day','start_day','date','unit','period',
      'observed','prior_mean','posterior_mean','row_id','oil_row_id','water_row_id',
    ],selectedRows.map(row=>[ctx.project.id,current.model_id,current.id,now.source.数据性质,row.location,row.kind,row.day,
      row.start_day,row.date,row.unit,row.period,row.value,row.prior_mean,row.posterior_mean,row.row_id,row.oil_row_id,row.water_row_id])),
    {disabled:!selectedRows.length}));
    const view=plotted.map(well=>div('v3-fit-row',el('h3',{},well),div('v3-fit-plots',metrics.map(([field,label])=>{
      const rows=selectedRows.filter(r=>r.location===well&&r.kind===field);
      if(!rows.length)return empty(`${label}暂无有效记录`);
      const plot=chart(`${well} · ${label}`,withIntervalBreaks(rows),series,{...now,yLabel:rows[0].unit,
        source:{...now.source,指标:label,井名:well,...(field==='liquid_rate'?{口径:'同期同井同单位日产油与日产水之和'}:{})}});
      plots.push(plot);
      return plot;
    }))));
    body=stack(row(btn(many?'仅查看所选井':'展开多井',()=>ctx.update({multi:!many})),text(`所选 ${plotted.length} 口井`),
      now.source.数据性质==='synthetic'?text('合成验收算例'):null),cursor,
      plotted.length&&metrics.length?view:empty('请选择井组及显示指标'),
      !many&&selected&&metrics.length?details('有效区间及累计拟合',fitMatrix(selected,selectedRows,null,data.summary,
        {indicators:metrics.map(([kind,label])=>[kind,label.slice(2)]),xRange:range,source:now.source})):null);
  } else if(id==='34') {
    const rear=ctx.data.models.find(m=>m.source_job_id===current.id&&['seismic_posterior','s03_posterior'].includes(m.scientific_type));
    if(!rear)body=empty('后验模型尚未登记在本项目');
    else {
      const [a,b]=await Promise.all([modelData(ctx,current.model_id),modelData(ctx,rear.id)]);
      const comparison=compareModelParameters(ctx,a,b,['先验','后验']);
      body=comparison.body;
      inverseControls=comparison.controls;
      actions.push(comparison.exportControl);
      resultTabs['参数变化']=comparison.resultRows;
      resultTabs['节点映射']=()=>stack(comparison.summary(),comparison.resultRows());
      actions.push(btn('打开后验版本',()=>ctx.pickVersion(rear.id)));
    }
  } else {
    const members=selected ? await read('history_members',{well:selected}) : null;
    const uncertainty=uncertaintyWorkbench(ctx,members,data.summary,current,read);
    if(uncertainty.iterationResults)resultTabs['迭代分位']=uncertainty.iterationResults;
    body=uncertainty.body;
    uncertaintyControls=uncertainty.controls;
    if(uncertainty.action)actions.push(uncertainty.action);
  }
  return {body,side:stack(chooseJob,id==='34'?inverseControls:selector,fitControls,uncertaintyControls,runs),results:id==='35'?ensembleSummary():runs,resultTabs,actions,status:'已发布拟合成果'};
}
