import { btn, empty, exportCSV, exportJSON, field, kv, select, stack, table, text } from './ui-core.js';
import { downloadLink, input } from './ui-workspace.js';
import { modelData, viewerGroup } from './v3-science.js';
import { tokens } from './v3-tokens.js';

const phaseLabels = {oil:'油相',water:'水相',gas:'气相'};
const mechanisms = {
  flow: {label:'主流动', statistic:'main', parameter:'Tflow', name:'主流动传导系数 Tflow'},
  exchange: {label:'介质交换', statistic:'exchange', parameter:'Tex', name:'介质交换系数 Tex'},
};
const conductionUnit = 'm³/(d·MPa)';
const toRgb = color => [1,3,5].map(i=>parseInt(color.slice(i,i+2),16)/255);

function ramp(stops,max,value) {
  const t=(max ? Math.max(0,Math.min(1,value/max)) : 0)*(stops.length-1);
  const low=Math.min(Math.floor(t),stops.length-2);
  const a=toRgb(stops[low]);
  const b=toRgb(stops[low+1]);
  return a.map((v,i)=>v+(b[i]-v)*(t-low));
}

function diagnosticRows(data,network,phase) {
  const pairs=new Map(data.edge_throughput.map(record=>[`${record.a}:${record.b}`,record]));
  if(pairs.size!==data.edge_throughput.length)throw Error('工程统计存在重复连接。');
  return network.scene.layers.filter(layer=>Object.hasOwn(mechanisms,layer.name)).flatMap(layer=>{
    const kind=layer.name;
    const spec=mechanisms[kind];
    return layer.ids.map(id=>{
      const object=network.objects[id];
      const record=pairs.get(object?.link_key);
      const value=record?.[`${spec.statistic}_total_abs_${phase}_sm3`];
      const conductance=object?.[spec.parameter];
      if(object?.type!==kind||!Number.isFinite(value)||value<0||!Number.isFinite(conductance)||conductance<=0||
        object.units!=='m3/(day*MPa)')throw Error('连接统计、传导系数或单位与已登记网络不一致。');
      return {id,kind,spec,value,conductance};
    });
  }).sort((a,b)=>b.value-a.value||a.id.localeCompare(b.id));
}

