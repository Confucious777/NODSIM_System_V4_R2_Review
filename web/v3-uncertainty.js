import { btn, div, el, empty, exportJSON, field, fmt, kv, loading, select, stack, text, why } from './ui-core.js';
import { chart } from './ui-plots.js';
import { withIntervalBreaks } from './ui-history-plots.js';
import { historyStyle } from './v3-theme.js';

const indicators = {
  oil_rate: '日产油', water_rate: '日产水', gas_rate: '日产气', water_cut: '含水率',
};
const stageNames = {prior:'先验',posterior:'后验'};
const intervalLabels = {50:'P25–P75',80:'P10–P90',90:'P05–P95'};

function quantile(sorted, p) {
  if(!sorted.length)return null;
  const index=(sorted.length-1)*p;
  const lower=Math.floor(index), upper=Math.ceil(index);
  return sorted[lower]+(sorted[upper]-sorted[lower])*(index-lower);
}

const windowKey = row => JSON.stringify([row.day,row.start_day,row.period,row.unit]);
function waterCut(water,oil) {
  return Number.isFinite(water)&&Number.isFinite(oil)&&water>=0&&oil>=0&&water+oil>0 ? 100*water/(water+oil) : null;
}

function samplesFor(data, variable) {
  if(variable!=='water_cut')return data.rows.filter(row=>row.kind===variable);
  const water = new Map(data.rows.filter(row=>row.kind==='water_rate').map(row=>[windowKey(row),row]));
  return data.rows.filter(row=>row.kind==='oil_rate').flatMap(row=>{
    const paired=water.get(windowKey(row));
    if(!paired)return [];
    function phaseMembers(key) {
      if(!row[key]||!paired[key]||row[key].length!==paired[key].length)return null;
      return row[key].map((oil,index)=>waterCut(paired[key][index],oil));
    }
    return [{...row,kind:'water_cut',unit:'%',value:waterCut(paired.value,row.value),
      iterationRows:[row.row_id,paired.row_id],members:phaseMembers('members'),prior_members:phaseMembers('prior_members')}];
  });
}

function iterationTab(ctx, data, task, samples, variable, interval, scope, read) {
  const windows=samples.filter(sample=>sample.period==='history'&&sample.prior_members?.length)
    .sort((a,b)=>a.day-b.day||(a.start_day??a.day)-(b.start_day??b.day)||a.row_id-b.row_id);
  if(!windows.length)return empty('当前时段没有登记逐轮响应','逐轮统计使用实际参与同化的观测窗口。');
  const options=windows.map(sample=>{
    const caption=sample.start_day==null ? `${fmt(sample.day)} d` : `${fmt(sample.start_day)}–${fmt(sample.day)} d`;
    return [String(sample.row_id),caption];
  });
  const destination=div('v3-iteration-plot');
  let revision=0;
  async function show(key) {
    const sample=windows.find(item=>String(item.row_id)===key);
    if(!sample)return;
    const current=++revision;
    const ids=sample.iterationRows??[sample.row_id];
    const unit=sample.unit;
    const caption=options.find(([id])=>id===key)[1];
    destination.replaceChildren(loading('正在读取已发布集合…'));
    try {
      const payload=await read('history_iterations',{well:data.well,rows:ids.join(',')});
      if(current!==revision||ctx.signal.aborted)return;
      if(payload.job_id!==task.id||payload.model_id!==task.model_id||payload.well!==data.well||
        payload.member_count!==data.member_count||JSON.stringify(payload.observations?.map(row=>row.row_id))!==JSON.stringify(ids)||
        !Array.isArray(payload.rounds)||payload.rounds.length!==data.round_count||!/^[a-f0-9]{64}$/.test(payload.array_sha256)) {
        throw Error('逐轮响应与所选任务、井或观测窗口不一致');
      }
      const lower=(100-interval)/200;
      const rows=payload.rounds.map(({iteration,members},index)=>{
        if(iteration!==index||!Array.isArray(members)||members.length!==ids.length||
          members.some(values=>!Array.isArray(values)||values.length!==data.member_count||!values.every(Number.isFinite))) {
          throw Error('逐轮响应的轮次或集合成员轴不一致');
        }
        const values=variable==='water_cut'?members[0].map((oil,i)=>waterCut(members[1][i],oil)):members[0];
        const finite=values.filter(Number.isFinite).sort((a,b)=>a-b);
        return {iteration,lower:quantile(finite,lower),median:quantile(finite,.5),upper:quantile(finite,1-lower),
          count:finite.length,observation:sample.value};
      });
      const trace={源任务:task.id,模型:task.model_id,井名:data.well,时间窗:caption,区间:intervalLabels[interval],
        数组:payload.array_source,'SHA-256':payload.array_sha256,观测编号:ids.join(', '),数据性质:scope};
      const plot=rows.some(row=>row.count)?chart(`${data.well} · ${indicators[variable]} · 逐轮分位`,rows,
        [{key:'median',label:'成员 P50',v3Color:historyStyle.posterior},
          {key:'observation',label:variable==='water_cut'?'按油水观测计算':'同化观测',pointsOnly:true,v3Color:historyStyle.observed}],{
          x:'iteration',xLabel:'同化轮次（0 为先验）',yLabel:unit,category:true,small:true,preciseYTicks:true,
          note:scope==='synthetic'?'合成算例':undefined,
          bands:[{id:'iteration',seriesKey:'median',lower:'lower',upper:'upper',color:historyStyle.posterior}],source:trace,
        }):empty('此窗口没有有效的成员指标');
      const exportButton=btn('导出逐轮分位原值',()=>exportJSON('拟合逐轮分位',{
        sourceJob:task.id,model:task.model_id,well:data.well,variable,interval,unit,period:'history',scope,
        arraySource:payload.array_source,arraySha256:payload.array_sha256,observations:payload.observations,
        memberCount:data.member_count,rows,
      }));
      destination.replaceChildren(stack(plot,exportButton));
    } catch (error) {
      if(current===revision&&!ctx.signal.aborted)destination.replaceChildren(empty('逐轮分位读取失败',why(error)));
    }
  }
  const selectWindow=select(options,options.at(-1)[0],show,'同化观测窗口');
  void show(selectWindow.value);
  return stack(field('观测窗口',selectWindow),destination);
}

