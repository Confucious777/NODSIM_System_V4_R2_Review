import { btn, details, div, el, empty, exportJSON, field, fmt, kv, number, row, select, stack, table, text } from './ui-core.js';
import { downloadLink, input, writable } from './ui-workspace.js';
import { chart } from './ui-plots.js';
import { readCSV } from './ui-tabular.js';

const production = [['oil', '油量'], ['water', '水量'], ['gas', '气量']];
const fieldInjection = [['inject_water_rate', '注水量'], ['inject_gas_rate', '注气量']];
const dayMillis = 86400000;
const calendarTime = value => /^\d{4}-\d{2}-\d{2}(?:[T ].*)?$/.test(value ?? '') ? Date.parse(value) : NaN;
const positiveSeries = ['A', 'B', 'C'];
const isoDate = millis => new Date(millis).toISOString().slice(0, 10);

export async function productionDynamics(ctx) {
  const model = ctx.model;
  const binding = model?.scientific_type === 's04_field_prior' && model.artifact_bindings?.engineering_control_trace;
  const assets = ctx.data.assets.filter(item => ['production', 'injection'].includes(item.role) && item.format === 'csv' && item.status === 'validated');
  const options = [ ...(binding ? [['engineering', 'tNavigator 工程井史']] : []), ...assets.map(item => [item.id, item.name]) ];
  const current = options.find(([key]) => key === ctx.options.dynamicSource) ?? options[0];
  const sourceControl = field('数据来源', select(options, current?.[0], dynamicSource => ctx.update({
    dynamicSource, dynamicRole: null, dynamicWells: null, dynamicWell: null, dynamicRange: null, dynamicMetric: null,
  }), '动态数据来源'));
  const importAction = writable(ctx) ? btn('导入动态', async () => {
    const {assetForm} = await import('./ui-management.js');
    if (!ctx.signal.aborted) assetForm(ctx, 'production');
  }, {kind: 'primary'}) : null;
  if (!current) return {body:empty('当前项目暂无登记的注采动态'),side:sourceControl,actions:[importAction],status:'缺少资料'};
  const engineering = current[0] === 'engineering';
  const asset = assets.find(item => item.id === current[0]);
  const path = engineering ? `/models/${encodeURIComponent(model.id)}/field-files/engineering_control_trace`
    : `/assets/${encodeURIComponent(asset.id)}/download`;
  const params = {project_id: ctx.project.id};
  const response = await fetch(ctx.url(path, params), {signal:ctx.signal});
  if (!response.ok) throw Error(`注采数据读取失败 HTTP ${response.status}`);
  const parsed = readCSV(await response.text());
  const rows = engineering ? parsed.rows : parsed.rows.map(record => Object.fromEntries(
    parsed.columns.map((key,index) => [asset.qc?.columns?.[index] ?? key.trim().toLowerCase(), record[key]])));
  const role = engineering ? (ctx.options.dynamicRole === 'injection' ? 'injection' : 'production') : asset.role;
  const unit = engineering ? 'sm³/d' : asset.unit;
  const metrics = role === 'production' ? production : engineering ? fieldInjection : [['rate','注入量']];
  const source = engineering ? {id:model.id, name:'tNavigator 工程井史', file:binding.relative_path, sha256:binding.sha256}
    : {id:asset.id, name:asset.name, sha256:asset.sha256, kind:asset.data_kind};
  const records = (engineering ? rows.filter(record => record.role === role) : rows).map((record,index) => {
    const time = String(record.date ?? record.time ?? '').trim();
    const values = Object.fromEntries(metrics.map(([key]) => [key, engineering && role === 'injection'
      ? (record.mode === key ? number(record.target) : null) : number(record[key])]));
    return {line:record.line ?? index + 2, well:record.well?.trim(), time, state:(record.state ?? record.status ?? '').trim().toUpperCase() || null,
      mode:record.mode ?? null, values};
  });
  const wells = [...new Set(records.map(item => item.well).filter(Boolean))].sort();
  const scope = ['single','group','field'].includes(ctx.options.dynamicScope) ? ctx.options.dynamicScope : 'single';
  const selectedWell = wells.includes(ctx.options.dynamicWell) ? ctx.options.dynamicWell : wells[0];
  const group = Array.isArray(ctx.options.dynamicWells) ? ctx.options.dynamicWells.filter(well => wells.includes(well)) : wells.slice(0,2);
  const selected = scope === 'field' ? wells : scope === 'group' ? group : wells.filter(well => well === selectedWell);
  const selectedSet = new Set(selected);
  const modeControl = select([['single','单井'],['group','井组合计'],['field','全区合计']],scope,
    dynamicScope=>ctx.update({dynamicScope}),'动态汇总范围');
  const groupControl = el('select', {multiple:true,size:Math.min(5,wells.length || 2),'aria-label':'动态井组'},
    wells.map(well=>el('option',{value:well,selected:group.includes(well)},well)));
  groupControl.onchange = () => ctx.update({dynamicWells:Array.from(groupControl.selectedOptions,option=>option.value)});
  const sorted = records.filter(record => selectedSet.has(record.well));
  const useCalendar = records.some(item => Number.isFinite(calendarTime(item.time)));
  const timestamps = sorted.map(record => {
    const t = useCalendar ? calendarTime(record.time) : number(record.time);
    return {record,t:Number.isFinite(t) ? t : null};
  });
  const times = timestamps.map(item => item.t).filter(Number.isFinite);
  const earliest = times.reduce((a,b)=>Math.min(a,b),Infinity);
  const latest = times.reduce((a,b)=>Math.max(a,b),-Infinity);
  const defaultFrom = times.length ? (useCalendar ? isoDate(earliest) : earliest) : '';
  const defaultTo = times.length ? (useCalendar ? isoDate(latest) : latest) : '';
  const from = input(ctx.options.dynamicRange?.[0] ?? defaultFrom,useCalendar?'date':'number',{'aria-label':'动态起始日期',step:'any'});
  const to = input(ctx.options.dynamicRange?.[1] ?? defaultTo,useCalendar?'date':'number',{'aria-label':'动态结束日期',step:'any'});
  const bound = value => !value ? null : useCalendar ? calendarTime(value) : number(value);
  const earlier = bound(from.value);
  const later = bound(to.value);
  const inRange = (t) => t!=null && (earlier==null||t>=earlier) && (later==null||(useCalendar?t<later+dayMillis:t<=later));
  const filtered = timestamps.filter(item=>item.t==null ? !ctx.options.dynamicRange : inRange(item.t));
  const currentMetric = metrics.some(([key])=>key===ctx.options.dynamicMetric) ? ctx.options.dynamicMetric : 'all';
  const visible = metrics.filter(([key])=>currentMetric==='all'||key===currentMetric);
  const timesByMetric = new Map(visible.map(([key])=>[key,new Map()]));
  for(const {record,t} of filtered) {
    if(t==null) continue;
    for(const [key, byTime] of timesByMetric) {
      if(engineering&&role==='injection'&&record.mode!==key) continue;
      if(!byTime.has(t))byTime.set(t,new Map());
      const byWell=byTime.get(t);
      if(!byWell.has(record.well))byWell.set(record.well,[]);
      byWell.get(record.well).push(record);
    }
  }
  const points = Object.fromEntries(Array.from(timesByMetric,([key,byTime])=>[key,
    [...byTime.entries()].sort(([a],[b])=>a-b).map(([time, byWell])=>{
      const unique=[...byWell.values()].filter(items=>items.length===1).map(items=>items[0]);
      const values=unique.map(item=>item.values[key]).filter(Number.isFinite);
      const displayTime=useCalendar ? new Date(time).toISOString().replace(/T00:00:00\.000Z$/,'') : time;
      return {time:displayTime,x:useCalendar?(time-earliest)/dayMillis:time,count:values.length,total:selected.length,
        value:values.length===selected.length&&selected.length ? values.reduce((sum,value)=>sum+value,0) : null};
    })]));
  const plots = visible.map(([key,label])=>{
    const data=points[key];
    const title=`${selected.length===1?selected[0]:'所选井合计'} · ${label}`;
    if(!data.some(item=>Number.isFinite(item.value))) {
      return empty(title,selected.length>1?'所选范围内无同一时刻覆盖全部井的有效记录。':'所选范围内没有此变量的有效记录。');
    }
    const stride=Math.max(1,Math.ceil(data.length/850));
    const sampled=data.filter((item,index)=>index%stride===0||index===data.length-1||
      ((index===0||data[index-1].value==null)!==(item.value==null))||
      (index+1<data.length&&(data[index+1].value==null)!==(item.value==null)));
    return chart(title,sampled,
      [{key:'value',label,pointsOnly:true,area:false,seriesId:positiveSeries[metrics.findIndex(([metric])=>metric===key)]}],{
        x:'x',xLabel:useCalendar?`自 ${defaultFrom} 起 (d)`:'登记时间',yLabel:unit,source:{来源:source.name,摘要:source.sha256}});
  });
  const selection=filtered.map(item=>item.record);
  const detail=stack();
  const pageSize=50;
  function showRecords(offset) {
    const subset=selection.slice(offset,offset+pageSize);
    detail.replaceChildren(text(`${subset.length?offset+1:0}–${offset+subset.length} / ${selection.length} 条原始记录`),
      table(['源行','井','记录时间','状态','原控制方式',...metrics.map(([,label])=>`${label} (${unit})`)],
        subset.map(item=>[item.line,item.well,item.time,item.state,item.mode,...metrics.map(([key])=>item.values[key])])),
      row(btn('上一页',()=>showRecords(offset-pageSize),{disabled:offset===0}),
        btn('下一页',()=>showRecords(offset+pageSize),{disabled:offset+pageSize>=selection.length})));
  }
  showRecords(0);
  const apply = btn('应用时间范围',()=>{
    const a=bound(from.value),b=bound(to.value);
    if(a!=null&&b!=null&&a>b)return ctx.notify('结束时间须晚于或等于起始时间。',true);
    ctx.update({dynamicRange:[from.value,to.value]});
  });
  const where=stack(sourceControl,
    engineering?field('工程动态类别',select([['production','生产'],['injection','注入']],role,dynamicRole=>ctx.update({
      dynamicRole,dynamicMetric:null,dynamicWells:null,dynamicWell:null,dynamicRange:null,
    }),'工程动态类别')):null,
    field('汇总范围',modeControl),scope==='single'?field('筛选井',select(wells,selectedWell,dynamicWell=>ctx.update({dynamicWell}),'筛选井')):null,
    scope==='group'?field('井组',groupControl):null,
    field('显示变量',select([['all','全部变量'],...metrics],currentMetric,dynamicMetric=>ctx.update({dynamicMetric}),'动态显示变量')),
    field(useCalendar?'起始日期':'起始时间',from),field(useCalendar?'结束日期':'结束时间',to),apply,
    kv([['所选井',selected.length],['登记单位',unit],['记录数',selection.length],
      ...visible.map(([key,label])=>[`${label}有效时刻`,`${points[key].filter(point=>point.value!=null).length} / ${points[key].length}`])]));
  const qc = () => stack(kv([['原始时间待核实',timestamps.filter(item=>item.t==null).length]]),
    table(['原始字段','缺失','真零','关井'],metrics.map(([key])=>{
      const subset=engineering&&role==='injection' ? selection.filter(item=>item.mode===key) : selection;
      return [key,subset.filter(item=>item.values[key]==null).length,
        subset.filter(item=>item.values[key]===0&&item.state!=='SHUT').length,subset.filter(item=>item.state==='SHUT').length];
    })),text('缺失按原始空白字段统计。关井取登记状态。'));
  return {
    body:stack(text(engineering?'来源为 tNavigator 工程井史。井组合计要求同一时刻各井均有唯一数值记录。':'来源为项目登记的工程表。井组合计要求同一时刻各井均有唯一数值记录。'),
      selected.length ? div('v3-charts',plots) : empty('请选择要查看的井')),
    side:where,status:'已登记工程动态',
    actions:[importAction,downloadLink(ctx,'下载工程原表',path,params),btn('导出当前动态',()=>exportJSON('注采动态',{
      source,role,unit,wells:selected,range:[from.value,to.value],scope,points,records:selection,
    }))],
    resultTabs:{'动态数据表':detail,'缺失记录':qc,'导入日志':()=>stack(kv([
      ['来源',source.name],['文件',source.file],['SHA-256',source.sha256],['登记记录数',records.length],['单位',unit],
    ]),asset?details('项目校验记录',kv(Object.entries(asset.qc??{}))):null)},
  };
}