export async function publishedDiagnostics(ctx, fallback) {
  if(!ctx.model?.engineering_forward)return fallback;
  const job=ctx.data.jobs.find(job=>job.model_id===ctx.model.id&&job.status==='succeeded'&&job.engine_id==='seismic_nodsim.tn_forward');
  if(!job)return fallback;
  const [data,network]=await Promise.all([
    ctx.get(`/jobs/${job.id}/view`,{project_id:ctx.project.id,scientific:'engineering_history'}),modelData(ctx)
  ]);
  const registeredHash=network.model.artifact_bindings?.network?.sha256;
  if(data.model_id!==ctx.model.id||data.job_id!==job.id||!registeredHash||data.network_sha256!==registeredHash)
    throw Error('历史统计的模型、任务或网络摘要不一致。');
  if(data.unit!=='sm³'||data.volume_reference!=='surface')throw Error('工程历史统计的单位或体积基准无效。');
  const phase=Object.hasOwn(phaseLabels,ctx.options.diagnosticPhase)?ctx.options.diagnosticPhase:'oil';
  const mechanism=Object.hasOwn(mechanisms,ctx.options.diagnosticMechanism)?ctx.options.diagnosticMechanism:'all';
  const limit=Number.isFinite(ctx.options.diagnosticMinimum)&&ctx.options.diagnosticMinimum>=0 ? ctx.options.diagnosticMinimum : 0;
  const allRows=diagnosticRows(data,network,phase);
  if(!allRows.length)return fallback;
  const rows=allRows.filter(row=>(mechanism==='all'||mechanism===row.kind)&&row.value>=limit);
  const lookup=new Map(rows.map(row=>[row.id,row]));
  const stops=tokens.continuous.So;
  const label='累计相流量绝对值';
  const max=allRows[0].value;
  network.scene.legend={label:phaseLabels[phase]+label,unit:data.unit,min:0,max,stops};
  for(const layer of network.scene.layers) {
    if(!Object.hasOwn(mechanisms,layer.name))continue;
    const ids=[], xyz=[], colors=[];
    for(const [index,id] of layer.ids.entries()) {
      const item=lookup.get(id);
      if(!item)continue;
      ids.push(id);
      xyz.push(...layer.xyz.slice(6*index,6*index+6));
      const color=ramp(stops,max,item.value);
      colors.push(...color,...color);
    }
    Object.assign(layer,{ids,xyz,colors});
  }
  network.scene.layers=network.scene.layers.filter(layer=>layer.ids?.length);
  if(!rows.length) delete network.scene.legend;
  const selection=stack(text('点选三维对象或结果表记录查看数值。'));
  selection.classList.add('v4-throughput-selection');
  function pick(id) {
    const row=lookup.get(String(id));
    if(!row)return;
    selection.dataset.selectedEdge=row.id;
    selection.replaceChildren(kv([['对象',row.id],['类型',row.spec.label],
      [`${label} (${data.unit})`,row.value],[`${row.spec.name} (${conductionUnit})`,row.conductance]]),
      btn('查看关联的登记路径',()=>ctx.next('v4/54',{
        pathEvidenceTarget:{kind:'edge',id:row.id},pathFilter:null,pathWell:null,
      }),{kind:'mini'}));
    view.viewers[0]?.selectObjects([[row.kind,[row.id]]]);
  }
  const view=viewerGroup(ctx,[{scene:network.scene}],{pick:hit=>pick(hit.id)});
  const source=()=>kv([['源任务',data.job_id],['模型',data.model_id],['统计时段 (d)',[data.first_day,data.final_day]],
    ['发布数组',data.array_source],['网络摘要',data.network_sha256],['体积基准','地面标准体积']]);
  const resultRows=()=>rows.length ? table(['对象','类型',`${label} (${data.unit})`,'传导参数',`传导系数 (${conductionUnit})`],rows.map(row=>[
    btn(row.id,()=>pick(row.id),{kind:'mini'}),row.spec.label,row.value,row.spec.parameter,row.conductance,
  ])) : empty('所选条件没有匹配的连接');
  const minimum=input(limit,'number',{min:0,step:'any','aria-label':'累计相流量下限'});
  const applyFilter=btn('应用通道筛选',()=>{
    if(minimum.reportValidity())ctx.update({diagnosticMinimum:minimum.value===''?0:Number(minimum.value)});
  });
  const csv=btn('导出通道统计 CSV',()=>exportCSV(`工程通道-${data.job_id}-${phase}-${mechanism}`,[
    'project_id','model_id','job_id','network_sha256','array_source','from_day','to_day','phase','edge_id','connection_type',
    'throughput','unit','volume_reference','conductance_key','conductance','conductance_unit','connection_filter','minimum_throughput',
  ],rows.map(row=>[ctx.project.id,data.model_id,data.job_id,data.network_sha256,data.array_source,data.first_day,data.final_day,
    phase,row.id,row.kind,row.value,data.unit,data.volume_reference,row.spec.parameter,row.conductance,conductionUnit,mechanism,limit])),{disabled:!rows.length});
  const explanation='累计相量按已发布的相流量绝对值和实际时间步积分。传导系数来自同一版本的计算网络。';
  return {body:view.body,status:'已发布工程历史统计',
    side:stack(field('相态',select(Object.entries(phaseLabels),phase,value=>ctx.update({diagnosticPhase:value,diagnosticMinimum:null}),'历史相态')),
      field('连接类型',select([['all','全部'],...Object.entries(mechanisms).map(([key,spec])=>[key,spec.label])],mechanism,
        diagnosticMechanism=>ctx.update({diagnosticMechanism}),'通道连接类型')),
      field(`累计相流量下限 (${data.unit})`,minimum),applyFilter,text(`显示 ${rows.length} / ${allRows.length} 条连接`),selection,source()),
    actions:[...fallback.actions,downloadLink(ctx,'导出成果清单',`/jobs/${job.id}/manifest`),
      btn('导出历史统计',()=>exportJSON('工程历史统计',data)),csv],
    resultTabs:{...fallback.resultTabs,'通道列表':resultRows,'算法说明':()=>stack(text(explanation),source())}};
}
