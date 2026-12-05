import { btn, div, el, empty, exportJSON, field, kv, row, saveFile, select, stack, table, text, why } from './ui-core.js';
import { modelData, viewerGroup } from './v3-science.js';
import { downloadLink } from './ui-workspace.js';
import { printSvg, svgToPng } from './v3-export.js';
import { palette, schemeColor } from './v3-theme.js';
import { tokens } from './v3-tokens.js';
import { exportPathProfile, makePathProfile, profileChart, profileSampleDetail } from './v4-path-profile.js';

const planes = {'IL-XL':[0,1], 'IL-k':[0,2], 'XL-k':[1,2]};
const nativeXYZ = ([il,xl,k]) => [xl,il,k];
const nativeIndices = ([x,y,z]) => [y,x,z];
const projectionScenes = new Set(['49','50','52']);
const supportScenes = new Set(['49','50','54']);
const pathLabel = path => `${path.well_a} → ${path.well_b} · ${path.kind==='primary'?'主候选':'备选'}`;
const mediumColor = medium => tokens.objects[medium==='Mv'?'M':medium];
const SVG_NS = 'http://www.w3.org/2000/svg';
const typeLabels={path:'路径',patch:'通道片区',edge:'计算连接',node:'计算节点',completion:'源完井接触点',
  engineering_completion:'工程完井连接',unassigned:'未归属洞穴',well:'已登记井轨迹'};
const nativePickKinds=new Set(['node','edge','patch','completion','unassigned']);

export function projectPath(indices, plane) {
  const [u,v] = planes[plane];
  return indices.map(point => [point[u],point[v]]);
}

export function pathColors(paths) {
  const used=new Set();
  const colors=new Map();
  for(const id of paths.map(path=>path.id).sort()) {
    const first=palette.indexOf(schemeColor(id));
    const order=palette.map((_,index)=>palette[(first+index)%palette.length]);
    const color=order.find(candidate=>!used.has(candidate))??order[0];
    colors.set(id,color);
    used.add(color);
  }
  return colors;
}

export function pathSegments(path, color=schemeColor(path.id)) {
  const ids = [], xyz = [];
  for (let step=1;step<path.indices.length;step++) {
    xyz.push(...nativeXYZ(path.indices[step-1]),...nativeXYZ(path.indices[step]));
    ids.push(String(step));
  }
  return {name:pathLabel(path), kind:'path', namespace:path.id, primitive:'lines', ids, xyz, color};
}

export function pathsForEdge(paths, edge) {
  return paths.filter(path=>path.crossings.some(crossing=>crossing.edge_id===edge)).map(path=>path.id);
}

function svgEl(tag, attrs, value) {
  const element=document.createElementNS(SVG_NS,tag);
  for (const [key,property] of Object.entries(attrs)) element.setAttribute(key,property);
  if(value!=null)element.textContent=value;
  return element;
}

export function planSegments(track) {
  const segments=[];
  let segment=[];
  for(const sample of track.samples) {
    if(sample.plan) segment.push(sample.plan);
    else {
      if(segment.length>1) segments.push(segment);
      segment=[];
    }
  }
  if(segment.length>1) segments.push(segment);
  return segments;
}

