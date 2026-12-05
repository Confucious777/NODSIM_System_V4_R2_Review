import { btn, div, empty, exportJSON, kv, loading, pathID, row, stack, table, text } from './ui-core.js';
import { readCSV } from './ui-tabular.js';
import { reviewDownload } from './ui-field-review.js';
import { fill } from './ui-workspace.js';

// A provenance table is bound to the selected model's registered content hash.
export async function readRegistered(ctx,role) {
  const binding=ctx.model?.artifact_bindings?.[role];
  if(!binding)return null;
  const source=ctx.url(`/models/${pathID(ctx.model.id)}/field-files/${role}`,{project_id:ctx.project.id});
  const response=await fetch(source,{signal:ctx.signal});
  if(!response.ok) {
    const payload=await response.json().catch(()=>null);
    const message=payload?.message??payload?.error?.message??`请求失败（HTTP ${response.status}）`;
    throw Object.assign(new Error(message),{status:response.status,payload});
  }
  return {...readCSV(await response.text()),binding};
}

export function registeredTable(ctx,role,filter=()=>true,onSelect) {
  return async()=>{
    const result=await readRegistered(ctx,role);
    if(!result)return empty('该模型未登记此项资料');
    const {columns,binding}=result;
    const rows=result.rows.filter(filter);
    return stack(kv([['文件',binding.relative_path],['SHA-256',binding.sha256],['登记记录数',rows.length]]),
      text(`显示前 ${Math.min(rows.length,60)} 条。`),
      table(columns,rows.slice(0,60).map(record=>columns.map(name=>record[name])),
        {onRow:onSelect?index=>onSelect(rows[index]):undefined}),reviewDownload(ctx,role));
  };
}

export function topologyTable(nodes, edges) {
  const ids = new Set(nodes.map(([key])=>String(key)));
  const used = new Set(edges.flatMap(([,value])=>[String(value.a),String(value.b)]));
  const dangling = edges.filter(([,value])=>!ids.has(String(value.a))||!ids.has(String(value.b)));
  const isolated = nodes.filter(([key])=>!used.has(String(key)));
  return table(['检查项','计数','对象'], [
    ['孤立节点',isolated.length,isolated.map(([key])=>key)],
    ['悬空连接',dangling.length,dangling.map(([key])=>key)]
  ]);
}

