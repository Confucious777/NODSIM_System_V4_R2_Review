import { enterWorkspace } from './local-entry.js';
import {publishedView} from './published-compat.js';
import {mountViewer} from './viewer.js';
import {chart} from './ui-plots.js';
const id=new URLSearchParams(location.search).get('job');
const endpoint='/api/v1/jobs/'+encodeURIComponent(id);
const byId=id=>document.getElementById(id);
function element(tag,text){const e=document.createElement(tag);e.textContent=text;return e;}
let viewer, generation=0;
let richRoute;
async function load(step=0){
  const ticket=++generation; let result;
  if(await richRoute){const response=await fetch(endpoint+'/view?step='+encodeURIComponent(step));result=await response.json();if(!response.ok)throw Error(result.message);}
  else result=await publishedView(endpoint);
  if(ticket!==generation)return;
  byId('resHead').textContent=result.engine_id;
  byId('resMeta').textContent=`${result.job_id}  ·  模型 ${result.model_id}  ·  ${result.data_kind==='synthetic'?'合成验证':'真实索引域'}`;
  byId('metrics').textContent=JSON.stringify(result.metrics,null,2);
  const host=byId('chartArea'),state=viewer?.getState();viewer?.destroy();viewer=null;host.replaceChildren();
  if(result.kind==='geometry'){
    if(result.times){const select=element('select',''); result.times.forEach((v,i)=>{const o=element('option',`t* = ${v}`);o.value=i;select.append(o);});select.value=step;select.onchange=()=>load(Number(select.value)).catch(fail);host.append(element('label','无量纲时刻'),select,element('p',`节点颜色 p*　${result.pressure_range.join(' – ')}；边颜色 q*　±${result.flux_abs_max.toPrecision(4)}`));}
    const area=element('div','');area.className='result-view';host.append(area);
    viewer=mountViewer(area,result.scene,{state,onPick:hit=>{const data=result.details[String(hit.id)];byId('selection').replaceChildren(element('pre',JSON.stringify(data||hit,null,2)));}});
  }else if(result.kind==='series'){
    const draw=(title,rows,series,x,yLabel)=>host.append(chart(title,rows,series,{x,xLabel:x==='time_day'?'时间 / d':'步末时间 / d',yLabel}));
    if(result.series_type==='history_series')draw('合成压力降：拟合与留出',result.rows,[{key:'truth_pressure_drop_mpa',label:'合成参考',color:'#253e55'},{key:'prior_mean_prediction',label:'先验',color:'#d9854f'},{key:'posterior_mean_prediction',label:'后验',color:'#00a087'}],'time_day','压力降 / MPa');
    else{const wells=[...new Set(result.rows.map(x=>x.well))],select=element('select','');wells.forEach(name=>select.append(element('option',name)));const render=()=>{host.replaceChildren(select);const rs=result.rows.filter(x=>x.well===select.value);draw('合成井底压力',rs,[{key:'bhp_mpa',label:'BHP',color:'#326f9f'}],'end_day','MPa');draw('合成井相流量',rs,[{key:'oil_sc_m3d',label:'油',color:'#d9854f'},{key:'water_sc_m3d',label:'水',color:'#4c9bc4'},{key:'gas_sc_m3d',label:'气',color:'#00a087'}],'end_day','地面 m³/d');};select.onchange=render;render();}
  }else{host.append(element('h2','任务实测指标'));const dl=document.createElement('dl');for(const [k,v] of Object.entries(result.metrics)){if(v!==null&&typeof v==='object')continue;dl.append(element('dt',k),element('dd',v==null?'待提供':String(v)));}host.append(dl);}
  const files=(await(await fetch(endpoint+'/artifacts')).json()).items;byId('downloads').replaceChildren(element('h2','原始计算文件'));
  files.forEach(f=>{let a=element('a',f.relative_path);a.href=f.download_url;a.download=f.relative_path;byId('downloads').append(a,element('br',''));});
}
function fail(err){byId('resHead').textContent=err.message;}
if (enterWorkspace()) {
  richRoute = fetch('/api/v1/openapi.json').then(res => res.json()).then(doc => Boolean(doc.paths['/jobs/{id}/view']));
  load().catch(fail);
  window.addEventListener('pagehide', () => viewer?.destroy());
}
