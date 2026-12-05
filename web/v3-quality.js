import { btn, div, el, empty, exportJSON, field, fmt, kv, select, stack, table, text, why } from './ui-core.js';
import { modelData, viewerGroup } from './v3-science.js';

function sampleIndex(flat, shape, origin) {
  if(!Number.isSafeInteger(flat)||flat<0||!shape||!origin)return null;
  const [ni,nx,nk]=shape;
  if(flat>=ni*nx*nk)return null;
  return [Math.floor(flat/(nx*nk))+origin[0],Math.floor(flat/nk)%nx+origin[1],flat%nk+origin[2]];
}

export async function attributeQuality(ctx) {
  const available=ctx.catalog?.attributes??[];
  if(!available.length)return null;
  const chosen=available.find(record=>record.id===ctx.options.qcAttribute)??available[0];
  const params={attr:chosen.id,model_version_id:null};
  const record=await ctx.science('attribute',params);
  const meta=record.metadata;
  const span=(lo,hi)=>lo==null||hi==null?null:[lo,hi];
  const unknown=value=>value==null||/unknown|unverified|conflict/i.test(String(value));
  const checks=[
    ['坐标单位代码',meta.coordinate_units_unique,meta.coordinate_unit_status,unknown(meta.coordinate_unit_status)?'待核实':'已登记'],
    ['坐标比例因子',meta.coordinate_scalar_unique,'原始道头字段','已登记'],
    ['X 坐标范围',span(meta.x_min,meta.x_max),'缩放后道头数值','已登记'],
    ['Y 坐标范围',span(meta.y_min,meta.y_max),'缩放后道头数值','已登记'],
    ['采样间隔字段',meta.interval_unique,'原始数值','已登记'],
    ['垂向域',meta.vertical_domain,'时深状态以登记为准',unknown(meta.vertical_domain)?'待核实':'已登记'],
    ['属性单位',meta.attribute_unit,'物理单位以登记为准',unknown(meta.attribute_unit)?'待核实':'已登记'],
    ['负样点',meta.counts?.negative,'全量审计计数',chosen.id==='M'&&meta.counts?.negative>0?'待核实':'已登记'],
    ['疑似无效码',meta.suspected_sentinel_count,'登记的疑似样点数',meta.suspected_sentinel_count>0?'待核实':'已登记'],
    ['非有限样点',meta.counts?.nonfinite,'全量审计计数',meta.counts?.nonfinite>0?'异常':'已登记'],
  ];
  const source=()=>kv([['属性',record.id],['文件',meta.filename],['样点总数',meta.sample_total],['原始 SHA-256',meta.file_sha256],
    ['审计来源',record.metadata_source],['现有原生源',chosen.available_sources]]);
  const tableOfChecks=()=>table(['检查项','登记值','说明','状态'],checks);
  const indexFor=kind=>sampleIndex(meta[`${kind}_flat_index_0`],meta.shape??record.shape,record.origin);
  const index=indexFor('min');
  const nativeSource=chosen.available_sources?.includes(`segy/${record.id}`)?'segy':
    chosen.available_sources?.includes(`cache/${record.id}`)?'cache':null;
  const readPoint=(indices,backend)=>ctx.science('point',{...params,il:indices[0],xl:indices[1],k:indices[2],...(backend?{source:backend}:{})});
  let verification=[];
  const result=div('v3-attribute-verification');
  const run=btn('执行检查',async()=>{
    run.disabled=true;
    verification=[];
    result.replaceChildren(text('正在读取已登记的极值样点…'));
    try {
      const work=['min','max'].filter(kind=>indexFor(kind));
      const verified=await Promise.all(work.map(async kind=>{
        const indices=indexFor(kind);
        const point=await readPoint(indices,nativeSource);
        const expected=meta.stats?.[kind];
        const same=Number.isFinite(point.value)&&Number.isFinite(expected)&&
          Math.abs(point.value-expected)<=Math.abs(expected)*1e-7;
        return {kind,indices,expected,point,status:same?'一致':'待复核'};
      }));
      if(ctx.signal.aborted)return;
      verification=verified;
      result.replaceChildren(text('原生样点复核完成'),table(['记录','原生坐标','登记样值','原始样值','来源','状态'],
        verification.map(item=>[item.kind==='min'?'最小值':'最大值',item.indices,item.expected,item.point.value,item.point.source,item.status])));
    } catch(error) {
      if(!ctx.signal.aborted)result.replaceChildren(empty('原生样点复核失败',why(error)));
    } finally {run.disabled=false;}
  },{disabled:!nativeSource||!index});
  const extrema=async()=>{
    const seek=index?(verification.find(item=>item.kind==='min')?.point??await readPoint(index)):null;
    return stack(kv([['登记最小值',meta.stats?.min],['登记最大值',meta.stats?.max],['最小值坐标',index],
      ['原始样值',seek?.value],['读取来源',seek?.source],['样点质控',seek?.qc==='suspect_negative'?'疑似负值':seek?.qc]]),
      text('疑似无效码保留在原始样点记录内。'),
      index&&chosen.arbitrary?btn('在三向剖面定位',()=>ctx.next('v3/04',{attr:record.id,point:index,range:null})):null);
  };
  const processing=()=>kv([['审计来源',record.metadata_source],['分位统计方法',meta.quantile_method],
    ['CRC 校验',meta.zip_crc_matches==null?null:meta.zip_crc_matches?'匹配':'待核验'],['登记时文件属性',meta.source_unchanged_size_mtime]]);
  return {body:stack(source(),result,tableOfChecks()),side:field('属性',select(available.map(item=>[item.id,item.name]),chosen.id,
    qcAttribute=>ctx.update({qcAttribute}),'质控属性')),status:'归档质控记录',
    resultTabs:{'检查记录':tableOfChecks,'异常样本':extrema,'处理历史':processing},
    actions:[run,btn('导出质控记录',()=>exportJSON('属性质控',{metadata:meta,source:record.metadata_source,checks,verification}))]};
}