export function uncertaintyWorkbench(ctx,data,summary,task,read) {
  if(!data)return {body:empty('当前任务尚无对应井的集合响应')};
  const options=ctx.options;
  const variable=Object.hasOwn(indicators,options.uncertaintyVariable)?options.uncertaintyVariable:'oil_rate';
  const interval=Object.hasOwn(intervalLabels,options.uncertaintyInterval)?Number(options.uncertaintyInterval):80;
  const stage=Object.hasOwn(stageNames,options.uncertaintyStage)?options.uncertaintyStage:'both';
  const stages=stage==='both'?Object.keys(stageNames):[stage];
  const samples=samplesFor(data,variable);
  const periods=[...new Set(samples.map(sample=>sample.period))];
  const period=periods.includes(options.uncertaintyPeriod)?options.uncertaintyPeriod:periods[0];
  const showMembers=options.uncertaintyMembers!==false;
  const lowerQ=(100-interval)/200;
  const rows=samples.filter(row=>row.period===period).map(sample=>{
    const output={day:sample.day,start_day:sample.start_day,observation:sample.value};
    for(const key of ['prior','posterior']) {
      const members=(key==='prior'?sample.prior_members:sample.members)??[];
      const valid=members.filter(Number.isFinite).sort((a,b)=>a-b);
      output[`${key}Lower`]=quantile(valid,lowerQ);
      output[`${key}Median`]=quantile(valid,.5);
      output[`${key}Upper`]=quantile(valid,1-lowerQ);
      output[`${key}Count`]=valid.length;
      if(showMembers&&stages.includes(key))members.forEach((value,i)=>{output[`${key}Member${i}`]=value;});
    }
    return output;
  });
  const memberLines=showMembers?stages.flatMap(key=>Array.from({length:data.member_count},(_,i)=>({
    key:`${key}Member${i}`,v3Color:historyStyle[key],opacity:.18,width:.7,markers:false,legend:false,tooltip:false,area:false,
  }))):[];
  const central=stages.map(key=>({key:`${key}Median`,label:`${stageNames[key]} P50`,v3Color:historyStyle[key],
    dash:key==='prior'?'6 4':undefined,markers:false,area:false}));
  const bands=stages.map(key=>({id:key,seriesKey:`${key}Median`,lower:`${key}Lower`,upper:`${key}Upper`,color:historyStyle[key]}));
  const selectedSamples=samples.filter(row=>row.period===period);
  const unit=selectedSamples[0]?.unit;
  const title=`${data.well} · ${indicators[variable]} · ${intervalLabels[interval]}`;
  const hasMembers=rows.some(row=>stages.some(key=>row[`${key}Count`]>0));
  const rendered=hasMembers?chart(title,withIntervalBreaks(rows),[...memberLines,...central,
    {key:'observation',label:'独立观测',pointsOnly:true,v3Color:historyStyle.observed}],{
    x:'day',xLabel:'模拟时间 (d)',yLabel:unit,bands,fromZero:true,
    source:{源任务:task.id,模型:task.model_id,井名:data.well,时段:period,区间:intervalLabels[interval]},
  }):empty('所选时段没有对应集合响应','请选择已有成员轨迹的时间段及指标。');
  const toggle=el('input',{type:'checkbox',checked:showMembers,'aria-label':'显示集合成员'});
  toggle.onchange=()=>ctx.update({uncertaintyMembers:toggle.checked});
  const controls=stack(field('指标',select(Object.entries(indicators),variable,uncertaintyVariable=>ctx.update({uncertaintyVariable}),'不确定性指标')),
    field('集合',select([['both','先验与后验'],...Object.entries(stageNames)],stage,uncertaintyStage=>ctx.update({uncertaintyStage}),'集合显示')),
    field('区间',select(Object.entries(intervalLabels),interval,uncertaintyInterval=>ctx.update({uncertaintyInterval}),'不确定性区间')),
    field('时段',select(periods.map(key=>[key,{history:'历史同化期',holdout:'独立留出期',prediction:'独立留出期',forecast:'预测期'}[key]??key]),period,
      uncertaintyPeriod=>ctx.update({uncertaintyPeriod}),'不确定性时段')),field('显示集合成员',toggle),
    kv([['登记集合成员',data.member_count],['轨迹覆盖',data.coverage==='history'?'历史期':'历史与留出期'],['历史截止 (d)',summary.history_end]]));
  const action=btn('导出区间原值',()=>exportJSON('拟合集合区间',{
    sourceJob:task.id,model:task.model_id,well:data.well,variable,interval,period,unit,rows,
  }),{disabled:!hasMembers});
  return {body:stack(rendered,text('区间按各时刻有效成员的分位数计算。含水率使用同一井和同一时段的油水成员值。')),controls,action,
    iterationResults:()=>iterationTab(ctx,data,task,selectedSamples,variable,interval,summary.scope??ctx.model?.data_kind,read)};
}
