import { btn, div, el, empty, exportCSV, field, fmt, kv, loading, row, select, stack, table, text, why } from './ui-core.js';
import { palette } from './v3-theme.js';
import { viewerGroup } from './v3-science.js';

const rgb=color=>[1,3,5].map(i=>parseInt(color.slice(i,i+2),16)/255);
const gray=rgb('#A9B6C5');

export async function structurePartitions(ctx) {
  const regions=ctx.catalog?.rois??[];
  if(!regions.length)return {body:empty('当前项目没有登记归档精细网络')};
  const roi=regions.includes(ctx.options.partitionRoi)?ctx.options.partitionRoi:regions[0];
  const viewType=ctx.options.partitionView==='coarse'?'coarse':'fine';
  const read=(resource,params)=>ctx.science(resource,{...params,model_version_id:null});
  const scene=await read('scene',{roi,view:viewType,component_groups:1,limit:5500});
  const groups=scene.component_groups??[];
  if(!groups.length)return {body:empty('当前模型未登记结构分量')};
  const colors=new Map(groups.slice(0,palette.length).map((group,i)=>[group.id,rgb(palette[i])]));
  const groupMap=new Map(groups.map(group=>[String(group.id),group]));
  const layerMembers=new Map();
  const nodeGroups=new Map();
  for(const layer of scene.layers) {
    if(layer.primitive!=='points'||!layer.component_ids)continue;
    layer.colors=layer.component_ids.flatMap(id=>colors.get(id)??gray);
    layerMembers.set(layer.name,layer.component_ids);
    Array.from(layer.ids).forEach((id,index)=>nodeGroups.set(String(id),layer.component_ids[index]));
  }
  const info=div('v3-component-selection',text('选择一个结构分量查看登记成员。'));
  info.dataset.model=scene.model;
  const members=div('v3-component-members',text('尚未选择结构分量。'));
  const choose=select([['','选择分量'],...groups.map(group=>[group.id,`分量 ${group.id} · ${group.nodes} 节点`])],
    '',inspect,'结构分量');
  const view=viewerGroup(ctx,[{scene}],{pick:hit=>{
    const group=nodeGroups.get(String(hit.id));
    if(group!=null)inspect(String(group));
  }});
  let selectionRevision=0, pageRevision=0;
  const pageSize=100;
  const exportPageSize=500;
  async function readMembers(group, offset, limit) {
    const record=await read('nodes',{model:scene.model,component:group.id,offset,limit});
    const expected=Math.min(limit,group.nodes-offset);
    if(record.model!==scene.model||record.offset!==offset||record.total!==group.nodes||
      !Array.isArray(record.items)||record.items.length!==expected||record.items.some(node=>node.component!==group.id||node.model!==scene.model)) {
      throw Error('节点清单与已登记分量或模型不一致。');
    }
    return record.items;
  }
  async function exportMembers(group, control) {
    const revision=selectionRevision;
    control.disabled=true;
    try {
      const nodes=[];
      for(let offset=0;offset<group.nodes;offset+=exportPageSize) {
        const page=await readMembers(group,offset,exportPageSize);
        if(ctx.signal.aborted||revision!==selectionRevision)return;
        nodes.push(...page);
      }
      if(new Set(nodes.map(node=>node.id)).size!==group.nodes)throw Error('成员清单中有重复节点。');
      exportCSV(`结构分量-${scene.model}-${group.id}`,[
        'project_id','model_id','registered_source','coordinate_domain','component_id','node_id','kind','il','xl','k','voxel_count',
      ],nodes.map(node=>[ctx.project.id,scene.model,scene.source,scene.domain,group.id,node.id,node.kind,
        node.il,node.xl,node.k,node.voxel_count]));
    } catch (error) {
      if(!ctx.signal.aborted&&revision===selectionRevision)ctx.notify(why(error),true);
    } finally { control.disabled=false; }
  }
  async function showMembers(group,offset) {
    const revision=++pageRevision;
    delete members.dataset.offset;
    members.replaceChildren(loading('正在读取节点清单…'));
    try {
      const nodes=await readMembers(group,offset,pageSize);
      if(ctx.signal.aborted||revision!==pageRevision)return;
      const download=btn('导出分量成员 CSV',()=>exportMembers(group,download));
      const controls=row(btn('上一页',()=>showMembers(group,offset-pageSize),{disabled:offset===0}),
        btn('下一页',()=>showMembers(group,offset+pageSize),{disabled:offset+nodes.length>=group.nodes}),
        text(`第 ${fmt(offset+1)}–${fmt(offset+nodes.length)} 条，共 ${fmt(group.nodes)} 条`),download);
      members.dataset.offset=String(offset);
      members.replaceChildren(controls,table(['节点','类型','原生索引','体素数'],nodes.map(record=>[
        record.id,record.kind,[record.il,record.xl,record.k],record.voxel_count,
      ])));
    } catch(error) {
      if(!ctx.signal.aborted&&revision===pageRevision)members.replaceChildren(empty('节点清单读取失败',why(error)),
        btn('重试读取',()=>showMembers(group,offset)));
    }
  }
  function inspect(value) {
    const group=groupMap.get(String(value));
    selectionRevision++;
    if(!group) {
      pageRevision++;
      info.dataset.registered='0';
      info.dataset.highlighted='0';
      delete members.dataset.offset;
      view.viewers[0]?.selectObjects([]);
      info.replaceChildren(text('选择一个结构分量查看登记成员。'));
      members.replaceChildren(text('尚未选择结构分量。'));
      return;
    }
    choose.value=group.id;
    const selection=scene.layers.filter(layer=>layerMembers.has(layer.name)).map(layer=>[
      layer.name,Array.from(layer.ids).filter((_,i)=>layerMembers.get(layer.name)[i]===group.id)
    ]);
    const highlighted=view.viewers[0]?.selectObjects(selection)??0;
    info.dataset.registered=String(group.nodes);
    info.dataset.highlighted=String(highlighted);
    info.replaceChildren(kv([['分量',group.id],['登记节点数',group.nodes],['已显示节点',highlighted],['来源模型',scene.model]]));
    void showMembers(group,0);
  }
  const totals=()=>table(['结构分量','登记节点数'],groups.map((group,index)=>[
    row(el('span',{class:'v3-component-color',style:`background:${palette[index]??'#A9B6C5'}`,'aria-hidden':'true'}),
      btn(String(group.id),()=>inspect(group.id),{kind:'mini'})),group.nodes
  ]));
  const source=()=>kv([['归档模型',scene.model],['来源',scene.source],['结构分量总数',groups.length],
    ['节点数',scene.counts.nodes],['坐标域',scene.domain]]);
  const side=stack(field('研究区',select(regions,roi,partitionRoi=>ctx.update({partitionRoi}),'分区研究区')),
    field('归档网络',select([['fine','精细网络'],['coarse','等效候选']],viewType,partitionView=>ctx.update({partitionView}),'分区输入模型')),
    field('结构分量',choose),info,text('颜色来自登记的结构分量编号。选定分量可查看原生节点。'));
  return {body:view.body,side,resultTabs:{'分区统计':totals,'分区归属':members,'运行日志':source},
    actions:[btn('查看多尺度等效',()=>ctx.go('v3/21'))],status:'归档结构分量'};
}
