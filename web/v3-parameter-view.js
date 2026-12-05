import { btn, div, empty, exportJSON, field, kv, select, stack, table, text } from './ui-core.js';
import { parameterDefinitions, paintParameter, parameterValues } from './v3-model-comparison.js';
import { viewerGroup } from './v3-science.js';
import { editControl } from './ui-s03.js';

const scopeNames={C:'洞穴 C',F:'输运 F',Mv:'孔洞 Mv',M:'基质 M',flow:'主流动',exchange:'介质交换',completion:'完井'};
export function parameterWorkbench(ctx,payload) {
  const key=Object.hasOwn(parameterDefinitions,ctx.options.parameterKey)?ctx.options.parameterKey:'pv';
  const parameter=parameterDefinitions[key];
  const typeOf=record=>key==='WI'?'completion':record.role??record.type;
  const eligible=[...parameterValues(payload.objects,key).keys()].map(id=>[id,payload.objects[id]]);
  const types=[...new Set(eligible.map(([,record])=>typeOf(record)).filter(Boolean))];
  const type=types.includes(ctx.options.parameterType)?ctx.options.parameterType:'all';
  const records=eligible.filter(([,record])=>type==='all'||typeOf(record)===type);
  const values=new Map(records.map(([id,record])=>[id,record[key]]));
  const range=[...values.values()].reduce(([min,max],value)=>[Math.min(value,min),Math.max(value,max)],[Infinity,-Infinity]);
  const scene=paintParameter(payload.scene,values,...range,parameter.name,parameter.unit);
  const detail=div('v3-parameter-value',text('选择一个对象查看登记数值。'));
  const selectObject=select([['','选择对象'],...records.map(([id,record])=>[id,record.well?`${id} · ${record.well}`:id])],
    '',pick,'参数对象');
  const view=viewerGroup(ctx,[{scene}],{pick:hit=>pick(String(hit.id))});
  function pick(id) {
    if(!values.has(id))return;
    selectObject.value=id;
    const record=payload.objects[id];
    detail.dataset.value=String(values.get(id));
    detail.replaceChildren(kv([['对象',id],[parameter.name,values.get(id)],['单位',parameter.unit],
      ['参数状态',record.parameter_status??ctx.model.parameter_status],['模型',ctx.model.id]]));
    const groups=scene.layers.filter(layer=>layer.ids?.some(value=>String(value)===id)).map(layer=>[layer.name,[id]]);
    const count=view.viewers[0]?.selectObjects(groups)??0;
    view.body.querySelector('.v3-scene-cell')?.setAttribute('data-selected-members',String(count));
  }
  const parameterChoice=field('参数',select(Object.entries(parameterDefinitions).map(([id,value])=>[id,value.name]),key,
    parameterKey=>ctx.update({parameterKey,parameterType:null}),'物理参数'));
  const typeChoice=field('类型',select([['all','全部已登记对象'],...types.map(id=>[id,scopeNames[id]??id])],type,
    parameterType=>ctx.update({parameterType}),'参数对象类型'));
  const summary=()=>kv([['数值范围',values.size?range:null],['对象数',values.size],['参数单位',parameter.unit],
    ['模型来源',ctx.model.id],['上游模型',ctx.model.parent_id],['参数状态',ctx.model.parameter_status]]);
  const rows=()=>table(['对象','类型',parameter.name,'单位'],records.map(([id,record])=>[
    btn(id,()=>pick(id),{kind:'mini'}),scopeNames[typeOf(record)]??typeOf(record),record[key],parameter.unit
  ]),{message:'当前范围暂无此参数登记'});
  const changes=()=>table(['子版本','来源任务','登记时间'],ctx.data.models.filter(model=>model.parent_id===ctx.model.id)
    .map(model=>[model.name,model.source_job_id,model.created_at]),{message:'当前版本没有记录后续编辑'});
  const editor=ctx.model.scientific_type==='s04_field_prior'?null:editControl(ctx,payload,()=>selectObject.value);
  return {body:values.size?view.body:empty('当前范围暂无可读参数'),side:stack(parameterChoice,typeChoice,field('对象',selectObject),detail,summary()),
    resultTabs:{'参数表':rows,'来源追溯':summary,'修改记录':changes},actions:[editor,
      btn('导出参数表',()=>exportJSON('模型参数表',{model:ctx.model.id,parameter:key,unit:parameter.unit,records:[...values]}))],
    status:'已登记物理参数'};
}
