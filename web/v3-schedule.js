import {btn,div,empty,exportJSON,field,kv,select,stack,table,text} from './ui-core.js';
import {downloadLink,writable} from './ui-workspace.js';
import {configurationButton} from './ui-s03.js';
import {chart} from './ui-plots.js';
import {scheduleEditor} from './v3-schedule-editor.js';
import {controlNames as names,controlUnit as unit,scheduleVersions,validateSchedule} from './v3-schedule-contract.js';

const approvedEngines=new Set(['seismic_nodsim.s03_forward','seismic_nodsim.s03_future','seismic_nodsim.blackoil60','seismic_nodsim.posterior96']);

export async function publishedSchedule(ctx) {
  const model=ctx.model;
  if(!model||model.data_kind==='field'||model.scientific_type==='s04_field_prior')return null;
  const type=model.scientific_type==='s03_posterior'?'future':'forward';
  const start=type==='future'?model.history_end:0;
  const editor=configurationButton(ctx,type);
  const versions=scheduleVersions(ctx,type);
  const version=versions.find(item=>item.id===ctx.options.scheduleVersion);
  const versionControl=versions.length?field('制度版本',select([['','已发布任务'],...versions.map(item=>[item.id,item.name])],
    version?.id??'',scheduleVersion=>ctx.update({scheduleVersion,scheduleWell:null}),'制度版本')):null;
  const jobs=ctx.data.jobs.filter(item=>item.model_id===model.id&&item.status==='succeeded'&&approvedEngines.has(item.engine_id));
  const job=jobs.find(item=>item.id===ctx.options.scheduleJob)??jobs[0];
  const taskQuery=job&&!version?ctx.get(`/jobs/${job.id}/view`,{project_id:ctx.project.id,scientific:'forward'}):null;
  const data=await taskQuery;
  if(data&&(data.model_id!==model.id||data.job_id!==job.id))throw Error('制度数据与选定模型不一致。');
  let wells=data?.axes.well_names;
  if(!wells&&(editor||version)) {
    const network=await ctx.get(`/models/${encodeURIComponent(model.id)}/scientific`,{project_id:ctx.project.id});
    wells=network.scene.layers.find(layer=>layer.name==='W · 井')?.ids??[];
  }
  if(!data&&!version&&!wells?.length)return null;
  const schedule=version?validateSchedule(version.parameters.schedule,wells,start):data?.schedule;
  const sourceJob=version?version.parameters.source_job_id:data?.job_id;
  let editableSchedule=version?.parameters.schedule;
  if(!version&&job&&editor) {
    const record=await ctx.get(`/jobs/${job.id}`,{project_id:ctx.project.id});
    if(record.model_id!==model.id||record.id!==job.id)throw Error('任务配置与选定模型不一致。');
    editableSchedule=record.request?.config?.schedule ?? (!schedule?.preview&&type==='forward'?schedule:null);
  }
  const author=writable(ctx)&&editor&&wells?.length&&(!schedule||editableSchedule)?scheduleEditor(ctx,{
    wells,type,original:editableSchedule,sourceJob,parent:version
  }):null;
  if(!schedule)return {body:empty('当前版本尚无发布的注采制度','可编辑新制度并保存版本。'),
    side:stack(versionControl),actions:[author,editor]};
  const well=wells.includes(ctx.options.scheduleWell)?ctx.options.scheduleWell:wells[0];
  const events=schedule.events.flatMap(event=>event.wells[well]?[{day:event.day,...event.wells[well]}]:[]);
  const modes=[...new Set(events.map(record=>record.mode))];
  const controlModes=modes.filter(name=>name&&unit(name));
  const trendMode=controlModes.includes(ctx.options.scheduleMode)?ctx.options.scheduleMode:controlModes[0];
  const rows=events.filter(record=>record.mode===trendMode&&Number.isFinite(record.target));
  const scope=()=>kv([['源任务',sourceJob],['制度版本',version?.id],['上个版本',version?.parent_id],['模型',model.id],['井',well],
    ['制度结束日',schedule.end_day],['当前井登记事件',events.length],['登记制度事件总数',schedule.event_count??schedule.events.length]]);
  const controlTable=()=>table(['生效时间 (d)','控制方式','目标值','目标单位','限压 (MPa)'],events.map(record=>[
    record.day,names[record.mode]??record.mode,record.target,unit(record.mode),record.bhp_limit
  ]));
  const timeline=rows.length?chart(`${well} · 井控事件`,rows,[{key:'target',label:names[trendMode]??trendMode,pointsOnly:true}],{
    x:'day',xLabel:'生效时间 (d)',yLabel:unit(trendMode),source:{源任务:sourceJob,制度版本:version?.id,模型:model.id,井名:well}
  }):empty('所选井未登记数值目标','关井事件可在制度表中查看。');
  const side=stack(versionControl,job&&!version?field('源任务',select(jobs.map(item=>[item.id,item.id]),job.id,
    scheduleJob=>ctx.update({scheduleJob,scheduleWell:null}),'制度源任务')):null,
    field('井',select(wells,well,scheduleWell=>ctx.update({scheduleWell}),'制度井')),
    field('指标',select(controlModes.map(mode=>[mode,names[mode]??mode]),trendMode,
      scheduleMode=>ctx.update({scheduleMode}),'控制目标曲线')),scope());
  return {body:stack(timeline,schedule.preview?text('当前只显示首尾事件。') : null,div('v3-schedule-events',controlTable())),side,
    actions:[author,editor,job&&!version?downloadLink(ctx,'导出成果清单',`/jobs/${job.id}/manifest`):null,
      btn('导出制度记录',()=>exportJSON('注采制度',{jobId:sourceJob,versionId:version?.id,modelId:model.id,well,events,schedule}))],
    resultTabs:{'井控明细':controlTable,'控制切换':()=>table(['模式','登记次数'],modes.map(mode=>[names[mode]??mode,events.filter(event=>event.mode===mode).length])),
      '检查记录':scope},status:version?'已登记制度版本':'已发布任务制度'};
}
