import { btn, div, el, empty, exportJSON, field, fmt, kv, select, stack, table, text } from './ui-core.js';
import { modelData, paint, viewerGroup } from './v3-science.js';
import { schemeColor } from './v3-theme.js';
import { tokens } from './v3-tokens.js';
import { diagnosticExportActions, matrixColorScale, svgEl } from './v4-diagnostic-export.js';
import { assertDiagnosticArtifact, diagnosticArtifactFiles, diagnosticResults, verifyDiagnosticResult } from './v4-diagnostic-contract.js';

const wellLayer = 'W · 井';
const pairAttributes = (from, to) => ({'data-from':from,'data-to':to});
const interval = range => range ? `${fmt(range[0])}–${fmt(range[1])} d` : '几何评价';

const matrixCaption = data => `${data.metric} (${data.unit}) · ${data.basis==='geometry'?'几何连通':'动态响应'} · ${interval(data.day_range)}`;
function connectivityMatrix(data, choose, {min,max,color}) {
  const cell = (value, from, to) => {
    const attributes = pairAttributes(from,to);
    if (value === null) return el('td',{...attributes,'data-missing':'true',title:'缺失'},'—');
    return el('td',attributes,el('button',{type:'button',style:`background:${color(value)}`,
      'aria-label':`${from} → ${to} · ${fmt(value)} ${data.unit}`,
      title:`${from} → ${to} · ${value} ${data.unit}`,onclick:()=>choose(from,to,value)},fmt(value)));
  };
  return stack(text(matrixCaption(data)),
    div('v4-diagnostic-matrix',el('table',{'aria-label':'井间连通原值矩阵'},
      el('thead',{},el('tr',{},el('th',{scope:'col'},'起点井／终点井'),data.well_ids.map(well=>el('th',{scope:'col'},well)))),
      el('tbody',{},data.well_ids.map((well,i)=>el('tr',{},el('th',{scope:'row'},well),
        data.values[i].map((value,j)=>cell(value,well,data.well_ids[j]))))))),
    text(`色标范围 ${fmt(min)}–${fmt(max)} ${data.unit} · — 为原结果缺失`));
}

function allocationCaption(data) {
  const phase = {oil:'油相',water:'水相',gas:'气相'}[data.phase];
  const basis = data.volume_reference==='surface'?'标准地面体积':'地层体积';
  const quantity = data.quantity==='rate'?'分配流量':'区间分配体积';
  return `${phase} · ${basis} · ${quantity} (${data.unit}) · ${interval(data.day_range)}`;
}
function allocationPlot(data, totals, choose) {
  const injected = data.injector_ids;
  const produced = data.producer_ids;
  const total = [...totals.values()].reduce((sum,value)=>sum+value,0);
  if (total === 0) return empty('当前时段分配量为零','分配明细和守恒检查可继续查询。');
  const capacity = new Map(produced.map(well=>[well,0]));
  for (const edge of data.edges) capacity.set(edge.producer_id,capacity.get(edge.producer_id)+edge.value);
  const count = Math.max(injected.length,produced.length);
  const height = Math.max(200,count*30+64);
  const gap = 22;
  const bandHeight = height-gap*(count-1)-48;
  const widthFor = value => bandHeight * (value / total);
  const color = well => schemeColor(well);
  function positions(ids, values, right) {
    let next=30;
    const nodes = ids.map(well=>{
      const size=widthFor(values.get(well));
      const y=next;
      next+=size+gap;
      return {well,y,size,offset:y,right};
    });
    return new Map(nodes.map(node=>[node.well,node]));
  }
  const left = positions(injected,totals,false);
  const right = positions(produced,capacity,true);
  const svg = svgEl('svg',{viewBox:`0 0 640 ${height}`,class:'v4-sankey',role:'group','aria-label':'已分配注采流量'});
  svg.append(svgEl('text',{x:150,y:17,'text-anchor':'end',class:'v4-sankey-label'},'注入井'),
    svgEl('text',{x:490,y:17,class:'v4-sankey-label'},'生产井'));
  for (const edge of data.edges.filter(row=>row.value>0)) {
    const a=left.get(edge.injector_id);
    const b=right.get(edge.producer_id);
    const width=widthFor(edge.value);
    const y1=a.offset+width/2;
    const y2=b.offset+width/2;
    a.offset+=width;
    b.offset+=width;
    const name=`${a.well} → ${b.well} · ${fmt(edge.value)} ${data.unit}`;
    const path=svgEl('path',{...pairAttributes(a.well,b.well),'data-producer-id':b.well,'data-value':edge.value,
      d:`M 165 ${y1} C 270 ${y1} 370 ${y2} 475 ${y2}`,stroke:color(a.well),fill:'none','stroke-width':width,
      tabindex:0,role:'button','aria-label':name});
    path.append(svgEl('title',{},name));
    const activate=()=>choose(a.well,b.well,edge.value);
    path.addEventListener('click',activate);
    path.addEventListener('keydown',event=>{
      if (event.key==='Enter'||event.key===' ') {event.preventDefault();activate();}
    });
    svg.append(path);
  }
  for (const node of [...left.values(),...right.values()]) {
    const x = node.right ? 475 : 153;
    svg.append(svgEl('rect',{x,y:node.y,width:12,height:Math.max(1,node.size),fill:node.right?tokens.objects.W:color(node.well)}),
      svgEl('text',{x:node.right?493:147,y:node.y+node.size/2+4,'text-anchor':node.right?'start':'end',class:'v4-sankey-label'},node.well));
  }
  return stack(text(allocationCaption(data)),svg);
}