function graphAudit(objects) {
  const nodes=Object.entries(objects).filter(([,record])=>Number.isSafeInteger(record.id));
  const ids=new Set(nodes.map(([id])=>id));
  const edges=Object.entries(objects).filter(([,record])=>['flow','exchange'].includes(record.type));
  const neighbors=new Map([...ids].map(id=>[id,new Set()]));
  const dangling=[], duplicate=[], selfLoops=[], seen=new Set();
  for(const [id,edge] of edges) {
    const ends=[String(edge.a),String(edge.b)];
    if(ends.some(endpoint=>!ids.has(endpoint))) {
      dangling.push(id);
      continue;
    }
    if(ends[0]===ends[1]) {
      selfLoops.push(id);
      continue;
    }
    const identity=`${edge.type}:${ends.slice().sort().join(':')}`;
    if(seen.has(identity))duplicate.push(id);
    seen.add(identity);
    neighbors.get(ends[0]).add(ends[1]);
    neighbors.get(ends[1]).add(ends[0]);
  }
  const undiscovered=new Set(ids);
  const components=[];
  for(const id of ids) {
    if(!undiscovered.delete(id))continue;
    const queue=[id];
    for(let i=0;i<queue.length;i++)for(const adjacent of neighbors.get(queue[i])) {
      if(undiscovered.delete(adjacent))queue.push(adjacent);
    }
    components.push(queue);
  }
  components.sort((a,b)=>b.length-a.length);
  const isolated=[...neighbors].flatMap(([id,adjacency])=>adjacency.size?[]:[id]);
  const missingPV=[], invalidPV=[], invalidParts=[], inconsistentPV=[];
  for(const [id,record] of nodes) {
    if(record.pv==null)missingPV.push(id);
    else if(!Number.isFinite(record.pv)||record.pv<0)invalidPV.push(id);
    if(record.pv_by_medium==null)continue;
    const parts=Object.values(record.pv_by_medium);
    if(typeof record.pv_by_medium!=='object'||Array.isArray(record.pv_by_medium)||
       parts.some(value=>!Number.isFinite(value)||value<0)) {
      invalidParts.push(id);
      continue;
    }
    if(parts.length&&Number.isFinite(record.pv)&&record.pv>=0) {
      const total=parts.reduce((sum,value)=>sum+value,0);
      if(Math.abs(total-record.pv)>1e-8*Math.max(1,Math.abs(record.pv)))inconsistentPV.push(id);
    }
  }
  const completion=Object.entries(objects).filter(([,record])=>typeof record.WI==='number');
  const detached=completion.flatMap(([id,record])=>ids.has(String(record.node))?[]:[id]);
  return {nodes,edges,components,isolated,dangling,duplicate,selfLoops,missingPV,invalidPV,invalidParts,inconsistentPV,completion,detached};
}

