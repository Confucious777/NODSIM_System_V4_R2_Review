import { btn, div, empty, exportCSV, field, fmt, kv, row, select, stack, table, text } from './ui-core.js';
import { input } from './ui-workspace.js';
import { chart } from './ui-plots.js';
import { controlNames, controlUnit } from './v3-schedule-contract.js';

const pageSize=100;
const shownFields=[['line','原始行'],['date','日期'],['role','登记方向'],['mode','原控制方式'],['state','原状态'],
  ['simulated_mode','求解控制方式'],['used_target','采用目标值'],['effective_limit_MPa','有效限压 (MPa)'],['selected','是否采用']];
const missingFields=['oil','water','gas','history_bhp_bar'];
const dayMillis=86400000;
const dateValue=value=>Date.parse(value+'T00:00:00Z');
const adopted=record=>String(record.selected).toLowerCase()==='true';

export function engineeringSchedule(ctx, dataset, binding, originalDownload) {
  const {columns,rows}=dataset;
  if(!['line','date','well','mode','simulated_mode','used_target','selected'].every(key=>columns.includes(key)))
    throw Error('工程井控源文件缺少所需字段。');
  const groups=new Map();
  for(const record of rows) {
    if(!record.well||!/^\d{4}-\d{2}-\d{2}$/.test(record.date)||!Number.isFinite(dateValue(record.date)))
      throw Error('工程井控记录包含无效井号或日期。');
    if(!groups.has(record.well))groups.set(record.well,[]);
    groups.get(record.well).push(record);
  }
  const wells=[...groups.keys()].sort();
  if(!wells.length)return {body:empty('当前版本没有登记的工程井控记录'),actions:[originalDownload]};
  let well=groups.has(ctx.options.controlWell)?ctx.options.controlWell:wells[0];
  let selected=[],currentPage=0;
  let appliedFrom='',appliedTo='';
  const from=input('','date',{'aria-label':'工程井控起日'});
  const to=input('','date',{'aria-label':'工程井控止日'});
  const timeline=div('v4-engineering-controls');
  const info=div('v4-engineering-controls-summary');
  const details=div('v4-engineering-controls-records');
  const modes=div('v4-engineering-controls-modes');
  const review=div('v4-engineering-controls-review');
  const mode=select([], '', renderTrend,'工程井控曲线');
  const download=btn('导出所选井控 CSV',()=>exportCSV(`工程井控-${well}-${appliedFrom}-${appliedTo}`,
    columns,selected.map(record=>columns.map(key=>record[key]))));

  function renderTrend() {
    const kind=mode.value;
    const unit=controlUnit(kind);
    const origin=dateValue(appliedFrom);
    const values=selected.filter(record=>adopted(record)&&record.simulated_mode===kind&&record.used_target!=null&&
      Number.isFinite(Number(record.used_target))).map(record=>({day:(dateValue(record.date)-origin)/dayMillis, target:Number(record.used_target)}));
    timeline.replaceChildren(values.length ? chart(`${well} · 采用的井控目标`,values,[
      {key:'target',label:controlNames[kind]??kind,pointsOnly:true}
    ],{x:'day',xLabel:`自 ${appliedFrom} 起 (d)`,yLabel:unit,source:{模型:ctx.model.id,井:well,
      文件:binding.relative_path,'SHA-256':binding.sha256,日期范围:[appliedFrom,appliedTo]}}) :
      empty('所选时段没有已采用的数值井控目标'));
  }
  function renderPage() {
    const start=currentPage*pageSize;
    const pageRows=selected.slice(start,start+pageSize);
    const footer=row(btn('上一页',()=>{currentPage--;renderPage();},{disabled:start===0}),
      btn('下一页',()=>{currentPage++;renderPage();},{disabled:start+pageRows.length>=selected.length}),
      text(`第 ${fmt(start+1)}–${fmt(start+pageRows.length)} 条，共 ${fmt(selected.length)} 条`));
    details.replaceChildren(selected.length?stack(footer,table(shownFields.map(([,label])=>label),
      pageRows.map(record=>shownFields.map(([key])=>record[key])))):empty('所选井和日期没有登记记录'));
  }
  function apply() {
    if(!from.value||!to.value||from.value>to.value) {
      ctx.notify('井控结束日期须晚于或等于起始日期。',true);
      return;
    }
    appliedFrom=from.value;
    appliedTo=to.value;
    selected=groups.get(well).filter(record=>record.date>=appliedFrom&&record.date<=appliedTo);
    currentPage=0;
    const counts=new Map();
    for(const record of selected) {
      const key=record.simulated_mode??'未登记';
      const totals=counts.get(key)??{all:0,used:0};
      totals.all++;
      if(adopted(record))totals.used++;
      counts.set(key,totals);
    }
    const available=[...counts].filter(([key,value])=>controlUnit(key)&&value.used>0).map(([key])=>key);
    const active=available.includes(mode.value)?mode.value:available[0];
    const next=select(available.map(key=>[key,controlNames[key]??key]),active,renderTrend,'工程井控曲线');
    mode.replaceChildren(...next.options);
    mode.value=active??'';
    mode.disabled=!available.length;
    download.disabled=!selected.length;
    modes.replaceChildren(table(['求解控制方式','采用记录','登记记录'],[...counts].map(([key,value])=>[controlNames[key]??key,value.used,value.all])));
    info.replaceChildren(text(`${well} · ${appliedFrom} 至 ${appliedTo} · ${fmt(selected.length)} 条`));
    review.replaceChildren(kv([['模型版本',ctx.model.id],['源文件',binding.relative_path],['SHA-256',binding.sha256],['全区原始记录',rows.length]]),
      table(['源字段','空缺条数'],missingFields.map(key=>[key,selected.filter(record=>record[key]==null).length])));
    renderTrend();
    renderPage();
  }
  function changeWell(value) {
    well=value;
    ctx.options.controlWell=value;
    const dates=groups.get(value).map(record=>record.date).sort();
    from.value=dates[0];
    to.value=dates.at(-1);
    apply();
  }
  const picker=select(wells,well,changeWell,'筛选井');
  changeWell(well);
  const controls=stack(field('井',picker),field('起始日期',from),field('结束日期',to),btn('应用井控筛选',apply),field('曲线指标',mode));
  return {body:stack(info,timeline),side:controls,actions:[originalDownload,download],
    resultTabs:{'井控明细':details,'控制切换':modes,'检查记录':review},status:'已发布工程井控'};
}
