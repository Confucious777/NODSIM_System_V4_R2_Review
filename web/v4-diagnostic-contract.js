const string = {type:'string',minLength:1,maxLength:160};
const number = {type:'number'};
const nonnegative = {...number,minimum:0};
const windowDays = {type:'array',items:nonnegative,minItems:2,maxItems:2};
const wellIds = {type:'array',items:string,minItems:1,uniqueItems:true};
const phases = ['oil','water','gas'];
const volumeReferences = ['surface','reservoir'];
const quantities = ['rate','interval_volume'];
const bases = ['geometry','dynamic'];
const record = properties => ({type:'object',properties,required:Object.keys(properties)});
const common = {
  contract_version:{const:'1.0'},project_id:string,model_id:string,job_id:string,source_job_id:string,unit:string,
};

export const diagnosticResults = {
  '36': {
    title:'连通矩阵',role:'connectivity_matrix',capability:'interwell_connectivity',
    fields:{basis:{enum:bases},metric:string,day_range:{oneOf:[windowDays,{type:'null'}]},
      well_ids:wellIds,values:{type:'array',minItems:1,items:{type:'array',minItems:1,items:{type:['number','null']}}}},
  },
  '38': {
    title:'分配桑基图',role:'allocation_edges',capability:'source_tracking',
    fields:{phase:{enum:phases},volume_reference:{enum:volumeReferences},quantity:{enum:quantities},day_range:windowDays,
      injector_ids:wellIds,producer_ids:wellIds,
      edges:{type:'array',items:record({injector_id:string,producer_id:string,value:nonnegative})},
      balance:record({relative_tolerance:{...nonnegative,maximum:1},injectors:{type:'array',minItems:1,
        items:record({well_id:string,input:nonnegative,unassigned:nonnegative})}})},
  },
};

export function diagnosticResultSchema(scene) {
  const spec = diagnosticResults[scene];
  if (!spec) return null;
  return {$schema:'https://json-schema.org/draft/2020-12/schema',...record({
    ...common,role:{const:spec.role},capability_id:{const:spec.capability},...spec.fields,
  })};
}

const identifier = value => typeof value === 'string' && value.trim() === value && value.length > 0 && value.length <= 160;
const magnitude = value => Number.isFinite(value) && value >= 0;
const windowValid = value => Array.isArray(value) && value.length === 2 && value.every(magnitude) && value[0] < value[1];
function require(condition, message) {
  if (!condition) throw new Error(message);
}
function validWells(ids, allowed) {
  return Array.isArray(ids) && ids.length > 0 && new Set(ids).size === ids.length &&
    ids.every(id => identifier(id) && allowed.has(id));
}
function validateMatrix(data, wells) {
  require(identifier(data.metric) && bases.includes(data.basis),'连通指标和评价依据无效');
  require(data.basis === 'dynamic' ? windowValid(data.day_range) : data.day_range === null,'评价时段与依据不一致');
  require(validWells(data.well_ids,wells),'矩阵包含重复或未登记的井');
  const count = data.well_ids.length;
  require(Array.isArray(data.values) && data.values.length === count && data.values.every(row =>
    Array.isArray(row) && row.length === count && row.every(value => value === null || Number.isFinite(value))),
    '矩阵形状或原始值无效');
}
function validateAllocation(data, wells) {
  require(phases.includes(data.phase) && volumeReferences.includes(data.volume_reference) &&
    quantities.includes(data.quantity) && windowValid(data.day_range), '分配的相态、时间窗或体积基准无效');
  require(validWells(data.injector_ids,wells) && validWells(data.producer_ids,wells) &&
    data.injector_ids.every(id => !data.producer_ids.includes(id)), '分配的注采井范围无效');
  require(Array.isArray(data.edges) && data.edges.length <= data.injector_ids.length * data.producer_ids.length,
    '分配边数量无效');
  const totals = new Map(data.injector_ids.map(id => [id,0]));
  const seen = new Set();
  for (const edge of data.edges) {
    require(edge && totals.has(edge.injector_id) && data.producer_ids.includes(edge.producer_id) && magnitude(edge.value),
      '分配边含未知井或无效流量');
    const pair = JSON.stringify([edge.injector_id,edge.producer_id]);
    require(!seen.has(pair),'出现重复的注采分配边');
    seen.add(pair);
    totals.set(edge.injector_id,totals.get(edge.injector_id)+edge.value);
  }
  const balance = data.balance;
  require(balance && magnitude(balance.relative_tolerance) && balance.relative_tolerance < 1 &&
    Array.isArray(balance.injectors) && balance.injectors.length === totals.size,'缺少对应注井的守恒记录');
  const reported = new Set();
  for (const row of balance.injectors) {
    require(row && totals.has(row.well_id) && !reported.has(row.well_id) && magnitude(row.input) && magnitude(row.unassigned),
      '注井守恒记录无效');
    reported.add(row.well_id);
    const assigned = totals.get(row.well_id);
    const accounted = assigned + row.unassigned;
    const relativeError = row.input === 0 ? (accounted === 0 ? 0 : Infinity) : Math.abs(accounted / row.input - 1);
    require(relativeError <= balance.relative_tolerance + Number.EPSILON,'分配总量超出源成果声明的守恒容差');
  }
  const total = [...totals.values()].reduce((sum,value)=>sum+value,0);
  require(Number.isFinite(total),'累计分配值超出数值范围');
  return totals;
}

export function diagnosticArtifactFiles(ctx, scene) {
  const {role} = diagnosticResults[scene];
  return (ctx.data.results ?? []).filter(item => item.role === role && item.project_id === ctx.project.id &&
    item.model_id === ctx.model?.id && !item.download_only);
}

export function verifyDiagnosticResult(scene, data, {artifact, project, model, jobs, wells}) {
  const spec = diagnosticResults[scene];
  require(data && data.contract_version === '1.0' && data.capability_id === spec.capability && data.role === spec.role,
    '诊断成果接口版本或类型不一致');
  require(data.project_id === project && data.model_id === model && data.job_id === artifact.job_id,
    '诊断成果与登记的项目、模型或任务不一致');
  require(identifier(data.unit) && identifier(data.source_job_id) && data.source_job_id !== data.job_id,
    '诊断结果缺少单位或来源任务');
  for (const id of [data.job_id,data.source_job_id]) {
    const job = jobs.find(candidate => candidate.id === id);
    require(job && job.status === 'succeeded' && job.project_id === project && job.model_id === model,
      '诊断任务或来源任务未成功发布，或不属于当前模型');
  }
  if (scene === '36') {
    validateMatrix(data,wells);
    return {data};
  }
  return {data,totals:validateAllocation(data,wells)};
}

export function assertDiagnosticArtifact(artifact) {
  require(identifier(artifact.id) && /^[a-f0-9]{64}$/.test(artifact.sha256) &&
    Number.isSafeInteger(artifact.size_bytes) && artifact.size_bytes > 0 && artifact.size_bytes <= 128*1024,
    '诊断成果缺少有效的登记摘要或超过 128 KiB 的校验读取范围');
}