function projection(paths, geometry, plane, visible, colors, planTracks, onSelect) {
  const width=690,height=515,padding=56;
  const lines=paths.map(path=>({path,points:projectPath(path.indices,plane)}));
  const wellsInPlan=planTracks.map(track=>({id:track.id,segments:planSegments(track)}));
  const occupied=visible ? geometry?.patches??[] : [];
  const background=visible ? geometry?.background : null;
  const bounds=[Infinity,Infinity,-Infinity,-Infinity];
  for(const collection of [...lines.map(line=>line.points),...occupied.map(patch=>patch.occupancy),background?.occupancy??[],
    ...wellsInPlan.flatMap(track=>track.segments)]) {
    for(const [x,y] of collection) {
      bounds[0]=Math.min(bounds[0],x-0.5); bounds[1]=Math.min(bounds[1],y-0.5);
      bounds[2]=Math.max(bounds[2],x+0.5); bounds[3]=Math.max(bounds[3],y+0.5);
    }
  }
  const spans=[bounds[2]-bounds[0],bounds[3]-bounds[1]];
  const scale=Math.min((width-2*padding)/spans[0],(height-2*padding)/spans[1]);
  const xStart=(width-scale*spans[0])/2,yStart=(height-scale*spans[1])/2;
  const deeper=plane.endsWith('-k');
  const x=value=>xStart+(value-bounds[0])*scale;
  const y=value=>yStart+(deeper?value-bounds[1]:bounds[3]-value)*scale;
  const svg=svgEl('svg',{xmlns:SVG_NS,viewBox:`0 0 ${width} ${height}`,role:'group','font-family':'Microsoft YaHei, sans-serif','font-size':12,
    'aria-label':`${plane} 原生索引正交投影`});
  svg.append(svgEl('rect',{width,height,fill:'#fff'}));
  const [u,v]=plane.split('-');
  svg.append(svgEl('text',{x:width/2,y:height-16,'text-anchor':'middle',fill:'#304765'},`${u}（索引）`),
    svgEl('text',{x:16,y:26,fill:'#304765'},`${v}（索引）`));
  const ticks=axis=>Array.from({length:5},(_,i)=>Math.round(bounds[axis]+i*spans[axis]/4));
  for(const value of new Set(ticks(0))) {
    svg.append(svgEl('line',{x1:x(value),x2:x(value),y1:yStart-6,y2:height-yStart+6,stroke:'#dfebf4'}),
      svgEl('text',{x:x(value),y:height-yStart+23,'text-anchor':'middle','font-size':11,fill:'#304765'},value));
  }
  for(const value of new Set(ticks(1))) {
    svg.append(svgEl('line',{x1:xStart-6,x2:width-xStart+6,y1:y(value),y2:y(value),stroke:'#dfebf4'}),
      svgEl('text',{x:xStart-11,y:y(value)+3,'text-anchor':'end','font-size':11,fill:'#304765'},value));
  }
  const fixed=value=>value.toFixed(3);
  const size=fixed(scale);
  const footprint=points=>points.map(([a,b])=>`M${fixed(x(a)-scale/2)} ${fixed(y(b)-scale/2)}h${size}v${size}h-${size}z`).join('');
  if(background?.occupancy.length) {
    const shape=svgEl('path',{d:footprint(background.occupancy),fill:mediumColor('C'),opacity:0.25,'data-unassigned':'cavity'});
    shape.append(svgEl('title',{},'未归属洞穴占据范围'));
    svg.append(shape);
  }
  for(const patch of occupied) {
    const data=footprint(patch.occupancy);
    const shape=svgEl('path',{d:data,fill:mediumColor(patch.medium),opacity:0.31,'data-patch':patch.patch});
    shape.append(svgEl('title',{},`片区 ${patch.patch} · ${patch.occupancy.length} 个占据像元`));
    svg.append(shape);
    shape.addEventListener('click',()=>onSelect('patch',patch.patch));
  }
  for(const track of wellsInPlan) {
    for(const segment of track.segments) {
      const trace=svgEl('polyline',{points:segment.map(([a,b])=>`${fixed(x(a))},${fixed(y(b))}`).join(' '),
        fill:'none',stroke:'#3C5488','stroke-width':2,'stroke-dasharray':'5 3',
        'vector-effect':'non-scaling-stroke',tabindex:0,role:'button','aria-label':`${track.id} 平面井迹`,'data-well':track.id});
      trace.append(svgEl('title',{},`${track.id} · 登记的 IL / XL 平面井迹`));
      trace.addEventListener('click',()=>onSelect('well',track.id));
      trace.addEventListener('keydown',event=>{
        if(event.key==='Enter'||event.key===' '){event.preventDefault();onSelect('well',track.id);}
      });
      svg.append(trace);
    }
  }
  const wells=new Set();
  for(const {path,points} of lines) {
    const c=colors.get(path.id);
    const geometry=svgEl('polyline',{points:points.map(([a,b])=>`${fixed(x(a))},${fixed(y(b))}`).join(' '),
      fill:'none',stroke:c,'stroke-width':2,'vector-effect':'non-scaling-stroke',tabindex:0,role:'button',
      'aria-label':pathLabel(path),'data-path':path.id});
    geometry.append(svgEl('title',{},pathLabel(path)));
    geometry.addEventListener('click',()=>onSelect('path',path.id));
    geometry.addEventListener('keydown',event=>{
      if(event.key==='Enter'||event.key===' '){event.preventDefault();onSelect('path',path.id);}
    });
    svg.append(geometry);
    [[path.well_a,points.at(0)],[path.well_b,points.at(-1)]].forEach(([name,[a,b]])=>{
      if(wells.has(name))return;
      wells.add(name);
      svg.append(svgEl('circle',{cx:x(a),cy:y(b),r:3.3,fill:'#3C5488'}),
        svgEl('text',{x:x(a)+5,y:y(b)-6,'font-size':10,fill:'#263b59'},name));
    });
  }
  return svg;
}

