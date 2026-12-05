import {div, empty, field, kv, select, stack, table, text} from './ui-core.js';

const observationStatus={used:'用于同化',missing:'缺测',controlled_or_shut:'受井控约束',crosses_split:'跨越划分时刻'};

export function historyInputAudit(result) {
  const overview=kv([['校验结果','输入校验通过'],['同化截止日 (d)',result.history_end],['拟合方式','全历史 ES-MDA'],
    ['集合成员',result.members],['同化轮数',result.iterations],['有效观测',result.counts.used],
    ['缺测',result.counts.missing??0],['受井控约束',result.counts.controlled_or_shut??0]]);
  const rows=div('v3-observation-preview');
  const status=select([['all','全部观测'],...Object.entries(observationStatus)],'all',draw,'观测核验筛选');
  function draw() {
    const selected=result.observations.filter(item=>status.value==='all'||item.status===status.value);
    rows.replaceChildren(text(`所选 ${selected.length} 条 · 显示前 100 条`),
      table(['位置','指标','起始日 (d)','结束日 (d)','观测值','标准差','单位','核验结果'],selected.slice(0,100).map(item=>[
        item.location,item.kind,item.start_day,item.day,item.value,item.sigma,item.unit,observationStatus[item.status]??item.status
      ])));
  }
  draw();
  return stack(overview,field('观测核验结果',status),rows);
}

export function historyHealthView(result) {
  if(!result.attempts_available)return empty('未登记集合成员尝试记录','该任务的轮次摘要可在拟合评价页查看。');
  const stageSummary=table(['轮次','总尝试数','失败尝试','恢复成员','未恢复成员','正演耗时 (s)','归一化 RMSE'],result.stages.map(stage=>[
    stage.iteration,stage.attempts.length,stage.failed_attempts,stage.recovered,stage.unrecovered,stage.forward_seconds,stage.mean_model_nrmse
  ]));
  const rows=div('v3-ensemble-attempts');
  const current=select(result.stages.map(stage=>[stage.iteration,`第 ${stage.iteration} 轮`]),result.stages[0].iteration,draw,'集合轮次');
  const filter=select([['all','全部尝试'],['failed','失败尝试'],['retried','发生重试的成员']],'all',draw,'集合尝试筛选');
  function draw() {
    const stage=result.stages.find(item=>String(item.iteration)===current.value);
    const failed=new Set(stage.attempts.filter(item=>item.reason).map(item=>item.member));
    const show=stage.attempts.filter(item=>filter.value==='all'||(filter.value==='failed'?item.reason:failed.has(item.member)));
    rows.replaceChildren(table(['成员','尝试','步长 (d)','保留本轮提案比例','耗时 (s)','结果'],show.map(item=>[
      item.member,item.attempt,item.dt,item.fraction,item.elapsed_seconds,item.reason??'通过'
    ]),{message:filter.value==='failed'?'所选轮次没有失败尝试':'所选轮次没有匹配的成员尝试'}));
  }
  draw();
  return stack(kv([['来源任务',result.job_id],['模型',result.model_id]]),stageSummary,
    field('轮次',current),field('成员尝试',filter),rows);
}
