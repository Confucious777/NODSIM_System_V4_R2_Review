export const scheduleModule = 'v3-well-controls';
export const controlNames = Object.freeze({
  shut:'关井', produce_bhp:'定井底压力生产', produce_oil_rate:'定产油', produce_liquid_rate:'定产液',
  produce_gas_rate:'定产气', inject_water_rate:'定注水', inject_water_bhp:'定压注水',
  inject_gas_rate:'定注气', inject_gas_bhp:'定压注气',
});
export const controlUnit = mode => mode?.endsWith('_bhp') ? 'MPa' : mode?.endsWith('_rate') ? 'sm³/d' : null;

export function scheduleVersions(ctx, type) {
  return ctx.data.configs.filter(record => record.module===scheduleModule && record.model_id===ctx.model?.id &&
    record.parameters?.schema==='well-controls/v1' && record.parameters.type===type);
}

export function startSchedule(wells, start) {
  return {end_day:start+12,events:[{day:start,wells:Object.fromEntries(wells.map(well=>[well,{mode:'shut'}]))}]};
}

export function validateSchedule(plan,wells,start) {
  if(!wells.length || !Array.isArray(plan?.events) || !plan.events.length || plan.events[0]?.day!==start)
    throw Error(`制度首个事件日必须为 ${start}，并按模型井名填写控制。`);
  if(Object.keys(plan).some(key=>!['end_day','events','provenance'].includes(key))) throw Error('制度含未知字段。');
  let previous=-Infinity;
  for(const entry of plan.events) {
    if(!Number.isFinite(entry?.day)||entry.day<=previous) throw Error('事件日须严格递增，同一时刻的井控须合并。');
    if(!entry.wells || Object.keys(entry.wells).length!==wells.length || wells.some(well=>!Object.hasOwn(entry.wells,well)))
      throw Error(`第 ${entry.day} 天的井控必须与选定模型井名一致。`);
    previous=entry.day;
    for(const well of wells) {
      const control=entry.wells[well];
      if(!control||!Object.hasOwn(controlNames,control.mode)||Object.keys(control).some(key=>!['mode','target','bhp_limit','reference_depth_m'].includes(key)))
        throw Error(`${well} 第 ${entry.day} 天的井控方式或字段无效。`);
      if((control.mode!=='shut'||Object.hasOwn(control,'target')) &&
          (!Number.isFinite(control.target)||control.target<0||(controlUnit(control.mode)==='MPa'&&control.target===0)))
        throw Error(`${well} 第 ${entry.day} 天的目标值无效。`);
      if(Object.hasOwn(control,'bhp_limit')&&(!Number.isFinite(control.bhp_limit)||control.bhp_limit<=0))
        throw Error(`${well} 第 ${entry.day} 天的限压必须大于 0 MPa。`);
      if(Object.hasOwn(control,'reference_depth_m')&&!Number.isFinite(control.reference_depth_m))
        throw Error(`${well} 第 ${entry.day} 天的参考深度无效。`);
    }
  }
  if(!Number.isFinite(plan.end_day)||plan.end_day<=previous) throw Error('结束日必须晚于最后一个事件日。');
  return plan;
}
