import {badge, btn, fmt, kv, note, panel, pathID, row, stack, table, text} from './ui-core.js';
import {downloadLink} from './ui-workspace.js';

const files = {
  engineering_initial_state: '正演逐节点初态与分区', engineering_control_trace:'正演井控原始行',
  inventory: '实际资料总表', completion_trace: '完井连接追溯', well_registration: '逐井配准覆盖',
  physical_properties: '物性与初态候选', pvt:'单位转换后的 PVT', relperm:'单位转换后的相渗',
  equilibrium:'原工程初始平衡分区', controls:'井控制度候选', control_conflicts:'注采冲突明细',
  tn_node_initial: '逐节点 TN 起算态', tn_initial_audit: 'TN 库存对账', tn_completion_comparison: 'TN 完井对照',
  tn_component_coverage: '连通分量覆盖', tn_vertical_sensitivity: '垂向偏移复核',
  independent_observations:'独立观测表', network:'储渗网络 JSON', vtp:'三维网络 VTP', review:'现场准备记录',
};

export function reviewDownload(ctx, role) {
  const file = ctx.model.artifact_bindings?.[role];
  return file && downloadLink(ctx, files[role] || file.relative_path,
    `/models/${pathID(ctx.model.id)}/field-files/${role}`, {project_id:ctx.project.id}, file.relative_path);
}

export async function fieldReview(ctx, tab, operation = 'simulate') {
  const model = ctx.model;
  const review = await ctx.get(`/models/${pathID(model.id)}/gate`, {operation});
  const m = review.nominal_metrics || {};
  const coverage = m.completion_audit || {};
  const result = stack(
    panel('英买现场物理先验', stack(
      badge(model.engineering_forward ? '工程正演模型' : '工程资料版本', 'good'),
      kv([['储层节点', m.nodes],['独立连通分量',m.components],['井',m.wells],['完井连接',m.completions],
        ['已追溯完井几何片段',coverage.validated_piece_links],['网络支持的完井 MD (m)',fmt(coverage.mapped_md_m)],
        ['名义全网 PV (m³)',fmt(m.pv)],['实际油气水库存','待初始状态核验']]),
      btn('查看英买三维储渗网络', () => ctx.go('model'), {glyph:'model'}))),
    panel(operation==='history_match'?'实际历史拟合资料':'实际黑油正演资料',stack(
      operation==='history_match' ? text('本版本用于首段工程正演，历史拟合使用独立观测版本。') :
        row(reviewDownload(ctx,'engineering_initial_state'),reviewDownload(ctx,'engineering_control_trace')),
      row(...(tab==='schedule' ? ['controls','control_conflicts','independent_observations'] :
        tab==='physics' ? ['pvt','relperm','equilibrium','physical_properties'] :
          ['inventory','completion_trace','well_registration','review']).map(role=>reviewDownload(ctx,role))))));
  const mapped = review.tn_initial_projection;
  if (mapped) result.append(panel('tNavigator 起算态映射', stack(
    kv([['起算日期', mapped.initial_report_date], ['映射节点', `${mapped.nodes_with_overlap}/${m.nodes}`],
      ['主连通分量', `${mapped.main_component.nodes_with_overlap}/${mapped.main_component.nodes}`],
      ['TN 参考压力下 PV (m³)', fmt(mapped.tn_pv_at_reference_m3)],
      ['井震名义重叠 PV (m³)', fmt(mapped.engineering_overlap_pv_m3)],
      ['映射区地面油量 (m³)', fmt(mapped.overlap_oil_stock_sm3)]]),
    row(...['tn_node_initial','tn_initial_audit','tn_completion_comparison','tn_component_coverage','tn_vertical_sensitivity']
      .map(role=>reviewDownload(ctx,role))))));
  if (tab==='physics') result.append(panel('分介质孔隙体积先验',table(['介质','名义 PV (m³)'],
    Object.entries(m.pv_m3_nominal_by_medium || {}).map(([key,value])=>[key,fmt(value)]))));
  if (tab==='schedule') result.append(panel('工程制度使用条件',text('首段使用原模型 WCONHIST 定产液事件，50 bar 字段作为该工程算例的井底压力下限。')));
  return result;
}