export function geometryTabs(id, ctx, choices, pick, selectedDetail, all) {
  if (!['02','10','11','12','13','14','15','16','17'].includes(id)) return null;
  const nodes=choices.filter(([,record])=>typeof record.id==='number');
  const wells=choices.filter(([,record])=>record.marker && record.well);
  const edges=choices.filter(([,record])=>['flow','exchange'].includes(record.type));
  const allNodes=Object.entries(all).filter(([,record])=>typeof record.id==='number');
  const allEdges=Object.entries(all).filter(([,record])=>['flow','exchange'].includes(record.type));
  const link=key=>btn(String(key),()=>pick(String(key)),{kind:'mini',title:'查看此对象的原始记录'});
  const nodeTable=()=>table(['节点','类型','PV (m³)','原始坐标'],nodes.map(([key,value])=>[link(key),value.medium??value.role,value.pv,value.xyz]));
  const edgeTable=parameter=>()=>table(['连接','起点','终点',parameter],edges.map(([key,value])=>[link(key),value.a,value.b,value[parameter]]));
  const volume=()=>{
    const valid=nodes.filter(([,v])=>typeof v.pv==='number'&&Number.isFinite(v.pv));
    return table(['对象总数','有登记 PV','登记 PV (m³)'],[[nodes.length,valid.length,valid.length?valid.reduce((sum,[,v])=>sum+v.pv,0):null]]);
  };
  const topology=()=>topologyTable(allNodes,allEdges);
  const trace=()=>kv([['模型 ID',ctx.model.id],['父版本',ctx.model.parent_id],['参数状态',ctx.model.parameter_status],
    ['坐标状态',ctx.model.coordinate_status],['原始参数单位','PV (m³)，Tflow / Tex / WI (m³/(d·MPa))']]);
  const edits=()=>table(['子版本','来源任务','登记时间'],ctx.data.models.filter(m=>m.parent_id===ctx.model.id)
    .map(m=>[m.name,m.source_job_id,m.created_at]),{message:'当前模型没有登记的子版本'});
  const modelState=()=>table(['版本工件','文件','SHA-256'], Object.entries(ctx.model.artifact_bindings??{})
    .map(([role,entry])=>[role,entry.relative_path,entry.sha256]));
  const counts=()=>table(['井','储集节点','完井','坐标状态'],[[ctx.model.counts?.wells,allNodes.length,ctx.model.counts?.completions,ctx.model.coordinate_status]]);
  const objectList=()=>table(['对象','类型','其他信息'],choices.map(([key,v])=>[link(key),v.medium??v.role??v.type??(v.WI!=null?'完井':'井'),v.well??v.pv??v.link_key]));
  const sourceProof=()=>stack(text('选中图元可查真实记录。对应路径或接触证据取决于源网络登记。'), selectedDetail);
  const list={
    '02':{'模型摘要':counts,'数据状态':modelState},
    '10':{'对象统计':counts},
    '11':{'井节点列表':()=>table(['井','坐标','采样点'],wells.map(([key,v])=>[link(key),v.xyz,v.marker])),
      '候选接入':registeredTable(ctx,'completion_trace'),'配准证据':registeredTable(ctx,'well_registration')},
    '12':{'对象属性':nodeTable,'体积统计':volume,'提取证据':sourceProof},
    '13':{'通道列表':nodeTable,'分段信息':sourceProof,'路径证据':()=>stack(sourceProof(),trace())},
    '14':{'对象属性':nodeTable,'PV 统计':volume,'归属检查':sourceProof},
    '15':{'连接列表':edgeTable('Tflow'),'路径证据':sourceProof,'拓扑检查':topology},
    '16':{'交换边列表':edgeTable('Tex'),'接触证据':sourceProof,'参数来源':trace},
    '17':{'对象列表':objectList,'编辑记录':edits,'拓扑检查':topology},
  };
  return list[id];
}

export function engineeringContactSource(ctx, edgeId) {
  const content = div('v3-engineering-contact-source');
  const modelId = ctx.model.id;
  const open = btn('查看工程源接触对', () => load(0));
  function load(offset) {
    content.replaceChildren(loading('正在读取已登记的源接触对…'));
    fill(ctx, content, async () => {
      const page = await ctx.get(`/models/${pathID(modelId)}/scientific`, {
        project_id: ctx.project.id, detail:'connection_source', id:edgeId, offset, limit:25,
      });
      if (page.model_id !== modelId || page.edge_id !== edgeId || page.offset !== offset) {
        throw new Error('工程接触证据与当前模型或连接不匹配');
      }
      const coordinates = page.coordinate_status === 'nominal_same_datum_unverified'
        ? '井震垂向基准待核实' : page.coordinate_status;
      return stack(
        kv([['工程连接', page.edge_id], ['源几何文件', page.source.filename], ['源文件摘要', page.source.sha256],
          ['源界面记录数', page.total], ['主流动来源面积 (m²)', page.source_area_m2.flow],
          ['介质交换来源面积 (m²)', page.source_area_m2.exchange], ['井震配准', coordinates]]),
        text('接触对由源几何片块组成。片块中心使用名义米制工程坐标。'),
        row(btn('上一页', () => load(Math.max(0, page.offset - page.limit)), {disabled:page.offset === 0}),
          btn('下一页', () => load(page.offset + page.limit), {disabled:page.offset + page.limit >= page.total}),
          btn('导出当前页接触证据', () => exportJSON('工程源接触对', page))),
        table(['源档案序号', 'A 片块', 'B 片块', '源介质', '源界面类别', '面积 (m²)'], page.items.map(item => [
          item.source_index, item.patches[0], item.patches[1], item.roles.join(' / '),
          item.source_kind === 'exchange' ? '介质交换来源' : '主流动来源', item.area_m2,
        ])),
      );
    });
  }
  return stack(open, content);
}
