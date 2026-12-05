import { diagnosticResultSchema } from './v4-diagnostic-contract.js';

const schemaVersion = 'https://json-schema.org/draft/2020-12/schema';
const identifier = {type:'string',minLength:1,maxLength:160};
const day = {type:'number',minimum:0,description:'从任务时间轴起点计算的天数'};
const phase = {enum:['oil','water','gas']};
const wells = {type:'array',minItems:1,uniqueItems:true,items:identifier};
const range = (point) => ({type:'array',minItems:2,maxItems:2,items:point,description:'按下界、上界顺序填写'});
const field = (label,schema) => ({label,schema});
const timeWindow = field('时间范围 (d)',range(day));
const phaseField = field('流体',phase);

const definitions = {
  '12': {
    id:'cavity_extraction', input:'assets', needs:'需登记可独立运行的洞穴连通域提取服务。',
    fields:{attribute_id:field('洞穴属性',identifier),threshold:field('原始属性阈值',{type:'number'}),
      neighborhood:field('连通邻域',{enum:[6,18,26]}),minimum_voxels:field('最小体素数',{type:'integer',minimum:1})},
    roles:['cavity_cells','voxel_ownership','object_evidence']
  },
  '13': {
    id:'transport_path_extraction', input:'assets', needs:'需登记独立的属性融合、连续性和分段算法。',
    fields:{attribute_ids:field('融合属性',{type:'array',items:identifier,minItems:1,uniqueItems:true}),
      fusion_rule:field('融合方式',identifier),continuity_limit:field('连续性阈值',{type:'number'}),
      segment_limit:field('原生分段尺度',{type:'integer',minimum:1})},
    roles:['transport_cells','path_segments','path_evidence']
  },
  '14': {
    id:'vug_matrix_extraction', input:'assets', needs:'需登记有效储层范围、基质掩码及聚合算法。',
    fields:{vug_attribute_id:field('孔洞属性',identifier),effective_mask_id:field('有效储层掩码',identifier),
      threshold:field('孔洞属性阈值',{type:'number'}),aggregation_rule:field('聚合方式',identifier),
      ownership_mask_id:field('已有归属图层',identifier)},
    roles:['vug_cells','matrix_cells','voxel_ownership']
  },
  '20': {
    id:'constrained_partition', input:'assets', needs:'需登记约束分区算法及可追溯的成员映射。',
    fields:{partition_rule:field('分区方式',identifier),target_count:field('目标分区数',{type:'integer',minimum:1}),
      protected_well_ids:field('关键井',{type:'array',items:identifier,uniqueItems:true})},
    roles:['partition_labels','partition_members','partition_constraints']
  },
  '36': {
    id:'interwell_connectivity', needs:'需登记可区分地质连通与动态响应的井间连通评价成果。',
    fields:{well_ids:field('井组',wells),metric:field('连通指标',identifier),day_range:timeWindow},
    roles:['well_pairs','connectivity_matrix','pair_response']
  },
  '37': {
    id:'flow_diagnostics', needs:'需登记可以按井组、相态和时间追溯的通道诊断结果。',
    fields:{phase:phaseField,day_range:timeWindow,path_metric:field('通道指标',identifier),
      minimum_rate:field('相流量绝对值下限',{type:'number',minimum:0,description:'使用计算成果声明的相流量单位'})},
    roles:['channel_paths','bottlenecks','path_evidence']
  },
  '38': {
    id:'source_tracking', needs:'分配分析需要来源追踪及守恒记录。',
    fields:{injector_ids:field('注入井',wells),producer_ids:field('生产井',wells),phase:phaseField,
      tracking_algorithm:field('追踪算法',identifier),relative_tolerance:field('相对守恒容差',{type:'number',minimum:0,maximum:1})},
    roles:['allocation_edges','allocation_matrix','conservation_check']
  },
  '39': {
    id:'reservoir_activation', needs:'需登记实际状态、介质归属和动用评价定义。',
    fields:{baseline_day:field('基准时间 (d)',day),day:field('评价时间 (d)',day),
      media:field('介质',{type:'array',minItems:1,uniqueItems:true,items:{enum:['C','F','Mv','Mm']}}),
      metric:field('评价指标',identifier)},
    roles:['medium_inventory','medium_exchange','node_activation']
  },
  '40': {
    id:'remaining_oil', needs:'需登记本模型可追溯的油相节点库存和富集评价定义。',
    fields:{day:field('时间点 (d)',day),metric:field('评价指标',identifier),color_range:field('色标范围',range({type:'number'})),
      volume_reference:field('体积参照',{enum:['surface','reservoir']})},
    roles:['node_oil_inventory','concentration_regions','oil_volume_summary']
  },
  '41': {
    id:'flow_reconstruction', needs:'需登记前后方案及已核定的父子模型映射、通量误差。',
    fields:{reference_job_id:field('基准方案任务',identifier),comparison_job_id:field('对比方案任务',identifier),
      variable:field('对比变量',identifier),alignment:field('时间对齐',{enum:['same_report_day','same_elapsed_day']})},
    roles:['aligned_flux','flow_reversal','reconstruction_error','model_mapping']
  }
};

const record = (properties,required=Object.keys(properties)) => ({type:'object',properties,required,additionalProperties:false});
const jobIds = {type:'array',minItems:1,uniqueItems:true,items:identifier};

export const plannedDefinitions = Object.freeze(definitions);
export const plannedAdapters = Object.freeze(Object.fromEntries(Object.entries(definitions).map(([scene,definition])=>{
  const {id,needs,fields,roles}=definition;
  const references=definition.input==='assets'?{source_asset_ids:jobIds}:{source_job_ids:jobIds};
  const identity={contract_version:{const:'1.0'},capability_id:{const:id},project_id:identifier,model_id:identifier};
  const artifact=record({
    role:{enum:roles},artifact_id:identifier,source_job_id:identifier,model_id:identifier,variable:identifier,
    sha256:{type:'string',pattern:'^[a-f0-9]{64}$'},unit:identifier,
    coordinate_status:{enum:['verified','unverified','unknown']},
    volume_reference:{enum:['surface','reservoir','other','not_applicable']}
  });
  return [id,{scene,id,status:'planned',reason:needs,
    prerequisites:[definition.input==='assets'?'已登记源资产':'已发布源计算任务','可追溯的模型、坐标与单位','后端注册并通过适配验收'],
    supportedOutputs:roles,
    ...(diagnosticResultSchema(scene) ? {artifactPayloadSchema:diagnosticResultSchema(scene)} : {}),
    requestSchema:{$schema:schemaVersion,...record({
      ...identity,region_id:identifier,...references,
      parameters:record(Object.fromEntries(Object.entries(fields).map(([key,descriptor])=>[key,descriptor.schema])))
    })},
    resultSchema:{$schema:schemaVersion,...record({
      ...identity,job_id:identifier,...references,status:{const:'succeeded'},
      artifacts:{type:'array',minItems:1,items:artifact}
    })}
  }];
})));
