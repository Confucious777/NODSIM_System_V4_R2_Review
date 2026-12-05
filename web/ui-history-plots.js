import { historyStyle } from './v3-theme.js';
import {div, text, stack, empty} from './ui-core.js';
import {chart} from './ui-plots.js';

const production = [['water_rate','水'], ['oil_rate','油'], ['gas_rate','气']];
const observation = {key:'value',label:'独立观测',color:'#252B32',v3Color:historyStyle.observed,pointsOnly:true};
const prior = {key:'prior_mean',label:'先验均值',color:'#777D85',v3Color:historyStyle.prior,dash:'6 4',markers:false};
const posterior = {key:'posterior_mean',label:'后验均值',color:'#246BA1',v3Color:historyStyle.posterior,markers:false};
const palette = ['#AD741E','#358873','#5882A5','#786698','#466947'];
const measured = value => typeof value === 'number' && Number.isFinite(value);
const windowKey = row => JSON.stringify([row.day,row.start_day,row.period,row.unit]);

export function liquidFitRows(rows) {
  const matched = new Map();
  for (const row of rows) {
    if (!['oil_rate','water_rate'].includes(row.kind) || row.unit !== 'sm3/d' || !measured(row.day)) continue;
    const key = JSON.stringify([row.location,row.day,row.start_day,row.period,row.unit]);
    const pair = matched.get(key) ?? {};
    pair[row.kind] = Object.hasOwn(pair,row.kind) ? null : row;
    matched.set(key,pair);
  }
  const result = [];
  for (const {oil_rate:oil,water_rate:water} of matched.values()) {
    if (!oil || !water) continue;
    const sum = key => measured(oil[key]) && measured(water[key]) ? oil[key] + water[key] : null;
    result.push({location:oil.location, day:oil.day, start_day:oil.start_day, period:oil.period, unit:oil.unit,
      date:oil.date===water.date ? oil.date : null, kind:'liquid_rate', oil_row_id:oil.row_id, water_row_id:water.row_id,
      value:sum('value'), prior_mean:sum('prior_mean'), posterior_mean:sum('posterior_mean')});
  }
  return result;
}

export function withIntervalBreaks(rows) {
  const sorted = rows.slice().sort((a,b) => a.day - b.day || (a.start_day ?? a.day) - (b.start_day ?? b.day));
  return sorted.flatMap((row, i) => {
    const previous = sorted[i-1];
    if (previous && measured(row.start_day) && measured(previous.start_day) && row.start_day > previous.day + 1e-8)
      return [{day:(row.start_day + previous.day)/2},row];
    return [row];
  });
}

export function cumulativeWindows(rows, series) {
  const intervals = rows.filter(row => measured(row.start_day) && row.day > row.start_day)
    .slice().sort((a,b) => a.start_day - b.start_day || a.day - b.day);
  if (intervals.some((value, i) => i && value.start_day < intervals[i-1].day - 1e-8)) return [];
  const totals = new Map(series.map(key => [key,0]));
  const accumulated = [];
  for (const [i,row] of intervals.entries()) {
    const duration = row.day - row.start_day;
    if (i && row.start_day > intervals[i-1].day + 1e-8) accumulated.push({day:row.start_day});
    const result = {day:row.day};
    for (const key of series) {
      if (!measured(row[key])) { totals.delete(key); continue; }
      if (!totals.has(key)) continue;
      totals.set(key, totals.get(key) + row[key] * duration);
      result[key] = totals.get(key);
    }
    accumulated.push(result);
  }
  return accumulated;
}

const roundLines = rounds => Array.from({length:Math.max(0,rounds-1)}, (_,i) => i+1).map(i => ({
  key:`round_${i}`,label:`第 ${i} 轮历史最优`,color:palette[(i-1)%palette.length],dash:['7 4','4 3','8 3 2 3','2 3'][(i-1)%4],
  width:1.55,markers:false,
}));

