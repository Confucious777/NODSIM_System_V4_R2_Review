import { btn, el, empty, exportCSV, field, kv, select, stack, text } from './ui-core.js';
import { chart } from './ui-plots.js';
import { input } from './ui-workspace.js';

const axisNames = ['IL', 'XL', 'k'];
const axes = { inline: 0, crossline: 1, horizontal: 2 };
const rawAxes = [[2, 1], [2, 0], [0, 1]];
const qualityLabels = {valid: '有效', outside_native_grid: '原生网格无覆盖', missing: '无有效值', suspect_negative: '疑似异常负值'};
const equal = (left,right) => Array.isArray(left) && Array.isArray(right) && left.length===right.length &&
  left.every((value,i)=>value===right[i]);

export async function makePathProfile(ctx, paths, colors) {
  const model = ctx.model.id;
  const project = ctx.project.id;
  const referencePath = paths.find(path=>path.id===ctx.options.pathProfileId) ?? paths[0];
  const catalog = ctx.catalog?.attributes ?? [];
  const requested = ctx.options.pathProfileAttribute ?? 'C';
  const attribute = catalog.find(record=>record.id===requested && record.available_sources?.length);
  if(!attribute)return {message:'当前地震属性没有可读的原生数据源。'};
  const profile = await ctx.get(`/models/${encodeURIComponent(model)}/path-attribute`,{
    project_id:project,path_id:referencePath.id,attr:attribute.id,
  });
  if(profile.project_id!==project || profile.model_id!==model)throw Error('沿程属性响应与当前项目或模型不一致');
  if(!profile.available)return {message:profile.message};
  if(profile.path_id!==referencePath.id || profile.attribute_id!==attribute.id ||
    profile.native_grid.native_sha256!==attribute.native_sha256 || !equal(profile.axis_order,axisNames) ||
    !equal(profile.native_grid.origin,attribute.origin) || !equal(profile.native_grid.shape,attribute.shape) ||
    profile.samples.length!==referencePath.indices.length ||
    profile.samples.some((sample,i)=>sample.step!==i || !equal(sample.indices,referencePath.indices[i]))) {
    throw Error('沿程属性响应的路径顶点或原生网格发生变化');
  }
  const defaultStep = Math.floor(referencePath.indices.length/2);
  const selectedStep = ctx.options.pathProfileId===referencePath.id ? ctx.options.pathProfileStep : defaultStep;
  const step = Number.isInteger(selectedStep) && profile.samples[selectedStep] ? selectedStep : defaultStep;
  const selected = profile.samples[step];
  const center = selected.native_indices ?? profile.samples.find(sample=>sample.native_indices)?.native_indices;
  const axis = Object.hasOwn(axes,ctx.options.pathSliceAxis) ? ctx.options.pathSliceAxis : 'inline';
  const dimension = axes[axis];
  const range = attributesOverlap(profile,dimension);
  const previousSlice = ctx.options.pathSliceIndex;
  const offset = profile.native_offset;
  const index = Number.isInteger(previousSlice) ? previousSlice : center?.[dimension] - offset[dimension];
  const nativeIndex = index + offset[dimension];
  const showSlice = ctx.options.pathShowSlice!==false;
  let legend = null;
  let sliceSource = null;
  let slices = [];
  if(showSlice && center && index>=range[0] && index<=range[1]) {
    const [row,column] = rawAxes[dimension];
    const nativeBounds = (i,delta) => Math.max(attribute.origin[i],Math.min(attribute.origin[i]+attribute.shape[i]-1,center[i]+delta));
    const section = await ctx.science('scene',{attr:attribute.id,view:'seismic',axis,index:nativeIndex,limit:5500,
      row0:nativeBounds(row,-60),row1:nativeBounds(row,60),col0:nativeBounds(column,-60),col1:nativeBounds(column,60),model_version_id:null});
    if(section.domain!=='native_index'||!equal(section.axes,['XL','IL','k'])||section.planes?.[0]?.index!==nativeIndex)
      throw Error('地震剖面与沿程属性的原生轴不一致');
    const xyzOffset = [offset[1],offset[0],offset[2]];
    slices = section.layers.map(layer=>({...layer,opacity:0.63,
      xyz:layer.xyz.map((coordinate,i)=>coordinate-xyzOffset[i%3])}));
    legend = section.legend;
    sliceSource = section.source;
  }

  const attributeOptions=catalog.filter(record=>record.available_sources?.length).map(record=>[record.id,`${record.id} · ${record.name}`]);
  const slice=input(Number.isFinite(index)?index:'','number',{step:1,min:range[0],max:range[1],'aria-label':'原生剖面索引'});
  const visibility=el('input',{type:'checkbox',checked:showSlice,'aria-label':'显示地震剖面'});
  visibility.onchange=()=>ctx.update({pathShowSlice:visibility.checked});
  const controls=stack(
    field('沿程路径',select(paths.map(path=>[path.id,path.id]),referencePath.id,pathProfileId=>
      ctx.update({pathProfileId,pathProfileStep:null,pathSliceIndex:null}),'沿程路径')),
    field('地震属性',select(attributeOptions,attribute.id,pathProfileAttribute=>
      ctx.update({pathProfileAttribute,pathSliceIndex:null}),'沿程地震属性')),
    el('label',{class:'v4-path-check'},visibility,'显示地震剖面'),
    showSlice?field('剖面方向',select([['inline','IL'],['crossline','XL'],['horizontal','k']],axis,
      pathSliceAxis=>ctx.update({pathSliceAxis,pathSliceIndex:null}),'剖面方向')):null,
    showSlice?field('参考网格剖面索引',slice):null,
    showSlice?btn('加载剖面',()=>{
      const value=slice.valueAsNumber;
      if(!Number.isInteger(value)||value<range[0]||value>range[1]){ctx.notify('参考剖面位置超出两网格重合范围',true);return;}
      ctx.update({pathSliceIndex:value});
    },{disabled:!center}):null,
  );
  const summary=()=>kv([['属性',profile.name],['源数据',profile.source],['原始顶点数',profile.samples.length],
    ['参考网格到属性网格偏移',offset],['登记核验',profile.registration],['源摘要',profile.native_grid.native_sha256],
    ['显示剖面',sliceSource?axisNames[dimension]:null],[axisNames[dimension],sliceSource?index:null],
    ['属性原生剖面索引',sliceSource?nativeIndex:null],['剖面来源',sliceSource]]);
  return {profile,controls,summary,slices,legend,step,color:colors.get(referencePath.id)};
}

