import { btn, exportJSON, field, fmt, kv, select, stack, table, text } from './ui-core.js';
import { viewerGroup } from './v3-science.js';
import { tokens } from './v3-tokens.js';
import { fitCamera, hasBounds, readScene, union } from './viewer-geometry.js';

export const parameterDefinitions = {
  pv: { name:'孔隙体积 PV', unit:'m³' },
  Tflow: { name:'主流动传导系数 Tflow', unit:'m³/(d·MPa)' },
  Tex: { name:'介质交换系数 Tex', unit:'m³/(d·MPa)' },
  WI: { name:'井指数 WI', unit:'m³/(d·MPa)' },
};
const samePoint = (a,b) => Array.isArray(a)&&Array.isArray(b)&&a.length===3&&b.length===3&&a.every((value,i)=>Number.isFinite(value)&&value===b[i]);

function sameGeometry(key, first, second) {
  const a=first[key];
  const b=second[key];
  if(!a||!b)return false;
  if(typeof a.id==='number')return a.id===b.id&&a.role===b.role&&samePoint(a.xyz,b.xyz);
  if(a.type==='flow'||a.type==='exchange') {
    return a.type===b.type&&a.a===b.a&&a.b===b.b&&samePoint(first[a.a]?.xyz,second[b.a]?.xyz)
      &&samePoint(first[a.b]?.xyz,second[b.b]?.xyz);
  }
  return a.id===b.id && a.well===b.well && a.node===b.node && a.md_in===b.md_in && a.md_out===b.md_out &&
    samePoint(a.xyz_in,b.xyz_in) && samePoint(a.xyz_out,b.xyz_out) && samePoint(first[a.node]?.xyz,second[b.node]?.xyz);
}

export function parameterValues(objects,key) {
  const relevant=record=>{
    if(!Number.isFinite(record[key]))return false;
    if(key==='pv')return Number.isSafeInteger(record.id);
    if(key==='WI')return typeof record.well==='string'&&Number.isSafeInteger(record.node);
    return record.type===(key==='Tflow'?'flow':'exchange');
  };
  return new Map(Object.entries(objects).filter(([,item])=>relevant(item)).map(([id,item])=>[id,item[key]]));
}

export function compatibleParameters(left,right) {
  const a=left.scene, b=right.scene;
  const first=left.model, second=right.model;
  const binding=['dataset','project_id','scope_id','coordinate_status','coordinate_domain'];
  return Boolean(first?.id && second?.id && first.id!==second.id &&
    binding.every(key=>typeof first[key]==='string'&&first[key]&&first[key]===second[key]) &&
    a.domain===first.coordinate_domain && b.domain===second.coordinate_domain && a.zMode===b.zMode &&
    Array.isArray(a.axes) && a.axes.length===3 && Array.isArray(b.axes) && b.axes.length===3 &&
    a.axes.every((axis,index)=>typeof axis==='string'&&axis&&axis===b.axes[index]));
}

export function pairedParameterRecords(left,right,metric) {
  const coordinatesAgree=compatibleParameters(left,right);
  const first=parameterValues(left.objects,metric), second=parameterValues(right.objects,metric);
  const pairs=[...first.keys()].filter(key=>coordinatesAgree&&second.has(key)&&sameGeometry(key,left.objects,right.objects));
  const pairIds=new Set(pairs);
  const firstOnly=[...first.keys()].filter(id=>!pairIds.has(id));
  const secondOnly=[...second.keys()].filter(id=>!pairIds.has(id));
  return {coordinatesAgree,first,second,pairs,pairIds,firstOnly,secondOnly};
}

export function paintParameter(scene, values, min, max, label, unit) {
  const palette=tokens.continuous.So;
  const stops=palette.map(color=>[1,3,5].map(i=>parseInt(color.slice(i,i+2),16)/255));
  function color(value) {
    if(!Number.isFinite(value))return [.70,.75,.80];
    const offset=(max===min ? .5 : (value-min)/(max-min))*(stops.length-1);
    const i=Math.min(stops.length-2,Math.floor(offset));
    return stops[i].map((component,j)=>component+(stops[i+1][j]-component)*(offset-i));
  }
  return {...scene,legend:values.size?{label,unit,min,max,stops:palette}:undefined,
    layers:scene.layers.map(layer=>{
      if(!layer.ids?.some(id=>values.has(String(id))))return layer;
      const vertices=layer.primitive==='points'?1:layer.primitive==='lines'?2:3;
      return {...layer,colors:Array.from(layer.ids,id=>color(values.get(String(id))))
        .flatMap(rgb=>Array.from({length:vertices},()=>rgb).flat())};
    })};
}