export function fitMatrix(well, rows, members, summary, {indicators=production,xRange=[0,summary.end_day],source}={}) {
  const styles = [prior, ...roundLines(members?.round_count || 0), posterior, observation];
  const lookup = new Map((members?.rows || []).map(row => [`${row.kind}|${windowKey(row)}`,row]));
  const reports = [];
  for (const [kind,label] of indicators) {
    const samples = rows.filter(row => row.location === well && row.kind === kind && row.unit === 'sm3/d').map(row => {
      const trace = lookup.get(`${kind}|${windowKey(row)}`);
      const rounds = trace?.round_best || [];
      return {...row,...Object.fromEntries(rounds.map((value,i) => [`round_${i}`,value]))};
    });
    const keys = styles.map(series => series.key);
    const completeWindows=samples.filter(row=>row.start_day>=xRange[0]&&row.day<=xRange[1]);
    reports.push({label,samples,volumes:cumulativeWindows(completeWindows,keys)});
  }
  const axis = {x:'day',xLabel:'模拟时间 (d)',xRange,source,shade:summary.mode === 'all_history' ? undefined : summary.history_end,small:true,fromZero:true};
  const chartFloor = (daily) => reports.map(({label,samples,volumes}) => {
    const caption = `${well} | ${daily ? '日产' : '累计产'}${label}`;
    const records = daily ? withIntervalBreaks(samples) : volumes;
    const yLabel = daily ? '地面 m³/d' : '地面 m³';
    return records.length ? chart(caption, records, styles, {...axis,yLabel}) :
      div('fit-chart-empty',empty(caption,daily ? '此井没有该相的独立观测和拟合记录。' : '此井没有可累计的有效观测区间。'));
  });
  return stack(div('fit-matrix',...chartFloor(true),...chartFloor(false)),text(summary.mode === 'all_history' ? '累计量按有效观测区间积分。' : '蓝色底纹为独立留出期，累计量按有效观测区间积分。'));
}

function median(values) {
  const sorted = values.filter(measured).sort((a,b) => a-b);
  const n = sorted.length;
  return n ? (sorted[Math.floor((n-1)/2)] + sorted[Math.floor(n/2)]) / 2 : null;
}

function memberRows(rows, memberCount, bestIndex) {
  return rows.map(({day,start_day,values,observed}) => {
    const points = values ?? [];
    const entry = {day,start_day,value:observed,center:median(points),best:points[bestIndex]};
    for (let i=0;i<memberCount;i++) entry[`member_${i}`] = points[i];
    return entry;
  });
}

export function ensembleMatrix(data, summary) {
  if (!data) return empty('集合扰动响应', '此任务的集合响应暂不可读取。');
  const oil = data.rows.filter(row => row.kind === 'oil_rate' && row.unit === 'sm3/d');
  const water = new Map(data.rows.filter(row => row.kind === 'water_rate' && row.unit === 'sm3/d')
    .map(row => [windowKey(row),row]));
  const waterFraction = (water,oil) => measured(water) && measured(oil) && water >= 0 && oil >= 0 && water + oil > 1e-8
    ? 100*water/(water+oil) : null;
  const oilRows = oil.map(row => ({day:row.day,start_day:row.start_day,values:row.members,observed:row.value}));
  const cuts = oil.flatMap(row => {
    const pair = water.get(windowKey(row));
    if (!pair) return [];
    const values = row.members && pair.members ? row.members.map((oil,i) => waterFraction(pair.members[i],oil)) : null;
    return [{day:row.day,start_day:row.start_day,values,observed:waterFraction(pair.value,row.value)}];
  });
  const memberLines = Array.from({length:data.member_count},(_,i) => ({
    key:`member_${i}`,label:i===0 ? `${data.member_count} 个后验成员` : '',color:'#8FA3B3',v3Color:historyStyle.posterior,opacity:.25,width:.85,tooltip:false,markers:false,
  }));
  const styles = [...memberLines, {key:'center',label:'后验集合中位响应',color:'#13896C',v3Color:historyStyle.posterior,width:2.2,markers:false},
    {key:'best',label:'按历史误差选出的最优成员',color:'#C21F3C',width:2.3,markers:false},observation];
  const axis = {x:'day',xLabel:'模拟时间 (d)',xRange:[0,summary.end_day],shade:summary.mode === 'all_history' ? undefined : summary.history_end};
  const draw = (label,rows,yLabel) => rows.length ? chart(`${data.well} | ${label}`,
    withIntervalBreaks(memberRows(rows, data.member_count, data.best_index)), styles,{...axis,yLabel}) :
      div('fit-chart-empty',empty(label,'此井没有对应的独立记录。'));
  const coverage = summary.mode === 'all_history' ? '后验成员覆盖采用的历史观测期。' : data.coverage === 'history' ? '该任务存有历史期成员轨迹。留出期可在下方查看已发布的观测和分位结果。' :
    '后验成员覆盖历史期和独立留出期。最优成员只按历史观测误差排序。';
  return stack(div('fit-ensemble',draw('日产油响应',oilRows,'地面 m³/d'),draw('含水率响应',cuts,'%')),
    text(`${coverage} 含水率按同一井、同一区间的产水量÷（产水量＋产油量）求得。`));
}