export async function topologyQuality(ctx) {
  if(!ctx.model?.scientific_type)return {body:empty('请选择已登记的科学网络版本')};
  const {objects,scene}=await modelData(ctx);
  const audit=graphAudit(objects);
  const checks=[['孤立节点',audit.isolated],['悬空连接',audit.dangling],['重复连接',audit.duplicate],['自环连接',audit.selfLoops],
    ['PV 未登记',audit.missingPV],['PV 无效',audit.invalidPV],['PV 分项无效',audit.invalidParts],
    ['PV 分项不一致',audit.inconsistentPV],['完井宿主待核对',audit.detached]];
  const location=div('v3-check-location',text('选择一个问题或分量定位图元。'));
  const plotted=new Set(scene.layers.flatMap(layer=>Array.from(layer.ids??[],String)));
  const ownershipHash=ctx.model.artifact_bindings?.source_mapping?.sha256;
  let revision=0;
  function highlight(label,members) {
    const token=++revision;
    const ids=new Set(members);
    const endpoints=new Set();
    for(const id of members) {
      const object=objects[id];
      if(plotted.has(id)||!['flow','exchange'].includes(object?.type))continue;
      for(const endpoint of [object.a,object.b].map(String)) {
        if(Number.isSafeInteger(objects[endpoint]?.id)&&plotted.has(endpoint))endpoints.add(endpoint);
      }
    }
    for(const endpoint of endpoints)ids.add(endpoint);
    const selection=scene.layers.filter(layer=>layer.ids?.length).map(layer=>[
      layer.name,Array.from(layer.ids,String).filter(id=>ids.has(id))
    ]);
    const count=view.viewers[0]?.selectObjects(selection)??0;
    view.body.querySelector('.v3-scene-cell')?.setAttribute('data-selected-members',String(count));
    location.replaceChildren(kv([['定位',label],['登记对象数',members.length],['图元数',count],['对象 ID',members.slice(0,20)],
      ['已登记端点',endpoints.size?[...endpoints]:null]]));
    const node=members.length===1 ? objects[members[0]] : null;
    if(!Number.isSafeInteger(node?.id))return;
    const info=el('section',{'aria-label':'源归属记录'},text(ownershipHash?'正在读取源归属…':'此模型未登记源归属资料。'));
    location.append(info);
    if(!ownershipHash)return;
    ctx.get(`/models/${encodeURIComponent(ctx.model.id)}/scientific`,{project_id:ctx.project.id,id:node.id}).then(result=>{
      if(ctx.signal.aborted||token!==revision)return;
      const source=result.object?.source_ownership;
      if(result.model_id!==ctx.model.id||result.object?.id!==node.id||source?.mapping_sha256!==ownershipHash) {
        throw Error('源归属记录与当前模型或对象不一致。');
      }
      info.replaceChildren(kv([['源归属摘要',source.mapping_sha256],['登记片区数',source.geometry_patches],
        ['原生体素数',source.source_voxels],['片区样例',source.examples]]));
    }).catch(error=>{
      if(!ctx.signal.aborted&&token===revision)info.replaceChildren(text(why(error)));
    });
  }
  const view=viewerGroup(ctx,[{scene}],{pick:hit=>highlight('视窗拾取',[String(hit.id)])});
  const findings=()=>table(['本版本的检查项','计数','定位'],checks.map(([name,ids])=>[name,ids.length,
    ids.length?btn('定位 '+name,()=>highlight(name,ids),{kind:'mini'}):null]));
  const components=()=>table(['结构分量','节点数'],audit.components.map((members,i)=>[
    btn(`分量 ${i+1}`,()=>highlight(`分量 ${i+1}`,members),{kind:'mini'}),members.length
  ]));
  const details=()=>kv([['模型',ctx.model.id],['网络来源',scene.source],['节点',audit.nodes.length],['连接',audit.edges.length],
    ['完井记录',audit.completion.length],['结构分量',audit.components.length],['空间基准',ctx.model.coordinate_status],
    ['核对范围','节点、连接、体积分项和完井宿主']]);
  return {body:view.body,side:stack(details(),location),status:'拓扑及参数登记检查',
    resultTabs:{'问题列表':findings,'定位证据':components,'检查日志':details},
    actions:[btn('运行检查',()=>ctx.update({})),btn('导出检查',()=>exportJSON('模型拓扑检查',{
      model:ctx.model.id,source:scene.source,checks:Object.fromEntries(checks),components:audit.components,
    }))]};
}