/** Pair records only when both versions agree on geometry and coordinate definitions. */
export function compareModelParameters(ctx,left,right,names) {
  const a=left.scene;
  const b=right.scene;

  const metric=Object.hasOwn(parameterDefinitions,ctx.options.comparisonParameter)?ctx.options.comparisonParameter:'pv';
  const {name,unit}=parameterDefinitions[metric];
  const { coordinatesAgree, first, second, pairs, pairIds, firstOnly, secondOnly }=pairedParameterRecords(left,right,metric);
  const values=[...first.values(),...second.values()];
  const range=values.reduce(([min,max], value)=>[Math.min(value,min),Math.max(value,max)],[Infinity,-Infinity]);
  const selected=stack(text('从图元或对应对象表选择单元。'));
  selected.classList.add('v3-comparison-values');
  const geometry=[paintParameter(a,first,...range,name,unit),paintParameter(b,second,...range,name,unit)];
  const choice=select([['','选择对应对象'],...pairs.map(id=>[id,id])],'',pick,'对应对象');
  const linked=coordinatesAgree && ctx.options.comparisonLink!==false;
  const bounds=coordinatesAgree?union([...readScene(a).bounds],readScene(b).bounds):null;
  const initialState=linked&&hasBounds(bounds)?{camera:fitCamera(bounds)}:undefined;
  const view=viewerGroup(ctx,geometry.map((scene,i)=>({name:names[i],scene})),{
    state:initialState,sync:linked,syncClip:true,pick:(hit,panel)=>{
      const id=String(hit.id);
      if(pairIds.has(id))return pick(id);
      const side=panel.scene===geometry[0]?0:1;
      const available=side===0?first:second;
      if(!available.has(id))return;
      choice.value='';
      delete selected.dataset.before;
      delete selected.dataset.after;
      mark(id,side);
      selected.replaceChildren(kv([['对象',id],[`${name} (${unit})`,available.get(id)],['对应状态','没有已核对的对应对象']]));
    }
  });
  function mark(id,only=null) {
    geometry.forEach((scene,i)=>{
      const groups=only===null||only===i?scene.layers.filter(layer=>layer.ids?.some(value=>String(value)===id))
        .map(layer=>[layer.name,[id]]):[];
      const count=view.viewers[i]?.selectObjects(groups)??0;
      view.body.querySelectorAll('.v3-scene-cell')[i]?.setAttribute('data-selected-members',String(count));
    });
  }
  function pick(id) {
    if(!pairIds.has(id))return;
    choice.value=id;
    const before=first.get(id), after=second.get(id);
    selected.dataset.before=String(before);
    selected.dataset.after=String(after);
    selected.replaceChildren(kv([['对象',id],[`${names[0]} (${unit})`,before],[`${names[1]} (${unit})`,after],
      [`差值 (${unit})`,after-before],['相对变化',before?`${fmt(100*(after-before)/before)} %`:null]]));
    mark(id);
  }
  const resultRows=()=>table(['对应编号',`${names[0]} (${unit})`,`${names[1]} (${unit})`,`差值 (${unit})`],pairs.map(id=>[
    btn(id,()=>pick(id),{kind:'mini'}),first.get(id),second.get(id),second.get(id)-first.get(id)
  ]),{message:'当前参数没有经过坐标和几何校验的对象对'});
  const link=select([['on','同步'],['off','独立']],linked?'on':'off',
    value=>ctx.update({comparisonLink:value==='on'}),'比较视图联动');
  link.disabled=!coordinatesAgree;
  const controls=stack(kv([[`${names[0]} 数据性质`,left.model.data_kind],[`${names[1]} 数据性质`,right.model.data_kind]]),field('参数',select(Object.entries(parameterDefinitions).map(([id,value])=>[id,value.name]),metric,
    comparisonParameter=>ctx.update({comparisonParameter}),'比较参数')),field('对象',choice),
    field('相机及剖切联动',link),
    text(coordinatesAgree?'按对象编号、几何及坐标定义核对对应关系。':'坐标定义不同，视图和选择保持独立。'),selected);
  const exportControl=btn('导出参数对比',()=>exportJSON('模型参数对比',{
    project_id:ctx.project.id,parameter:metric,unit,range:values.length?range:null,coordinates_agree:coordinatesAgree,
    shared_bounds:hasBounds(bounds)?bounds:null,
    versions:[left,right].map(({model,scene})=>({id:model.id,scope_id:model.scope_id,
      registered_source:model.source_job_id??null,data_kind:model.data_kind,coordinate_status:model.coordinate_status,axes:scene.axes})),
    paired:pairs.map(id=>({id,before:first.get(id),after:second.get(id),delta:second.get(id)-first.get(id)})),
    unmatched:{before:firstOnly.map(id=>({id,value:first.get(id)})),after:secondOnly.map(id=>({id,value:second.get(id)}))},
  }));
  return {body:view.body,controls,resultRows,exportControl,summary:()=>kv([['共同对象',pairs.length],
    [`${names[0]} 未配对`,firstOnly.length],[`${names[1]} 未配对`,secondOnly.length],['统一色标',values.length?range:null],['单位',unit]])};
}
