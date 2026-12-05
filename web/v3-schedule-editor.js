import {btn,div,empty,field,kv,row,select,stack,table,text,why} from './ui-core.js';
import {input,modal} from './ui-workspace.js';
import {chart} from './ui-plots.js';
import {csvInput} from './ui-s03.js';
import {controlNames,controlUnit,scheduleModule,startSchedule,validateSchedule} from './v3-schedule-contract.js';

export function scheduleEditor(ctx,{wells,type,original,sourceJob,parent}) {
  return btn('编辑注采制度',()=>{
    const start=type==='future'?ctx.model.history_end:0;
    let draft=structuredClone(original??startSchedule(wells,start));
    const resources=(parent?.parameters.input_sources??[]).map(resource=>({...resource}));
    const name=input('', 'text',{required:true,maxlength:120,'aria-label':'制度版本名称'});
    const end=input(draft.end_day,'number',{step:'any',min:start,'aria-label':'草稿结束日'});
    const well=select(wells,wells[0],null,'草稿井名');
    const day=input(start,'number',{step:'any',min:start,'aria-label':'草稿事件日'});
    const mode=select(Object.entries(controlNames),'shut',null,'草稿井控方式');
    const target=input('', 'number',{min:0,step:'any','aria-label':'草稿目标值'});
    const limit=input('', 'number',{min:0,step:'any','aria-label':'草稿限压'});
    const timeline=div('v3-schedule-timeline');
    const records=div('v3-schedule-events');
    const status=div('v3-object');
    let selectedDay=null;
    let lastUnit=null;
    const calendar={origin:input('', 'date',{'aria-label':'制度起算日期'}),end:input('', 'date',{'aria-label':'制度 CSV 截止日期'})};
    const imports=csvInput(ctx,'schedule',value=>{
      draft=structuredClone(validateSchedule(value,wells,start));
      end.value=String(draft.end_day);
      resources.length=0;
      status.replaceChildren(text('CSV 已转换为模型井控事件。'));
      loadEvent(draft.events[0].day);
    },{future:type==='future',calendar,resources});
    function controlInputs() {
      lastUnit=controlUnit(mode.value);
      target.disabled=mode.value==='shut';
      limit.disabled=controlUnit(mode.value)!=='sm³/d';
    }
    function loadEvent(eventDay) {
      const item=draft.events.find(event=>event.day===eventDay);
      if(!item)return;
      const control=item.wells[well.value];
      selectedDay=eventDay;
      day.value=String(eventDay);
      mode.value=control.mode;
      target.value=control.target??'';
      limit.value=control.bhp_limit??'';
      controlInputs();
      draw();
    }
    function draw() {
      const entries=draft.events.map(event=>({day:event.day,...event.wells[well.value]}));
      const rows=entries.filter(item=>item.mode===mode.value&&Number.isFinite(item.target));
      const unit=controlUnit(mode.value);
      timeline.replaceChildren(rows.length ? chart(`${well.value} · ${controlNames[mode.value]}`,rows,
        [{key:'target',label:controlNames[mode.value],pointsOnly:true}],{
          x:'day',xLabel:'生效日 (d)',yLabel:unit,onPick:entry=>loadEvent(entry.day),small:true,
          source:{模型:ctx.model.id,井名:well.value,来源:'编辑中的制度'}
        }) : empty('当前控制方式未登记数值目标','从下表选择事件可读取对应井控。'));
      records.replaceChildren(table(['起始日 (d)','截止日 (d)','控制方式','目标','单位','限压 (MPa)'],
        entries.map((item,index)=>[item.day,entries[index+1]?.day??Number(end.value),controlNames[item.mode],
          item.target,controlUnit(item.mode),item.bhp_limit]),
        {select:entries.findIndex(item=>item.day===selectedDay),onRow:index=>loadEvent(entries[index].day)}));
    }
    const apply=btn('写入井控变更',()=>{
      try {
        const when=day.valueAsNumber;
        if(!Number.isFinite(when)||when<start||when>=end.valueAsNumber) throw Error('井控事件日须位于起算日与结束日之间。');
        const events=structuredClone(draft.events);
        let entry=events.find(event=>event.day===when);
        if(entry&&when!==selectedDay) throw Error('同一井和同一事件日已有记录，请从表中选择后修改。');
        if(!entry) {
          const prior=events.findLast(event=>event.day<when);
          entry={day:when,wells:structuredClone(prior.wells)};
          events.push(entry);
          events.sort((a,b)=>a.day-b.day);
        }
        const before=entry.wells[well.value];
        const next={mode:mode.value};
        if(!target.disabled)next.target=target.valueAsNumber;
        if(!limit.disabled&&limit.value!=='')next.bhp_limit=limit.valueAsNumber;
        if(!target.disabled&&Number.isFinite(before.reference_depth_m))next.reference_depth_m=before.reference_depth_m;
        entry.wells[well.value]=next;
        draft=validateSchedule({...draft,end_day:end.valueAsNumber,events},wells,start);
        selectedDay=null;
        draw();
        status.replaceChildren(text('已写入当前制度。'));
      } catch(error) {status.replaceChildren(text(why(error)));}
    });
    well.onchange=()=>loadEvent(selectedDay??draft.events[0].day);
    mode.onchange=()=>{
      const unit=controlUnit(mode.value);
      if(unit!==lastUnit)target.value='';
      if(unit!=='sm³/d'||unit!==lastUnit)limit.value='';
      controlInputs();
      draw();
    };
    end.onchange=draw;
    loadEvent(draft.events[0].day);
    const dialog=modal('注采制度编辑',stack(kv([['模型',ctx.model.id],['起算日 (d)',start],['来源任务',sourceJob],['父版本',parent?.name]]),
      row(field('版本名称',name),field('结束日 (d)',end)),row(field('井',well),field('事件日 (d)',day),field('控制方式',mode),
        field('目标值',target,'按控制方式使用 MPa 或 sm³/d'),field('限压 (MPa)',limit),apply),status,timeline,records,
      row(field('CSV 起算日期',calendar.origin),field('CSV 截止日期',calendar.end)),imports), '保存制度版本', async()=>{
      const schedule=validateSchedule({...draft,end_day:end.valueAsNumber},wells,start);
      const record=await ctx.write(ctx.projectPath('configs'),{name:name.value.trim(),module:scheduleModule,model_id:ctx.model.id,
        scope_id:ctx.scope?.id??null,parent_id:parent?.id??null,
        parameters:{schema:'well-controls/v1',type,schedule,source_job_id:sourceJob??null,input_sources:resources}});
      ctx.options.scheduleVersion=record.id;
      ctx.notify('注采制度版本已保存。');
      await ctx.refresh();
    });
    dialog.classList.add('v3-schedule-editor');
  },{kind:'primary'});
}