function networkLayers(network) {
  const layers=[];
  if(!network)return layers;
  const nodes=Object.fromEntries(network.nodes.map(node=>[node.id,node]));
  for(const medium of ['C','F','Mv']) {
    const values=network.nodes.filter(node=>node.medium===medium);
    if(values.length)layers.push({name:`计算节点 ${medium}`,kind:'node',namespace:'network',primitive:'points',
      ids:values.map(node=>node.id),xyz:values.flatMap(node=>nativeXYZ(node.indices)),color:mediumColor(medium),pointSize:7});
  }
  for(const kind of ['flow','exchange']) {
    const values=network.edges.filter(edge=>edge.kind===kind);
    if(values.length)layers.push({name:kind==='flow'?'主流动边':'介质交换边',kind:'edge',namespace:'network',primitive:'lines',
      ids:values.map(edge=>edge.id),xyz:values.flatMap(({a,b})=>[...nativeXYZ(nodes[a].indices),...nativeXYZ(nodes[b].indices)]),
      color:kind==='flow'?'#3C5488':'#8491B4',opacity:0.58});
  }
  return layers;
}

function supportLayers(geometry) {
  return ['C','F','Mv'].flatMap(medium=>{
    const patches=geometry?.patches?.filter(patch=>patch.medium===medium)??[];
    if(!patches.length)return [];
    return [{name:`源体素 ${medium}`,kind:'patch',namespace:'source',primitive:'points',
      ids:patches.flatMap(patch=>patch.points.map(()=>patch.patch)),
      xyz:patches.flatMap(patch=>patch.points.flatMap(nativeXYZ)),color:mediumColor(medium),opacity:0.32,pointSize:3}];
  });
}

function engineeringTrackScene(model, wellRecords, completions) {
  const layers=wellRecords.tracks.filter(track=>track.samples.length>1).map(track=>{
    const xyz=[];
    const ids=[];
    for(let i=1;i<track.samples.length;i++) {
      xyz.push(...track.samples[i-1].deck_xyz_m,...track.samples[i].deck_xyz_m);
      ids.push(String(i));
    }
    return {name:track.id,kind:'well_track',namespace:track.id,primitive:'lines',ids,xyz,color:tokens.objects.W};
  });
  if(completions.length)layers.push({name:'工程完井连接',kind:'engineering_completion',namespace:model,primitive:'lines',
    ids:completions.map(row=>row.id),xyz:completions.flatMap(row=>[...row.xyz_in,...row.xyz_out]),color:tokens.objects.completion});
  if(!layers.length)return null;
  return {model,source:wellRecords.source.filename,domain:'nominal_m',axes:wellRecords.engineering_axes,
    zMode:'native-k',layers};
}

