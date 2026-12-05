import { btn, div, el, empty, exportJSON, field, kv, number, select, stack, table, text } from './ui-core.js';
import { readRegistered, registeredTable } from './v3-results.js';
import { reviewDownload } from './ui-field-review.js';
import { modelData, viewerGroup } from './v3-science.js';
import { sliceFigure } from './ui-plots.js';
import { tokens } from './v3-tokens.js';
import { fill, modal, textarea, writable } from './ui-workspace.js';

const wellLayers = new Set(['W · 井','track','completion']);
const roles = ['well_trajectory','completion_trace','well_registration'];
const reviewStates={accepted:'确认',excluded:'排除',unresolved:'待核实'};

function filterLayer(layer, matching) {
  const kept = Array.from(layer.ids, (id,index)=>matching(id)?index:null).filter(index=>index!==null);
  const count = layer.primitive==='points'?3:layer.primitive==='lines'?6:9;
  const keepVector = values => values ? kept.flatMap(index=>Array.from(values.slice(index*count,(index+1)*count))) : undefined;
  return {...layer,ids:kept.map(index=>layer.ids[index]),xyz:keepVector(layer.xyz),colors:keepVector(layer.colors)};
}

function nativePoint(record, rowAxis) {
  const il=number(record.inline_fractional);
  const xl=number(record.crossline_fractional);
  if(il==null||xl==null)return null;
  return rowAxis==='IL'?[il,xl]:[xl,il];
}

async function wellIndexView(ctx, well) {
  const catalog=ctx.catalog?.attributes??[];
  const attr=catalog.find(item=>item.id===ctx.options.wellAttribute)??catalog.find(item=>item.id==='C')??catalog[0];
  if(!attr)return empty('当前项目没有登记地震属性');
  const [trajectory,section]=await Promise.all([
    readRegistered(ctx,'well_trajectory'),ctx.science('slice',{attr:attr.id,axis:'horizontal',index:attr.fixed.horizontal,
      rows:170,cols:210,model_version_id:null})
  ]);
  const grouping=new Map();
  for(const record of trajectory?.rows??[]) {
    if(well&&record.well!==well)continue;
    if(!grouping.has(record.well))grouping.set(record.well,[]);
    grouping.get(record.well).push(record);
  }
  const paths=[...grouping.values()].map(records=>({color:tokens.objects.W,points:records
    .sort((a,b)=>number(a.md_deck)-number(b.md_deck)).map(record=>nativePoint(record,section.row_axis)).filter(Boolean)})).filter(path=>path.points.length>1);
  const selection=div('v3-well-index-pick');
  const figure=sliceFigure(section,`地震水平剖面 k = ${section.index}`,...attr.range,(row,col,value)=>{
    selection.replaceChildren(kv([[section.row_axis,row],[section.col_axis,col],['剖面样值',value],['来源',section.source]]));
  },{paths});
  return div('v3-well-index-view',figure,text('井迹按已登记的 IL／XL 平面坐标显示。垂向基准待核定。'),selection);
}

