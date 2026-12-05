import { readScene } from './viewer-geometry.js';

const phaseKeys = ['water','oil','gas'];
const saturationTolerance = 1e-6;
const phaseRate = value => value && typeof value === 'object' && !Array.isArray(value) &&
  phaseKeys.every(phase => value[phase] === null || Number.isFinite(value[phase]));
const equalAxis = (a,b) => a.length===b.length && a.every((value,index)=>value===b[index]);

export function fieldValueMatches(value,key) {
  if(value===null)return true;
  if(!Number.isFinite(value))return false;
  return key==='pressure' ? value>0 : value>=-saturationTolerance&&value<=1+saturationTolerance;
}

export function readFieldFrame(record,key,unit) {
  const {scene,objects,range,missing_count:missing}=record;
  const legend=scene?.legend;
  if(!Array.isArray(range)||range.length!==2||!range.every(Number.isFinite)||range[0]>range[1]||
    (key!=='pressure'&&(range[0]!==0||range[1]!==1))||
    legend?.label!==key||legend?.unit!==unit||legend?.min!==range[0]||legend?.max!==range[1]||
    !objects||typeof objects!=='object'||Array.isArray(objects))return null;
  const layers=readScene(scene);
  if(!layers.domainId||!layers.layers.length)return null;
  const nodeIds=new Set();
  for(const layer of layers.layers) {
    if(!layer.ids)return null;
    for(const id of layer.ids) {
      const object=Object.hasOwn(objects,id)?objects[id]:null;
      if(!object||typeof object!=='object')return null;
      if(Number.isSafeInteger(object.id)) {
        if(layer.primitive!=='points'||object.id!==id||nodeIds.has(id))return null;
        nodeIds.add(id);
      }
    }
  }
  const nodes=Object.entries(objects).filter(([,object])=>Number.isSafeInteger(object?.id));
  if(!nodes.length||scene.counts?.nodes!==nodes.length||nodeIds.size!==nodes.length)return null;
  let absent=0;
  for(const [id,node] of nodes) {
    const value=node[key];
    if(String(node.id)!==id||!nodeIds.has(node.id)||!fieldValueMatches(value,key)||
      (key==='pressure'&&value!==null&&(value<range[0]||value>range[1])))return null;
    if(value===null)absent++;
  }
  if(!Object.values(objects).every(object=>object&&typeof object==='object'&&
    (!Object.hasOwn(object,'phase_rate_sm3_d')||phaseRate(object.phase_rate_sm3_d))&&
    (!Object.hasOwn(object,'component_rate_sm3_d')||phaseRate(object.component_rate_sm3_d))))return null;
  if(absent!==missing||absent!==legend.missing_count)return null;
  return {nodeIds,geometry:JSON.stringify([layers.domainId,layers.axes,layers.zMode,layers.roi,
    layers.layers.map(layer=>[layer.name,layer.kind,layer.namespace,layer.primitive,layer.ids,layer.xyz])])};
}

export function consistentFieldFrames(records,variables,baseline) {
  const check=records.map((record,index)=>record?readFieldFrame(record,variables[index][0],record.unit):null);
  if(records.some((record,index)=>record&&!check[index]))return null;
  const geometry=check.find(Boolean)?.geometry??null;
  if(check.some(item=>item&&geometry!==item.geometry))return null;
  if(baseline&&(geometry!==baseline.geometry||records.some((record,index)=>record&&baseline.ranges[index]&&
      !equalAxis(record.range,baseline.ranges[index]))))return null;
  const phases=records.filter(record=>record&&phaseKeys.includes(record.field));
  if(phases.length>1) {
    for(const id of check.find(Boolean).nodeIds) {
      const values=phases.map(record=>record.objects[id][record.field]).filter(Number.isFinite);
      const total=values.reduce((sum,value)=>sum+value,0);
      if(total>1+saturationTolerance||(values.length===3&&Math.abs(total-1)>saturationTolerance))return null;
    }
  }
  return {geometry,ranges:records.map(record=>record?.range??null)};
}

export function validNodeSeriesRows(rows,times,key) {
  return Array.isArray(rows)&&rows.length>0&&rows.every((row,index)=>row&&
    Number.isSafeInteger(row.step)&&row.step>=0&&row.step<times.length&&
    (index===0||row.step>rows[index-1].step)&&row.day===times[row.step]&&fieldValueMatches(row.value,key));
}

export function validWellSeries(output, binding) {
  const {job,model,network,times,well}=binding;
  return output?.job_id===job&&output.model_id===model&&output.well===well&&output.axes?.network_sha256===network&&
    Array.isArray(output.axes.well_names)&&output.axes.well_names.includes(well)&&output.step_count===times.length&&
    Array.isArray(output.rows)&&output.rows.length===times.length&&
    output.rows.every((row,index)=>row?.day===times[index]&&phaseRate(row)&&
      (row.bhp===null||Number.isFinite(row.bhp))&&typeof row.mode==='string');
}
