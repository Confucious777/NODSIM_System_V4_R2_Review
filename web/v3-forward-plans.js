import { btn, empty, field, kv, select, stack, text, why } from './ui-core.js';
import { writable } from './ui-workspace.js';

export const FORWARD_PLAN_MODULE = 'v3-forward-plan';
export const FORWARD_ENGINE = 'seismic_nodsim.s03_forward';

export function forwardPlanControl(ctx) {
  const plans = ctx.data.configs.filter(item=>item.module===FORWARD_PLAN_MODULE&&item.model_id===ctx.model?.id);
  const plan = plans.find(item=>item.id===ctx.options.forwardPlanId);
  const control = plans.length ? field('正演方案',select([['','选择已保存方案'],...plans.map(item=>[item.id,`${item.name} · v${item.revision}`])],
    plan?.id??'',forwardPlanId=>ctx.update({forwardPlanId}),'当前正演方案')) : null;
  return {plans,plan,control};
}

export function forwardPlanSummary(ctx, plan) {
  if(!plan)return empty('尚未选择已保存的正演方案');
  const checked=plan.checks;
  return kv([['方案名称',plan.name],['方案版本',plan.revision],['模型',ctx.model.id],['父方案',plan.parent_id],
    ['流体模型','三相黑油'],['求解器',checked.backend],['单位','MPa、cP、sm³/d、d'],
    ['物性来源',checked.synthetic_pvt?'显式选择合成 PVT':'输入的 PVT 表'],['计算结束日 (d)',checked.end_day],
    ['时间步长 (d)',checked.timestep],['收敛容差',checked.tolerance],['井控事件',checked.events],['输入 SHA-256',plan.plan_sha256]]);
}

export async function forwardPlanPreflight(ctx, plan) {
  if(!plan)return empty('请选择待检查的正演方案');
  const result=await ctx.write('/s03/forward-preflight',{project_id:ctx.project.id,model_id:ctx.model.id,parameters:plan.parameters});
  if(result.status!=='validated'||result.plan_sha256!==plan.plan_sha256)throw Error('方案摘要与当前模型或输入不一致。');
  return stack(kv([['校验结果','输入校验通过'],['模型',result.model_id],['求解器',result.backend],['有效井数',result.wells],
    ['井控事件',result.events],['计算结束日 (d)',result.end_day],['输入 SHA-256',result.plan_sha256]]),
    text('检查涵盖物性与初态、井控制度和求解设置。计算收敛结果由实际任务记录。'));
}

export function forwardPlanSubmit(ctx, plan) {
  if(!plan||!writable(ctx))return null;
  const action=btn('提交方案计算',async()=>{
    action.disabled=true;
    try {
      const task=await ctx.write('/jobs',{project_id:ctx.project.id,model_id:ctx.model.id,engine_id:FORWARD_ENGINE,
        operation:'simulate',data_kind:'synthetic',simulation_plan_id:plan.id});
      ctx.next('v3/44',{job:task.id,status:'all'});
    } catch(error) {
      if(!ctx.signal.aborted)ctx.notify(why(error),true);
    } finally {action.disabled=false;}
  },{kind:'primary',glyph:'play'});
  return action;
}
