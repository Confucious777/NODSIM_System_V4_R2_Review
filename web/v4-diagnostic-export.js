import { btn, exportCSV, fmt, saveFile } from './ui-core.js';
import { printSvg, svgToPng } from './v3-export.js';
import { tokens } from './v3-tokens.js';

export function svgEl(tag, attrs, value) {
  const element = document.createElementNS('http://www.w3.org/2000/svg',tag);
  for (const [key,item] of Object.entries(attrs)) element.setAttribute(key,String(item));
  if (value !== undefined) element.textContent=value;
  return element;
}

export function matrixColorScale(data) {
  const values=data.values.flat().filter(Number.isFinite);
  const min=values.reduce((limit,value)=>Math.min(limit,value),0);
  const max=values.reduce((limit,value)=>Math.max(limit,value),0);
  const colors=tokens.categoricalSharedLineBar.slice(0,2).map(hex=>
    hex.slice(1).match(/../g).map(channel=>parseInt(channel,16)));
  const color=value=>{
    const weight=value===0 ? 0 : Math.abs(value/(value>0 ? max : min));
    const blend=.1+weight*.6;
    const channels=colors[value<0 ? 0 : 1].map(channel=>Math.round(255+(channel-255)*blend));
    return `rgb(${channels.join(',')})`;
  };
  return {min,max,color};
}

function matrixSVG(data, active, scale) {
  const {well_ids:wells}=data;
  const width=140;
  const height=32;
  const label=value=>value.length>19 ? `${value.slice(0,18)}…` : value;
  const view=svgEl('svg',{viewBox:`0 0 ${width*(wells.length+1)} ${height*(wells.length+1)+30}`});
  for (const [i,well] of wells.entries()) {
    const x=(i+1)*width;
    const y=(i+1)*height;
    view.append(svgEl('text',{x:x+6,y:21},label(well)),svgEl('text',{x:6,y:y+21},label(well)));
    for (const [j,value] of data.values[i].entries()) {
      const left=(j+1)*width;
      const missing=value===null;
      const rect=svgEl('rect',{x:left+1,y:y+1,width:width-2,height:height-2,
        fill:missing?'#f3f5f8':scale.color(value),stroke:active(well,wells[j])?'#3c5488':'none',
        'data-from':well,'data-to':wells[j],...(missing?{'data-missing':'true'}:{'data-value':value})});
      rect.append(svgEl('title',{},`${well} → ${wells[j]} · ${missing?'缺失':`${value} ${data.unit}`}`));
      view.append(rect,svgEl('text',{x:left+6,y:y+21},missing?'—':fmt(value)));
    }
  }
  view.append(svgEl('text',{x:6,y:height*(wells.length+1)+20},
    `色标范围 ${fmt(scale.min)}–${fmt(scale.max)} ${data.unit} · — 为原结果缺失`));
  return view;
}

function cleanSankey(chart) {
  const copy=chart.cloneNode(true);
  copy.removeAttribute('class');
  for (const path of copy.querySelectorAll('path[data-producer-id]')) {
    path.setAttribute('opacity',path.dataset.active==='true'?'1':'.58');
    path.removeAttribute('tabindex');
    path.removeAttribute('role');
  }
  return copy;
}

function diagnosticFigure(data, artifact, chart, selection, scale, selectedPair, caption) {
  const inner=scale ? matrixSVG(data,selectedPair,scale) : cleanSankey(chart);
  const {width,height}=inner.viewBox.baseVal;
  const padding=20, header=104;
  const drawing=svgEl('svg',{viewBox:`0 0 ${width+padding*2} ${height+header+padding}`,
    'font-family':'Arial, Microsoft YaHei, sans-serif','font-size':12,fill:'#263b4e'});
  const metadata={
    contract_version:data.contract_version,project_id:data.project_id,model_id:data.model_id,
    job_id:data.job_id,source_job_id:data.source_job_id,artifact_id:artifact.id,artifact_sha256:artifact.sha256,
    role:data.role,unit:data.unit,day_range:data.day_range,selected_wells:selection.slice(),
    scope:'all_registered_records',sampling:'none',
    ...(scale ? {metric:data.metric,basis:data.basis,well_ids:data.well_ids,range:[scale.min,scale.max]}
      : {phase:data.phase,volume_reference:data.volume_reference,quantity:data.quantity}),
  };
  drawing.append(svgEl('metadata',{},JSON.stringify(metadata)),
    svgEl('rect',{width:'100%',height:'100%',fill:'white'}),
    svgEl('text',{x:padding,y:23,'font-size':16,'font-weight':600},caption),
    svgEl('text',{x:padding,y:44},`模型 ${data.model_id}`),
    svgEl('text',{x:padding,y:62},`成果 ${data.job_id}  ·  来源 ${data.source_job_id}`),
    svgEl('text',{x:padding,y:80},`SHA-256 ${artifact.sha256}`));
  for (const [name,value] of Object.entries({x:padding,y:header,width,height})) inner.setAttribute(name,String(value));
  drawing.append(inner);
  return drawing;
}

export function diagnosticExportActions(ctx, data, artifact, chart, selection, scale, selectedPair, caption, totals) {
  const name=`${data.role}-${data.job_id}`;
  const traceHeaders=['project_id','model_id','job_id','source_job_id','artifact_id','artifact_sha256','unit','from_day','to_day'];
  const trace=[data.project_id,data.model_id,data.job_id,data.source_job_id,artifact.id,artifact.sha256,data.unit,
    data.day_range?.[0],data.day_range?.[1]];
  function exportRows() {
    if (scale) {
      const rows=data.well_ids.flatMap((from,i)=>data.well_ids.map((to,j)=>
        [...trace,data.basis,data.metric,from,to,data.values[i][j]]));
      exportCSV(name,[...traceHeaders,'basis','metric','from_well','to_well','value'],rows);
    } else {
      const rows=data.edges.map(edge=>[...trace,data.phase,data.volume_reference,data.quantity,
        edge.injector_id,edge.producer_id,edge.value]);
      exportCSV(name,[...traceHeaders,'phase','volume_reference','quantity','injector_id','producer_id','value'],rows);
    }
  }
  function exportBalance() {
    const rows=data.balance.injectors.map(row=>{
      const assigned=totals.get(row.well_id);
      return [...trace,data.phase,data.volume_reference,data.quantity,data.balance.relative_tolerance,
        row.well_id,row.input,assigned,row.unassigned,row.input-(assigned+row.unassigned)];
    });
    exportCSV(`${name}-balance`,[...traceHeaders,'phase','volume_reference','quantity','relative_tolerance',
      'well_id','input','assigned','unassigned','residual'],rows);
  }
  const actions=[btn('导出诊断原值 CSV',exportRows),scale?null:btn('导出守恒 CSV',exportBalance)];
  if (!scale && !chart) return actions;
  const figure=()=>diagnosticFigure(data,artifact,chart,selection,scale,selectedPair,caption);
  const handle=action=>async()=>{
    try { await action(figure()); }
    catch (error) {ctx.notify(error.message,true);}
  };
  return [...actions,
    btn('导出诊断 SVG',handle(svg=>saveFile(`${name}.svg`,new XMLSerializer().serializeToString(svg),'image/svg+xml'))),
    btn('导出诊断 300 DPI PNG',handle(async svg=>saveFile(`${name}-300dpi.png`,await svgToPng(svg,300,{maxSide:4096})))),
    btn('打印诊断图／另存 PDF',handle(svg=>printSvg(svg,name))),
  ];
}