export async function pathWorkbench(ctx, id) {
  if(!ctx.model)return {body:empty('请选择模型')};
  const model=ctx.model.id, project=ctx.project.id;
  const endpoint=`/models/${encodeURIComponent(model)}`;
  const dataset=await ctx.get(`${endpoint}/paths`,{project_id:project});
  if(dataset.model_id!==model||dataset.project_id!==project)throw Error('路径响应与当前项目或模型不一致');
  if(!dataset.available)return {body:empty('当前版本没有已登记的路径结果',dataset.message),state:'empty'};
  const all=dataset.paths;
  const colors=pathColors(all);
  const target=ctx.options.pathEvidenceTarget;
  const matching=target?.kind==='edge' ? pathsForEdge(all,target.id) :
    target?.kind==='node' ? all.filter(path=>path.nodes.includes(target.id)).map(path=>path.id) : null;
  const checked=ctx.options.pathFilter??matching;
  const paths=Array.isArray(checked) ? all.filter(path=>checked.includes(path.id)) : all;
  const plane=Object.hasOwn(planes,ctx.options.pathPlane)?ctx.options.pathPlane:'IL-XL';
  const showProjection=projectionScenes.has(id);
  const show3D=id!=='50';
  const needsSupport=supportScenes.has(id);
  const showBackground=ctx.options.pathBackground!==false;
  let geometry=null;
  if(needsSupport&&(paths.length||id==='54'&&target)) {
    const representation=id==='50'?'projection':id==='54'?'spatial':'both';
    const result=await ctx.get(`${endpoint}/path-geometry`,{project_id:project,plane,representation,
      selection:paths.map(path=>path.id).join('|'),network:id==='54'?'true':null,background:showBackground?'true':null});
    if(result.model_id!==model||(result.available&&(result.project_id!==project||result.plane!==plane)))
      throw Error('通道响应与当前项目、版本或投影平面不一致');
    if(result.available)geometry=paths.length?result:{...result,patches:[],background:null,voxel_count:0,points_displayed:0};
  }
  const planAvailable=showProjection&&plane==='IL-XL';
  const showPlan=planAvailable&&ctx.options.pathWellPlan===true;
  const showEngineering=id==='54'&&ctx.options.pathEngineerWells===true;
  let wellRecords=null;
  if(paths.length&&(showPlan||showEngineering)) {
    const result=await ctx.get(`${endpoint}/path-wells`,{project_id:project,selection:paths.map(path=>path.id).join('|')});
    if(result.model_id!==model||result.project_id!==project)throw Error('井轨迹响应与当前项目或模型不一致');
    if(result.available) {
      const expected=paths.map(path=>path.id).sort();
      if(JSON.stringify(result.paths)!==JSON.stringify(expected)||result.plan_axes.join('/')!=='IL/XL')
        throw Error('井轨迹响应与所选路径或原生平面轴不一致');
      wellRecords=result;
    }
  }
  const inspector=div('v4-path-selection',text('选择路径、几何片区或计算连接以查看来源。'));
  const sections=div('v4-path-section');
  const projected=div('v4-path-projection');
  const sourceRecords=()=>kv([['源类型','已归档的地震约束路径搜索'],['模型',model],['原始坐标','IL / XL / k 索引'],
    ['路径点源摘要',dataset.files['路径三维坐标.csv'].sha256],['节点归属摘要',dataset.mapping_sha256],
    ['通道标签源摘要',geometry?.source.labels_sha256],['完井源表摘要',dataset.completion_source?.sha256],['井轨迹源表摘要',wellRecords?.source.sha256],['坐标基准',dataset.coordinate_status]]);
  let selected = null;
  let selectionEvidence=null;
  let selectedHits=[];
  let selectedIDs=[];
  let view=null;
  let engineerView=null;
  let engineerScene=null;
  const layers=[];
  const figureBlockers=[];
  if(needsSupport)layers.push(...supportLayers(geometry));
  if(geometry?.background?.points.length)layers.push({name:'未归属洞穴',kind:'unassigned',namespace:'background',primitive:'points',
    ids:geometry.background.patch_ids,xyz:geometry.background.points.flatMap(nativeXYZ),color:mediumColor('C'),opacity:0.26,pointSize:3});
  const contacts=[...new Map(paths.flatMap(path=>path.completion_contacts??[]).map(contact=>[contact.id,contact])).values()];
  let engineeringModel=null;
  if(showEngineering&&wellRecords) {
    try {engineeringModel=await modelData(ctx);}
    catch(error) {
      if(ctx.signal.aborted)throw error;
      figureBlockers.push(`工程完井连接读取失败。${why(error)}`);
    }
  }
  const engineeringWells=new Set(wellRecords?.tracks.map(track=>track.id)??[]);
  const engineeringCompletions=(engineeringModel?.scene.layers.find(layer=>layer.name==='completion')?.ids??[])
    .map(key=>engineeringModel.objects[key]).filter(record=>record&&engineeringWells.has(record.well));
  const matchingCompletions=contact=>engineeringCompletions.filter(row=>row.well===contact.well&&row.pieces?.includes(contact.id));
  const completionAnchors=row=>contacts.filter(contact=>contact.well===row.well&&row.pieces?.includes(contact.id));
  if(contacts.length)layers.push({name:'源完井接触点',kind:'completion',namespace:'completion',primitive:'points',
    ids:contacts.map(contact=>contact.id),xyz:contacts.flatMap(contact=>nativeXYZ(contact.indices)),color:tokens.objects.W,pointSize:8});
  if(id==='54') {
    layers.push(...networkLayers(geometry?.network));
    if(!geometry?.network)figureBlockers.push('当前模型缺少同源计算节点锚点。');
    if(target&&paths.length===0)figureBlockers.push('当前对象暂无登记通道，请查阅模型记录。');
  }
  const trace = id==='53'&&paths.length ? await makePathProfile(ctx,paths,colors) : null;
  const measured=trace?.profile;
  let pickedStep=null;
  let plot=null;
  if(measured) {
    layers.push(...trace.slices);
    layers.push({name:'沿程原始样点',kind:'profile_sample',namespace:measured.path_id,primitive:'points',
      ids:measured.samples.map(row=>String(row.step)),xyz:measured.samples.flatMap(row=>nativeXYZ(row.indices)),
      color:trace.color,pointSize:3,opacity:0.32});
    sections.replaceChildren(trace.summary());
    sections.dataset.overlay=trace.slices.length?'attribute':'none';
  } else if(trace?.message) {
    figureBlockers.push(trace.message);
  }
  layers.push(...paths.map(path=>pathSegments(path,colors.get(path.id))));
  function highlight() {
    const matchingPaths=paths.filter(path=>selectedIDs.includes(path.id));
    const relatedEdges=new Set(matchingPaths.flatMap(path=>path.crossings.map(crossing=>crossing.edge_id)));
    const relatedNodes=new Set(matchingPaths.flatMap(path=>path.nodes));
    const relatedPatches=new Set(matchingPaths.flatMap(path=>path.patches));
    const relatedCompletions=new Set(selectionEvidence?.completion_piece_ids??[]);
    const selection=layers.flatMap(layer=>{
      if(layer.kind==='profile_sample'&&pickedStep!==null)return [[layer.name,[String(pickedStep)]]];
      if(layer.kind==='path'&&selectedIDs.includes(layer.namespace)) {
        return [[layer.name,measured&&pickedStep!==null?[String(Math.max(1,pickedStep))]:layer.ids]];
      }
      if(selected?.kind==='path'&&layer.kind==='edge')return [[layer.name,layer.ids.filter(value=>relatedEdges.has(value))]];
      if(selected?.kind==='path'&&layer.kind==='node')return [[layer.name,layer.ids.filter(value=>relatedNodes.has(value))]];
      if(selected?.kind==='path'&&layer.kind==='patch')return [[layer.name,layer.ids.filter(value=>relatedPatches.has(value))]];
      if(selected?.kind==='group'&&selected.method==='ctrl') {
        return [[layer.name,selectedHits.filter(hit=>hit.layer===layer.name).map(hit=>hit.id)]];
      }
      if(layer.kind==='completion'&&relatedCompletions.size)return [[layer.name,layer.ids.filter(id=>relatedCompletions.has(id))]];
      if(layer.kind===selected?.kind&&layer.ids.includes(selected.value))return [[layer.name,[selected.value]]];
      return [];
    });
    if(view?.viewers[0]&&selected?.method!=='box')view.body.dataset.highlightedCount=String(view.viewers[0].selectObjects(selection));
    if(engineerView?.viewers[0]&&engineerScene) {
      const linked=new Set(matchingPaths.flatMap(path=>[path.well_a,path.well_b]));
      if(selectionEvidence?.well)linked.add(selectionEvidence.well);
      const completion=selectionEvidence?.engineering_completion_id;
      const targets=engineerScene.layers.filter(layer=>linked.has(layer.namespace)).map(layer=>[layer.name,layer.ids]);
      if(completion!=null)targets.push(['工程完井连接',[completion]]);
      engineerView.body.dataset.highlightedCount=String(engineerView.viewers[0].selectObjects(targets));
    }
    projected.dataset.selectedPaths=JSON.stringify(selectedIDs);
    projected.querySelectorAll('[data-well]').forEach(element=>{
      const active=selected?.kind==='well'&&selected.value===element.dataset.well;
      element.setAttribute('stroke-width',active?'4':'2');
    });
    projected.querySelectorAll('[data-path]').forEach(element=>{
      const active=selectedIDs.includes(element.dataset.path);
      element.setAttribute('stroke-width',active?'4':'2');
      element.setAttribute('opacity',!selectedIDs.length||active?'1':'0.48');
    });
    projected.querySelectorAll('[data-patch]').forEach(element=>{
      const active=selected?.kind==='patch'&&String(selected.value)===element.dataset.patch;
      element.setAttribute('stroke',active?tokens.objects.W:'none');
      element.setAttribute('stroke-width',active?'0.65':'0');
    });
  }
  function linkedPathIds(kind,value,pieces=[]) {
    if(kind==='path')return paths.some(path=>path.id===value)?[value]:[];
    if(kind==='edge')return pathsForEdge(paths,value);
    if(kind==='patch')return paths.filter(path=>path.patches.includes(value)).map(path=>path.id);
    if(kind==='node')return paths.filter(path=>path.nodes.includes(value)).map(path=>path.id);
    if(kind==='well')return paths.filter(path=>path.well_a===value||path.well_b===value).map(path=>path.id);
    if(kind==='completion')pieces=[value];
    if(!pieces.length)return [];
    return paths.filter(path=>path.completion_pieces.some(piece=>pieces.includes(piece))).map(path=>path.id);
  }
  function pick(kind,value,step,hit) {
    if(kind==='path'&&measured&&measured.path_id!==value) {
      ctx.update({pathProfileId:value,pathProfileStep:step??0,pathSliceIndex:null});
      return;
    }
    selected={kind,value};
    selectedHits=hit?[hit]:[];
    if(kind!=='path')pickedStep=null;
    const patch=kind==='patch'?geometry?.patches.find(item=>item.patch===value):null;
    const node=kind==='node'?geometry?.network?.nodes.find(item=>item.id===value):null;
    const edge=kind==='edge'?geometry?.network?.edges.find(item=>item.id===value):null;
    const contact=kind==='completion'?contacts.find(item=>item.id===value):null;
    const engineering=kind==='engineering_completion'?engineeringCompletions.find(item=>item.id===value):null;
    const anchors=engineering?completionAnchors(engineering):contact?[contact]:[];
    const pieceIds=anchors.map(row=>row.id);
    const matches=contact?matchingCompletions(contact):[];
    const engineeringId=engineering?.id??(matches.length===1 ? matches[0].id : null);
    const track=kind==='well'?wellRecords?.tracks.find(item=>item.id===value):null;
    const station=track?.samples[step];
    const chosen=kind==='path'?paths.find(path=>path.id===value):null;
    const sample=Number.isInteger(step)&&chosen?chosen.indices[step]:null;
    selectedIDs=linkedPathIds(kind,value,pieceIds);
    const voxel=hit?.position&&['patch','unassigned'].includes(kind)?nativeIndices(hit.position):null;
    const indices=sample??contact?.indices??node?.indices??voxel??null;
    const well=contact?.well??engineering?.well??track?.id??null;
    const geometryPatch=patch?.patch??node?.patch??(sample?chosen.patches[step]:null);
    const edgeCrossings=edge?paths.flatMap(path=>path.crossings.filter(row=>row.edge_id===edge.id)
      .map(row=>({path_id:path.id,...row}))):null;
    selectionEvidence={kind,id:value,project_id:project,model_id:model,path_ids:selectedIDs,
      coordinate_domain:engineering||track?'nominal_m':'native_index',indices,well,geometry_patch:geometryPatch,
      ...(sample?{step,node_id:chosen.nodes[step]}:{}),
      ...(patch?{voxel_count:patch.voxel_count,medium:patch.medium,source:geometry.source}:{}),
      ...(kind==='unassigned'?{assignment:'unassigned',source:geometry?.source}:{}),
      ...(node?{medium:node.medium,source:geometry.source}:{}),
      ...(edge?{connection_kind:edge.kind,endpoint_node_ids:[edge.a,edge.b],crossings:edgeCrossings,source:geometry.source}:{}),
      ...(contact?{contact_status:contact.status,source:dataset.completion_source}:{}),
      ...(anchors.length?{completion_piece_ids:pieceIds}:{}),
      ...(engineeringId?{engineering_completion_id:engineeringId}:{}),
      ...(engineering?{from_xyz:engineering.xyz_in,to_xyz:engineering.xyz_out,node_id:engineering.node,
        registered_piece_ids:engineering.pieces,coordinate_status:engineering.coordinate_status,
        source:engineeringModel.model.artifact_bindings?.network}:{}),
      ...(track?{station_count:track.samples.length,vertical_status:track.vertical_status,source:wellRecords.source}:{}),
      ...(station?{md:station.md,deck_xyz:station.deck_xyz_m}:{}),
    };
    inspector.replaceChildren(kv([['类型',typeLabels[kind]],['原始 ID',value],['所在模型',model],['关联路径',selectedIDs],
      ['原始顶点序号',sample?step:null],['原生索引',indices],['井',well],['位置状态',contact?.status??engineering?.coordinate_status],
      ['地震片区',geometryPatch],['计算节点',selectionEvidence.node_id],['介质',selectionEvidence.medium],
      ['原始体素',selectionEvidence.voxel_count],['连接端点',selectionEvidence.endpoint_node_ids],
      ['源完井片段',selectionEvidence.completion_piece_ids],['工程完井编号',engineeringId],
      ['工程连接起点 (m)',engineering?.xyz_in],['工程连接终点 (m)',engineering?.xyz_out],
      ['原始测站数',track?.samples.length],['原始测深 (m)',station?.md],['工程坐标 (m)',station?.deck_xyz_m],
      ['垂向基准',track?.vertical_status]]));
    if(edge) {
      const route=edge.kind==='exchange'?'v4/16':'v4/15';
      inspector.append(btn('定位到模型连接',()=>ctx.next(route,{connectionEvidence:false,object:edge.id}),{kind:'mini'}));
    }
    if(node) {
      const route={C:'v4/12',F:'v4/13',Mv:'v4/14',Mm:'v4/14'}[node.medium];
      if(route)inspector.append(btn('定位到模型节点',()=>ctx.next(route,{voxelEvidence:false,object:String(node.id)}),{kind:'mini'}));
    }
    if(measured&&sample) {
      pickedStep=step;
      ctx.options.pathProfileId=measured.path_id;
      ctx.options.pathProfileStep=step;
      plot?._chart?.cursorAt(step);
      inspector.append(div('v4-path-point',profileSampleDetail(measured,step)));
    }
    highlight();
  }
  const pathHit=hit=>hit.kind==='path'||hit.kind==='profile_sample';
  const hitKey=hit=>JSON.stringify(pathHit(hit)?['path',hit.namespace]:[hit.kind,hit.id]);
  function inspectGroup(hits,method) {
    const objects=new Map();
    for(const hit of hits) {
      const isPath=pathHit(hit);
      if(!isPath&&!nativePickKinds.has(hit.kind))continue;
      const kind=isPath?'path':hit.kind;
      const objectId=isPath?hit.namespace:hit.id;
      const key=hitKey(hit);
      if(objects.has(key))continue;
      const step=isPath?Number(hit.id):null;
      const path=isPath?paths.find(path=>path.id===objectId):null;
      const indices=path?.indices[step]??nativeIndices(hit.position);
      objects.set(key,{kind,id:objectId,step,indices,path_ids:linkedPathIds(kind,objectId),hit});
    }
    const entries=[...objects.values()];
    selected={kind:'group',method};
    selectedHits=entries.map(row=>row.hit);
    pickedStep=null;
    selectedIDs=[...new Set(entries.flatMap(row=>row.path_ids))];
    selectionEvidence={kind:'group',method,project_id:project,model_id:model,coordinate_domain:'native_index',path_ids:selectedIDs,
      objects:entries.map(({hit,...record})=>record),source:{path_files:dataset.files,geometry:geometry?.source}};
    inspector.replaceChildren(div('v4-path-selection-group',
      kv([['识别对象',entries.length],['模型',model],['关联路径',selectedIDs]]),
      entries.length?table(['对象','原生索引','路径'],entries.map(row=>[
        btn(`${typeLabels[row.kind]} ${row.id}`,()=>pick(row.kind,row.id,row.step,row.hit),{kind:'mini'}),row.indices,row.path_ids
      ])):text(method==='box'?'框内没有可查询的对象。':'当前未选中对象。')));
    highlight();
  }
  function togglePick(hit) {
    if(!pathHit(hit)&&!nativePickKinds.has(hit.kind))return false;
    const key=hitKey(hit);
    const retained=selectedHits.filter(item=>hitKey(item)!==key);
    inspectGroup(retained.length===selectedHits.length ? [...retained,hit] : retained,'ctrl');
    return true;
  }
  if(measured) {
    plot=profileChart(trace,step=>pick('path',measured.path_id,step));
    pick('path',measured.path_id,trace.step);
  }
  if(target&&['edge','node'].includes(target.kind))pick(target.kind,target.id);
  if(show3D&&layers.length) {
    const scene={model,source:'原始地震路径搜索成果',domain:'native_index',axes:['XL','IL','k'],zMode:'native-k',layers,
      legend:trace?.legend};
    view=viewerGroup(ctx,[{scene}],{ready:highlight,boxSelect:hits=>inspectGroup(hits,'box'),togglePick,pick:hit=>{
      if(pathHit(hit))pick('path',hit.namespace,Number(hit.id),hit);
      if(nativePickKinds.has(hit.kind))pick(hit.kind,hit.id,null,hit);
    }});
  }
  let drawing=null;
  if(showProjection&&paths.length) {
    drawing=projection(paths,geometry,plane,id!=='52',colors,showPlan?wellRecords?.tracks??[]:[],pick);
    drawing.prepend(svgEl('metadata',{},JSON.stringify({model,project,plane,coordinate_domain:'native_index',
      path_ids:paths.map(path=>path.id),background_voxels:geometry?.background?.voxel_count??0,source_files:dataset.files,geometry_source:geometry?.source,well_trajectory_source:showPlan?wellRecords?.source:null,
      projection:'original voxel centers and unique occupied cells'})));
    projected.append(drawing);
  }
  if(showEngineering&&wellRecords) {
    engineerScene=engineeringTrackScene(model,wellRecords,engineeringCompletions);
    if(engineerScene) engineerView=viewerGroup(ctx,[{scene:engineerScene}],{ready:highlight,pick:hit=>{
      if(hit.kind==='well_track')pick('well',hit.namespace,Number(hit.id));
      if(hit.kind==='engineering_completion')pick(hit.kind,hit.id);
    }});
  }
  if((showPlan||showEngineering)&&!wellRecords)figureBlockers.push('当前模型未登记同源井轨迹。');
  if(wellRecords?.missing_wells.length)figureBlockers.push(`缺少登记轨迹的井 ${wellRecords.missing_wells.join('、')}`);
  const planToggle=el('input',{type:'checkbox',checked:showPlan,'aria-label':'显示平面井迹'});
  planToggle.onchange=()=>ctx.update({pathWellPlan:planToggle.checked});
  const engineeringToggle=el('input',{type:'checkbox',checked:showEngineering,'aria-label':'并排查看工程井轨迹'});
  engineeringToggle.onchange=()=>ctx.update({pathEngineerWells:engineeringToggle.checked});
  const backgroundToggle=el('input',{type:'checkbox',checked:showBackground,'aria-label':'显示未归属洞穴'});
  backgroundToggle.onchange=()=>ctx.update({pathBackground:backgroundToggle.checked});
  const list=div('v4-path-filter');
  for(const path of all) {
    const checkbox=el('input',{type:'checkbox',checked:paths.includes(path),'aria-label':pathLabel(path)});
    checkbox.onchange=()=>ctx.update({pathFilter:all.filter(item=>item===path?checkbox.checked:paths.includes(item)).map(item=>item.id)});
    list.append(el('label',{},checkbox,el('span',{style:`color:${colors.get(path.id)}`},pathLabel(path))));
  }
  const targetWells=[...new Set(all.map(path=>path.well_b))];
  const pair=select([['','全部已登记井对'],...targetWells.map(well=>[well,well])],ctx.options.pathWell??'',well=>
    ctx.update({pathWell:well,pathFilter:well?all.filter(path=>path.well_b===well).map(path=>path.id):null}),'井对');
  const dualViews=engineerView ? [
    el('section',{class:'v4-path-panel','aria-label':'原生通道视图'},el('h3',{},'通道 · 地震原生索引'),view.body),
    el('section',{class:'v4-path-panel','aria-label':'工程井轨迹视图'},el('h3',{},'已登记井轨迹 · 工程坐标'),engineerView.body),
  ] : [view?.body,drawing?projected:null,plot?div('v4-path-profile',plot):null];
  const body=paths.length||view ? div(`v4-path-view ${view&&(drawing||engineerView||plot)?'v4-path-split':''} ${!view&&drawing?'v4-projection-only':''}`,dualViews)
    : empty(target?'当前对象没有关联的登记路径':'请选择至少一条路径');
  const pathTable=()=>table(['路径 ID','顶点','沿程长度（名义米）','源完井片段'],paths.map(path=>[
    btn(path.id,()=>pick('path',path.id,0),{kind:'mini'}),path.indices.length,path.length_nominal_m,path.completion_pieces]));
  const patchTable=()=>table(['源片区','介质','原始体素','涉及路径'],(geometry?.patches??[]).map(patch=>[
    btn(String(patch.patch),()=>pick('patch',patch.patch),{kind:'mini'}),patch.medium,patch.voxel_count,patch.paths]));
  const overlaps=()=>stack(
    table(['计算节点','源几何片区','介质'],(geometry?.network?.nodes??[]).map(node=>[
      btn(String(node.id),()=>pick('node',node.id),{kind:'mini'}),node.patch,node.medium])),
    table(['计算边','记录的路径'],(geometry?.network?.edges??[]).map(edge=>[
      btn(edge.id,()=>pick('edge',edge.id),{kind:'mini'}),pathsForEdge(paths,edge.id)])));

  const exportTitle=`路径投影-${plane}`;
  const printProjection=()=>{
    try { printSvg(drawing,exportTitle); }
    catch(error) { ctx.notify(error.message,true); }
  };
  const exportRaster=async()=>{
    try { saveFile(`${exportTitle}-300dpi.png`,await svgToPng(drawing,300)); }
    catch(error) { ctx.notify(error.message,true); }
  };
  const geometryExport=paths.length?downloadLink(ctx,'导出三维几何 VTP',`${endpoint}/path-vtp`,{
    project_id:project,selection:paths.map(path=>path.id).join('|'),channel:geometry?'true':null,
    background:geometry?.background?'true':null,network:geometry?.network?'true':null,
  },`${model}-paths.vtp`):null;
  return {body,side:stack(field('井对',pair),showProjection?field('投影',select(Object.keys(planes),plane,pathPlane=>ctx.update({pathPlane}),'投影平面')):null,
    list,needsSupport?field('显示未归属洞穴',backgroundToggle):null,planAvailable?field('显示平面井迹',planToggle):null,
    id==='54'?field('并排查看工程井轨迹',engineeringToggle):null,
    engineerView?text('井震垂向基准待核实，两侧视窗使用各自的坐标和相机。'):null,trace?.controls,sections,inspector,...figureBlockers.map(message=>text(message))),
    results:pathTable(),resultTabs:{'路径列表':pathTable,'几何范围':patchTable,'原始属性':()=>measured?trace.summary():sections.cloneNode(true),'网络映射':overlaps,'数据来源':sourceRecords},
    actions:[target?btn('显示全部登记路径',()=>ctx.update({pathEvidenceTarget:null,pathFilter:null,pathWell:null})):null,drawing?btn('导出投影 SVG',()=>saveFile(`${exportTitle}.svg`,new XMLSerializer().serializeToString(drawing),'image/svg+xml')):null,
      drawing?btn('导出投影 300 DPI PNG',exportRaster):null,
      drawing?btn('打印投影／另存 PDF',printProjection):null,
      geometryExport,
      measured?btn('导出沿程原始值 CSV',()=>exportPathProfile(measured)):null,
      btn('导出路径证据',()=>exportJSON('NODSIM路径证据',{...dataset,paths,plane,
        projections:paths.map(path=>({id:path.id,points:projectPath(path.indices,plane)})),geometry_source:geometry?.source,
        points_displayed:geometry?.points_displayed, background_voxels:geometry?.background?.voxel_count??0,
        well_trajectory:wellRecords,path_attribute:measured??null,selection_evidence:selectionEvidence,colors:Object.fromEntries(colors)})),btn('打开对象证据',()=>ctx.go('v3/47'))],
    status:geometry ? `原生索引 · ${geometry.voxel_count.toLocaleString('zh-CN')} 个关联体素${geometry.background?` · ${geometry.background.voxel_count.toLocaleString('zh-CN')} 个未归属洞穴体素`:''}` : '原生索引 · 已登记路径'};
}