export async function wellWorkbench(ctx,sceneId) {
  const model=ctx.model;
  if(model?.scientific_type!=='s04_field_prior')return null;
  const payload=await modelData(ctx);
  const wells=Object.values(payload.objects).filter(record=>record.marker==='首个登记完井点').map(record=>record.well);
  const selected=wells.includes(ctx.options.wellFilter)?ctx.options.wellFilter:'';
  const mode=ctx.options.wellCoordinates==='index'?'index':'engineering';
  const match=record=>!selected||record.well===selected;
  const segments=Object.entries(payload.objects).filter(([id,record])=>!id.startsWith('轨迹:')&&Number.isFinite(record.WI)&&match(record));
  const inspector=div('v3-well-selection',text('选择井或完井段查看登记值。'));
  const completionChoice=select([['','选择完井段'],...segments.map(([id])=>[id,id])],'',pick,'选择完井段');
  const restore=segments.some(([id])=>id===ctx.options.wellCompletionId)?ctx.options.wellCompletionId:null;
  const traceAction=btn('查看原生体素证据',()=>ctx.next('v3/47',{
    completionId:completionChoice.value,ledgerPiece:completionChoice.value===restore?ctx.options.wellLedgerPiece??null:null,
  }),{disabled:true});
  const reviewPane=div('v3-completion-review');
  const reviewAction=sceneId==='11'&&writable(ctx)?btn('记录候选意见',()=>openReview(completionChoice.value),{disabled:true}):null;
  async function reviews(id) {
    const result=await ctx.get(ctx.projectPath('decisions'));
    return result.items.filter(item=>item.decision_kind==='completion_review'&&item.model_id===model.id&&item.completion_id===id)
      .sort((a,b)=>b.version-a.version||String(b.created_at).localeCompare(String(a.created_at)));
  }
  function displayReview(id) {
    if(sceneId!=='11')return;
    fill(ctx,reviewPane,async()=>{
      const [latest]=await reviews(id);
      return latest?kv([['候选意见',reviewStates[latest.decision_state]],['意见版本',latest.version],['说明',latest.note]]):text('尚无登记的候选意见。');
    });
  }
  async function openReview(id) {
    if(!id)return;
    try {
      const [previous]=await reviews(id);
      if(ctx.signal.aborted||completionChoice.value!==id)return;
      const state=select(Object.entries(reviewStates),previous?.decision_state??'unresolved',null,'核对意见');
      const note=textarea('',{rows:3,maxlength:1200,'aria-label':'说明'});
      modal('记录完井意见',stack(kv([['模型',model.id],['完井段',id],['上个意见版本',previous?.version]]),
        field('核对意见',state),field('说明',note)),'保存意见版本',async()=>{
        await ctx.write(ctx.projectPath('decisions'),{
          name:`完井 ${id} 核对意见`,model_id:model.id,completion_id:id,parent_id:previous?.id??null,
          decision_kind:'completion_review',decision_state:state.value,note:note.value,
        });
        displayReview(id);
        ctx.notify('完井意见已登记');
      });
    } catch(error) {
      if(!ctx.signal.aborted)ctx.notify(error.message,true);
    }
  }
  const layers=payload.scene.layers.filter(layer=>wellLayers.has(layer.name));
  const scene={...payload.scene,layers:layers.map(layer=>selected ? filterLayer(layer,id=>match(payload.objects[String(id)]??{})) : layer)
    .filter(layer=>layer.ids.length)};
  const view=mode==='engineering'?viewerGroup(ctx,[{scene}],{
    pick:hit=>pick(String(hit.id)),ready:()=>{if(restore)pick(restore);},
  }):null;
  if(!view&&restore)pick(restore);
  function pick(id) {
    const record=payload.objects[id];
    if(!record)return;
    if(Number.isFinite(record.WI)) {
      completionChoice.value=id;
      inspector.dataset.completion=id;
      traceAction.disabled=!record.pieces?.length;
      if(reviewAction)reviewAction.disabled=false;
      displayReview(id);
    }
    inspector.replaceChildren(kv([['对象',id],['井',record.well],['宿主节点',record.node],['WI',record.WI],
      ['空间基准',model.coordinate_status],['模型',model.id]]));
    const groups=scene.layers.filter(layer=>layer.ids.some(value=>String(value)===id)).map(layer=>[layer.name,[id]]);
    const count=view?.viewers[0]?.selectObjects(groups)??0;
    view?.body.querySelector('.v3-scene-cell')?.setAttribute('data-selected-members',String(count));
  }
  const controls=stack(field('井',select([['','全部已登记井'],...wells.map(well=>[well,well])],selected,
    wellFilter=>ctx.update({wellFilter}),'查看井位')),
    field('坐标模式',select([['engineering','工程坐标'],['index','井震平面索引']],mode,
      wellCoordinates=>ctx.update({wellCoordinates}),'井位坐标模式')),
    mode==='index'?field('底图属性',select((ctx.catalog?.attributes??[]).map(attr=>[attr.id,attr.name]),
      ctx.options.wellAttribute??'C',wellAttribute=>ctx.update({wellAttribute}),'井位底图属性')):null,
    field('完井段',completionChoice),inspector,reviewPane);
  const results={
    '05':{'井轨迹表':registeredTable(ctx,'well_trajectory',match),'完井记录':registeredTable(ctx,'completion_trace',match,record=>pick(record.completion_id)),
      '配准检查':registeredTable(ctx,'well_registration',match)},
    '11':{'井节点列表':()=>table(['井','工程坐标'],wells.filter(well=>!selected||well===selected).map(well=>[well,payload.objects[well]?.xyz])),
      '候选接入':registeredTable(ctx,'completion_trace',match,record=>pick(record.completion_id)),'配准证据':registeredTable(ctx,'well_registration',match)},
  };
  return {body:view?.body??await wellIndexView(ctx,selected),side:controls,resultTabs:results[sceneId],
    actions:[traceAction,reviewAction,...roles.map(role=>reviewDownload(ctx,role))],status:'已登记井轨迹与完井'};
}