function attributesOverlap(profile, dimension) {
  const {reference_grid: reference,native_grid:native,native_offset:offset}=profile;
  const lower=native.origin[dimension]-offset[dimension];
  return [Math.max(reference.origin[dimension],lower),Math.min(reference.origin[dimension]+reference.shape[dimension]-1,
    lower+native.shape[dimension]-1)];
}

export function profileChart(data,onPick) {
  if(!data?.profile)return empty('沿程属性未登记',data?.message??'');
  const {profile,step,color}=data;
  const rows=profile.samples.map(sample=>({...sample,displayValue:sample.qc==='valid'?sample.value:null}));
  const missing=rows.filter(record=>record.displayValue==null).length;
  return chart(`沿程地震原值 · ${profile.attribute_id}`,rows,[{key:'displayValue',label:profile.name,v3Color:color}],{
    x:'step',xLabel:'原始顶点序号',yLabel:'原始属性值',selectX:step,onPick:sample=>onPick(sample.step),
    note:missing?`${missing} 点标为缺失或疑似异常，详情保留源值和状态。`:'',
    source:{model:profile.model_id,source:profile.source,path:profile.path_id,sha256:profile.native_grid.native_sha256},
  });
}

export function profileSampleDetail(profile,step) {
  const record=profile.samples[step];
  return kv([['原始属性值',record.value],['属性原生索引',record.native_indices],
    ['来源',profile.source],['质控',qualityLabels[record.qc]]]);
}

export function exportPathProfile(profile) {
  exportCSV(`沿程属性-${profile.attribute_id}-${profile.path_id}`,
    ['模型','路径','属性','原始顶点序号','参考IL','参考XL','参考k','原生IL','原生XL','原生k',
      '原始值','质控','数据源','原始属性SHA-256'],profile.samples.map(row=>[
      profile.model_id,profile.path_id,profile.attribute_id,row.step,...row.indices,...(row.native_indices??[null,null,null]),
      row.value,row.qc,profile.source,profile.native_grid.native_sha256,
    ]));
}