function allocationTable(data) {
  const inflow = new Map(data.balance.injectors.map(record=>[record.well_id,record.input]));
  return stack(text('分配比例以对应注入井的归属输入为分母。归属输入为零时显示空缺。'),
    table(['注入井','生产井',`登记值 (${data.unit})`,'占归属输入比例'], data.edges.map(edge=>{
      const input=inflow.get(edge.injector_id);
      return [edge.injector_id,edge.producer_id,edge.value,input>0?edge.value/input:null];
    })));
}

function balanceTable(data, totals) {
  const unit = data.unit;
  return stack(text(`成果声明的相对守恒容差 ${data.balance.relative_tolerance}`),
    table(['注入井',`归属输入 (${unit})`,`已分配 (${unit})`,`未分配 (${unit})`,`残差 (${unit})`],
      data.balance.injectors.map(row=>[row.well_id,row.input,totals.get(row.well_id),row.unassigned,
        row.input-(totals.get(row.well_id)+row.unassigned)])));
}

export async function publishedDiagnosticView(ctx, scene, fallback, missing, loadBaseGeometry) {
  const spec = diagnosticResults[scene];
  const candidates = diagnosticArtifactFiles(ctx,scene);
  const article = (state, content) => el('section',{class:'v4-diagnostic-result','aria-label':spec.title,
    'data-result-role':spec.role,'data-result-state':state},el('h3',{},spec.title),content);
  const geometry = content => el('section',{'aria-label':'当前模型几何'},el('h3',{},'当前登记模型'),content);
  const chosen = candidates.find(row=>row.id===ctx.options.diagnosticResult) ?? candidates[0];
  const picker = chosen ? field('登记成果',select(candidates.map(file=>[file.id,file.job_id]),chosen.id,
    diagnosticResult=>ctx.update({diagnosticResult}),'诊断成果任务')) : null;
  let frame, accepted;
  if (chosen) {
    try {
      assertDiagnosticArtifact(chosen);
      const [model, data] = await Promise.all([
        modelData(ctx),
        ctx.get(`/artifacts/${encodeURIComponent(chosen.id)}/download`,{project_id:ctx.project.id,preview:1}),
      ]);
      frame=model;
      const wells = new Set(model.scene.layers.find(layer=>layer.name===wellLayer)?.ids ?? []);
      accepted=verifyDiagnosticResult(scene,data,{artifact:chosen,project:ctx.project.id,model:ctx.model.id,jobs:ctx.data.jobs ?? [],wells});
    } catch (error) {
      if (ctx.signal.aborted) throw error;
      const map=await loadBaseGeometry();
      const problem=()=>article('rejected',empty('登记成果核验失败',error.message,'chart'));
      return {...fallback,state:'failed',status:'登记成果核验失败',side:stack(picker,fallback.side),
        body:div('v4-diagnostic-layout',geometry(map.body),problem()),resultTabs:{...fallback.resultTabs,[spec.title]:problem}};
    }
  }
  if (!accepted) {
    const map=await loadBaseGeometry();
    const waiting=()=>article('planned',empty('当前项目暂无登记的计算结果',missing,'chart'));
    return {...fallback,body:div('v4-diagnostic-layout',geometry(map.body),waiting()),
      resultTabs:{...fallback.resultTabs,[spec.title]:waiting}};
  }

  const {data,totals}=accepted;
  const availableWells = new Set(data.well_ids ?? [...data.injector_ids,...data.producer_ids]);
  const source = () => kv([['成果任务',data.job_id],['来源任务',data.source_job_id],['模型',data.model_id],
    ['登记 SHA-256',chosen.sha256],['时间窗',interval(data.day_range)],['单位',data.unit]]);
  const selection=div('v4-diagnostic-selection',text('选择井对或三维井位查看对应结果。'));
  const mapSelection = [];
  let wrapper;
  let resultMatrix;
  function selectedPair(from,to) {
    if(mapSelection.length===1)return mapSelection.includes(from)||mapSelection.includes(to);
    return mapSelection.length===2 && from===mapSelection[0] && to===mapSelection[1];
  }
  function updateChartSelection(plot) {
    for (const element of plot.querySelectorAll('[data-from][data-to]'))
      element.dataset.active=String(selectedPair(element.dataset.from,element.dataset.to));
  }
  const updateMap = () => {
    const highlighted=view.viewers[0]?.selectObjects([[wellLayer,mapSelection]])??0;
    wrapper.dataset.selectedWells=JSON.stringify(mapSelection);
    wrapper.dataset.highlightedWells=String(highlighted);
    updateChartSelection(chart);
    if (resultMatrix) updateChartSelection(resultMatrix);
  };
  function choose(from,to,value) {
    mapSelection.splice(0,mapSelection.length,...new Set([from,to].filter(Boolean)));
    const details = to ? [['起点井',from],['终点井',to],['登记值',value],['单位',data.unit]] : [['所选井',from]];
    selection.replaceChildren(kv(details));
    updateMap();
  }
  const scale=scene==='36' ? matrixColorScale(data) : null;
  const chart=scale ? connectivityMatrix(data,choose,scale) : allocationPlot(data,totals,choose);
  const view=viewerGroup(ctx,[{scene:paint(frame.scene,frame.objects)}],{ready:updateMap,pick:hit=>{
    const well=String(hit.id);
    if (hit.layer===wellLayer && availableWells.has(well)) choose(well);
  }});
  wrapper=geometry(view.body);
  const summary=()=>stack(source(),scene==='36' ? text(`${data.well_ids.length} 口井 · ${data.metric}`) :
    text(`${data.injector_ids.length} 口注入井 · ${data.producer_ids.length} 口生产井 · ${data.edges.length} 条分配边`));
  const resultTabs=scene==='36'
    ? {...fallback.resultTabs,[spec.title]:()=>{
      resultMatrix=connectivityMatrix(data,choose,scale);
      updateChartSelection(resultMatrix);
      return stack(summary(),resultMatrix);
    },
      '井对响应':()=>table(['起点井','终点井',`${data.metric} (${data.unit})`],
        data.well_ids.flatMap((from,i)=>data.well_ids.map((to,j)=>[from,to,data.values[i][j]]))), '算法说明':source}
    : {...fallback.resultTabs,[spec.title]:summary,'分配系数':()=>allocationTable(data),
      '守恒检查':()=>balanceTable(data,totals)};
  return {...fallback,status:'已发布诊断成果',state:'ready',body:div('v4-diagnostic-layout',wrapper,
    article('published',stack(chart,selection))), side:stack(picker,source(),fallback.side),resultTabs,
    actions:[...fallback.actions,btn('导出登记结果 JSON',()=>exportJSON(`${spec.role}-${data.job_id}`,data)),
      ...diagnosticExportActions(ctx,data,chosen,chart.querySelector('svg'),mapSelection,scale,selectedPair,
        scale ? matrixCaption(data) : allocationCaption(data),totals)]};
}