export function roiWellCandidates(ctx,bounds,trajectory) {
  if(!trajectory)return empty('当前模型没有登记井轨迹供选区检查');
  const hit=new Map();
  const [[il0,il1],[xl0,xl1]]=bounds;
  for(const row of trajectory.rows) {
    const p=nativePoint(row,'IL');
    if(!p||p[0]<il0||p[0]>il1||p[1]<xl0||p[1]>xl1)continue;
    const old=hit.get(row.well)??{n:0,depths:new Set()};
    old.n++;
    if(row.vertical_status)old.depths.add(row.vertical_status);
    hit.set(row.well,old);
  }
  return stack(kv([['平面 IL 范围',bounds[0]],['平面 XL 范围',bounds[1]],['目标 k 范围',bounds[2]],
    ['轨迹文件',trajectory.binding.relative_path]]),text('表中列出平面索引命中的井轨迹采样点。完井覆盖仍需核对垂向基准。'),
    table(['井','平面范围内采样点','垂向状态'],[...hit].map(([well,entry])=>[well,entry.n,[...entry.depths]])),
    reviewDownload(ctx,'well_registration'));
}


export async function nativeCompletionEvidence(ctx,id) {
  const model=ctx.model;
  const attr=ctx.catalog?.attributes?.find(record=>record.id==='C');
  const archive=btn('查看归档解释证据',()=>ctx.update({completionId:null,ledgerPiece:null}));
  if(!model||!attr)return {body:empty('当前版本未登记完井源证据'),actions:[archive]};
  const trace=await ctx.get(`/models/${encodeURIComponent(model.id)}/scientific`,{
    project_id:ctx.project.id,id,detail:'completion_source',
  });
  const piece=trace.pieces.find(item=>String(item.piece)===String(ctx.options.ledgerPiece))??trace.pieces[0];
  if(!piece)return {body:empty('当前完井没有登记源片段'),actions:[archive]};
  const [il,xl,k]=piece.indices;
  const query={attr:attr.id,model_version_id:null};
  const [sample,section,modelScene]=await Promise.all([
    ctx.science('point',{...query,il,xl,k}),
    ctx.science('scene',{...query,view:'seismic',axis:'inline',index:il,limit:5200,
      row0:Math.max(attr.origin[2],k-25),row1:Math.min(attr.origin[2]+attr.shape[2]-1,k+25),
      col0:Math.max(attr.origin[1],xl-40),col1:Math.min(attr.origin[1]+attr.shape[1]-1,xl+40)}),
    modelData(ctx),
  ]);
  section.layers.push({name:'原生来源点',kind:'node',primitive:'points',namespace:section.model,
    xyz:[xl,il,k],ids:[`source:${piece.piece}`],color:tokens.objects.W,pointSize:12});
  const engineering={...modelScene.scene,layers:modelScene.scene.layers.filter(layer=>wellLayers.has(layer.name))
    .map(layer=>filterLayer(layer,key=>modelScene.objects[String(key)]?.well===trace.well)).filter(layer=>layer.ids.length)};
  const viewer=viewerGroup(ctx,[{name:'工程完井轨迹',scene:engineering},{name:'原生地震属性剖面',scene:section}],{
    sync:false,ready:highlight,
    pick:(hit,panel)=>{
      if((panel.scene===engineering&&hit.id===trace.completion_id)||
         (panel.scene===section&&hit.id===`source:${piece.piece}`))highlight();
    },
  });
  function highlight() {
    const [wellView,sourceView]=viewer.viewers;
    const counts=[wellView.selectObjects([['completion',[trace.completion_id]]]),
      sourceView.selectObjects([['原生来源点',[`source:${piece.piece}`]]])];
    viewer.body.querySelectorAll('.v3-scene-cell').forEach((cell,index)=>{cell.dataset.selectedMembers=String(counts[index]);});
    viewer.body.dataset.completionLinked=trace.completion_id;
  }
  const link={modelId:model.id,completionId:trace.completion_id,ledgerPiece:String(piece.piece),attr:attr.id,point:piece.indices};
  const showSlice=btn('在三向剖面查看样点',()=>ctx.next('v3/04',{attr:attr.id,point:piece.indices,range:null,completionEvidenceLink:link}));
  const showWell=btn('返回井节点',()=>ctx.next('v3/11',{
    wellCoordinates:'engineering',wellFilter:trace.well,wellCompletionId:trace.completion_id,wellLedgerPiece:String(piece.piece),
  }));
  const nominal=trace.model_coordinate_status==='nominal_same_datum_unverified';
  const summary=()=>kv([['完井',trace.completion_id],['宿主节点',trace.node],['原生索引',piece.indices],
    ['模型',model.id],['完井空间状态',trace.coordinate_status],
    ['井震配准',nominal?'井震垂向基准待核实':trace.model_coordinate_status]]);
  const cavityState=piece.cavity_sample==null||sample.value==null?'待复核':
    (Math.abs(piece.cavity_sample-sample.value)<=Math.abs(piece.cavity_sample)*1e-7?'样值一致':'样值待复核');
  const sourceSample=()=>kv([['属性',attr.name],['登记样值',piece.cavity_sample],['原始样值',sample.value],
    ['样值核对',cavityState],['来源',sample.source],['原生索引',piece.indices]]);
  const body=stack(el('h3',{},'完井来源线索'),viewer.body);
  return {body,side:stack(field('源片段',select(trace.pieces.map(item=>[item.piece,String(item.piece)]),piece.piece,
    ledgerPiece=>ctx.update({ledgerPiece}),'完井源片段')),summary(),text('关联依据为登记井深区间和原生索引。两侧视窗分别使用各自坐标。')),
    resultTabs:{'体素归属':()=>table(['片段','IL／XL／k','井深起点','井深终点','记录状态'],trace.pieces.map(item=>[
      btn(String(item.piece),()=>ctx.update({ledgerPiece:String(item.piece)}),{kind:'mini'}),item.indices,item.md_in,item.md_out,item.coordinate_status
    ])),'属性样本':sourceSample,'数据来源':()=>kv([['源文件',trace.ledger],['来源资产',trace.ledger_asset_id],['登记摘要',trace.ledger_registered_sha256],
      ['记录摘要',trace.ledger_sha256],['归属摘要',trace.mapping_sha256]])},
    actions:[showSlice,showWell,archive,btn('导出完井证据',()=>exportJSON('完井来源证据',{...trace,selected_piece:piece.piece,sample}))],
    status:'登记完井与原生样点'};
}
