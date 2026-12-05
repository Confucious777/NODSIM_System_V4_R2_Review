import { modelReferenceButton, modelMappingPane } from './v3-model-lineage.js';
import { scenes } from './v3-catalog.js';
import { tokens } from './v3-tokens.js';
import { badge, btn, details, div, el, empty, exportJSON, field, fmt, kv, loading, note, number, panel, row, select, stack, table, tabs, text, why } from './ui-core.js';
import { downloadLink, input, textarea, writable } from './ui-workspace.js';
import { geometry, seismic, dynamicFields, equivalence, modelData } from './v3-science.js';
import { compareModelParameters } from './v3-model-comparison.js';
import { chart } from './ui-plots.js';
import { researchSeriesId } from './v3-theme.js';
import { registeredTable } from './v3-results.js';
import { failureState, workState } from './v3-states.js';
import { forwardPlanControl, forwardPlanSummary, forwardPlanPreflight, forwardPlanSubmit } from './v3-forward-plans.js';
import { plannedDefinitions as diagnostic, plannedAdapters } from './v3-planned.js';

export {plannedAdapters};

const geometryIds = new Set(['02','10','11','12','13','14','15','16','17','22','47']);
const legacy = {
  '08':['overview','assets','./ui-management.js'],
  '20':['reduction','views','./ui-analysis.js'], '21':['reduction','views','./ui-analysis.js'],
  '23':['reduction','tests','./ui-analysis.js'],
  '29':['simulation','curves','./ui-series.js'],
  '32':['history','obs','./ui-series.js'], '33':['history','compare','./ui-series.js'],
  '34':['history','params','./ui-series.js'], '35':['history','params','./ui-series.js'],
  '44':['jobs','list','./ui-jobs.js'], '45':['jobs','results','./ui-jobs.js'],
};
const stateLabels = {queued:'已排队',running:'运行中',validating:'核验中',succeeded:'已完成',failed:'失败',
  cancelled:'已取消',blocked:'等待输入',interrupted:'中断',cancel_requested:'正在取消'};
function routeLink(id,label) {return el('a',{href:'#v3/'+id,class:'btn'},label);}
const topModule = route => scenes.filter(scene=>scene.module===route.module);
const seismicGroups = [
  ['研究区与模型',['09','10','17','18','19']],
  ['基本单元',['11','12','13','14']],
  ['连接与证据',['15','16','47']],
  ['三维通道与路径',['49','50','51','52','53','54']],
];
function pageTabs(route) {
  const all=topModule(route);
  const group=route.module==='地震约束建模' ? seismicGroups.find(([,ids])=>ids.includes(route.id)) : null;
  const options=group ? select(seismicGroups.map(([name,ids])=>[ids[0],name]),group[1][0],
    first=>{location.hash=`#v4/${first}`;},'地震约束建模场景分组') : null;
  const visible=group ? all.filter(scene=>group[1].includes(scene.id)) : all;
  const out=el('nav',{class:'v3-scene-tabs','aria-label':'模块场景'},options,visible.map(scene=>
    el('a',{href:'#v3/'+scene.id,'aria-current':scene.id===route.id?'page':null},scene.title)));
  requestAnimationFrame(()=>{
    const active=out.querySelector('[aria-current="page"]');
    if(active && active.offsetLeft + active.offsetWidth > out.clientWidth)out.scrollLeft=active.offsetLeft-16;
  });
  return out;
}
function records(ctx) {return kv([['项目',ctx?.project.name],['研究区',ctx?.scope?.name],['模型',ctx?.model?.name],
  ['数据性质',ctx?.model?.data_kind],['模型参数',ctx?.model?.parameter_status],['坐标状态',ctx?.model?.coordinate_status]]);}
function taskTable(ctx) {return table(['任务','状态','引擎'],(ctx?.data.jobs || []).slice(0,12).map(j=>[j.id,stateLabels[j.status]??j.status,j.engine_id]));}
function modelTable(ctx) {return table(['模型名称','数据域','模型版本','上游模型'],ctx.data.models.map(m=>[
  btn(m.name,()=>ctx.selectModel(m.id),{kind:'mini'}),m.data_kind,m.version,m.parent_id]));}
function resultDock(route, ctx, result, resultTabs, bindResults) {
  const panelId=`v3-${route.id}-result-panel`;
  const slot=el('div',{class:'v3-results-content',id:panelId,role:'tabpanel'});
  const list=route.results.map((label,i)=>[String(i),label]);
  let selected='0';
  const nav=div('v3-results-tabs');
  let revision=0;
  async function selectTab(key) {
    selected=key;
    slot.removeAttribute('aria-busy');
    const current=++revision;
    const keepFocus=nav.contains(document.activeElement);
    const tabBar=tabs(list,selected,selectTab,'结果标签');
    const buttons=Array.from(tabBar.querySelectorAll('[role=tab]'));
    buttons.forEach((button,index)=>{
      button.id=`v3-${route.id}-result-tab-${index}`;
      button.tabIndex=String(index)===key?0:-1;
      button.setAttribute('aria-controls',panelId);
    });
    nav.replaceChildren(tabBar);
    const currentButton=buttons[Number(key)];
    slot.setAttribute('aria-labelledby',currentButton.id);
    if(keepFocus)currentButton.focus({preventScroll:true});
    const label=list[Number(key)][1];
    const view=resultTabs?.[label] ?? (key==='0' ? result : null);
    const fallback=()=>/日志|最近任务|计算记录/.test(label) ? taskTable(ctx) :
      empty('当前版本未发布此项结果',label);
    function show(node) {
      slot.dataset.v3State=workState(node);
      slot.replaceChildren(node);
    }
    if(typeof view!=='function') {
      show(view??fallback());
      return;
    }
    slot.dataset.v3State='loading';
    slot.setAttribute('aria-busy','true');
    slot.replaceChildren(loading(`正在读取${label}…`));
    try {
      const content=await view();
      if(current===revision&&!ctx?.signal.aborted)show(content??fallback());
    } catch(error) {
      if(current===revision&&!ctx?.signal.aborted) {
        const outcome=failureState(error);
        slot.dataset.v3State=outcome.state;
        slot.replaceChildren(empty(`${label}${outcome.status}`,why(error)),btn('重试读取',()=>selectTab(key)));
      }
    } finally {
      if(current===revision)slot.removeAttribute('aria-busy');
    }
  }
  nav.addEventListener('keydown',event=>{
    const index=Number(selected);
    const targets={ArrowLeft:(index-1+list.length)%list.length,ArrowRight:(index+1)%list.length,Home:0,End:list.length-1};
    if(!Object.hasOwn(targets,event.key))return;
    event.preventDefault();
    selectTab(String(targets[event.key]));
  });
  bindResults?.(label=>{if(list[Number(selected)]?.[1]===label)selectTab(selected);});
  selectTab('0');
  const fold=el('details',{class:'v3-results',open:true},el('summary',{},'结果与来源'),nav,slot);
  const resize=el('button',{class:'v3-resize-results',type:'button','aria-label':'调整结果面板高度',
    title:'拖动或按上下方向键调整高度，Home 恢复默认'});
  const dock=div('v3-results-dock',fold,resize);
  const heightKey='nodsim.v3.resultsHeight';
  const defaultHeight=tokens.layout_px.bottomDefault;
  const maxSavedHeight=480;
  const minHeight=94;
  const storedHeight=Number(localStorage.getItem(heightKey));
  if(Number.isFinite(storedHeight) && storedHeight>=minHeight && storedHeight<=maxSavedHeight) {
    dock.style.setProperty('--v3-results-height',`${storedHeight}px`);
  }
  function resizeTo(height) {
    const areaHeight=dock.parentElement.getBoundingClientRect().height;
    const maximum=Math.max(minHeight,Math.min(maxSavedHeight,Math.floor(areaHeight/2)));
    const next=Math.round(Math.max(minHeight,Math.min(maximum,height)));
    dock.style.setProperty('--v3-results-height',`${next}px`);
    return next;
  }
  let drag;
  resize.onpointerdown=event=>{
    if(event.button!==0)return;
    resize.focus({preventScroll:true});
    event.preventDefault();
    drag={pointer:event.pointerId,y:event.clientY,height:dock.getBoundingClientRect().height};
    resize.setPointerCapture(event.pointerId);
  };
  resize.onpointermove=event=>{
    if(drag?.pointer===event.pointerId)drag.next=resizeTo(drag.height+drag.y-event.clientY);
  };
  resize.onlostpointercapture=event=>{
    if(drag?.pointer!==event.pointerId)return;
    if(drag.next!==undefined)localStorage.setItem(heightKey,String(drag.next));
    drag=undefined;
  };
  resize.onkeydown=event=>{
    if(!['ArrowUp','ArrowDown','Home'].includes(event.key))return;
    event.preventDefault();
    const height=event.key==='Home'?defaultHeight:dock.getBoundingClientRect().height+(event.key==='ArrowUp'?12:-12);
    localStorage.setItem(heightKey,String(resizeTo(height)));
  };
  return dock;
}

function projects(ctx, runtime) {
  const filter=input('','search',{'aria-label':'搜索项目',placeholder:'按项目名称搜索'});
  const list=div('v3-projects');
  const order=select([['new','最近更新'],['name','名称']],'new',()=>refresh(),'项目排序');
  function refresh() {
    const matching=runtime.projects.filter(p=>p.name.toLowerCase().includes(filter.value.trim().toLowerCase()));
    matching.sort((a,b)=>order.value==='name'?a.name.localeCompare(b.name,'zh'):String(b.updated_at).localeCompare(String(a.updated_at)));
    list.replaceChildren(...matching.map(p=>el('article',{class:'v3-project-card'},
      el('small',{},p.dataset ? '已关联资料' : '独立项目'),el('h3',{},p.name),text(p.description||'已登记油藏项目'),
      row(btn('打开项目',()=>runtime.openProject(p.id),{kind:'primary'})))));
    if(!matching.length)list.append(empty('没有匹配项目','可以新建项目或导入项目文件。'));
  }
  filter.addEventListener('input',refresh);refresh();
  return {body:stack(filter,list),side:field('排序方式',order),actions:[btn('新建项目',runtime.newProject,{kind:'primary'}),btn('导入项目 ZIP',runtime.importProject,{glyph:'folder'})],
    results:table(['名称','最近更新','状态'],runtime.projects.map(p=>[p.name,p.updated_at,p.status]))};
}

function settings(ctx) {
  const defaultBackground='浅灰蓝';
  const defaultMouse='engineering';
  const background=select(['浅灰蓝','纯白','深色'],localStorage.getItem('nodsim.v3.background')??defaultBackground,
    null,'三维背景');
  const mouse=select([['engineering','工程'],['web','Web']],localStorage.getItem('nodsim.v3.mouse')??defaultMouse,
    null,'鼠标方案');
  const preview=()=>kv([['界面主题','NODSIM V4.0 R2'],['科研图表','Nature/NPG'],['三维背景',background.value],
    ['鼠标预设',mouse.value==='web'?'Web':'工程'],['保存范围','当前浏览器']]);
  const save=()=>{
    localStorage.setItem('nodsim.v3.background',background.value);
    localStorage.setItem('nodsim.v3.mouse',mouse.value);
    ctx.notify('视窗设置已保存');
  };
  const restore=()=>{
    background.value=defaultBackground;
    mouse.value=defaultMouse;
    save();
  };
  const shortcuts=()=>table(['操作','工程预设','Web 预设'],[
    ['选择','左击','左击'],['多选','Ctrl + 左击','Ctrl + 左击'],['旋转','中键拖动','左键拖动'],
    ['平移','Shift + 中键拖动','右键或中键拖动'],['缩放','点击后滚轮','点击后滚轮'],
    ['框选','Alt + 左键拖动','Alt + 左键拖动'],['聚焦','双击','双击'],['适配视图','F','F'],['复位','Home','Home']
  ]);
  return {body:stack(panel('常规设置',stack(field('三维背景',background),field('鼠标方案',mouse))),
    panel('用户界面',kv([['界面主题','R1 深蓝与浅色工作区'],['图表主题','Nature/NPG'],['设置作用域','当前浏览器']]))),
    resultTabs:{'配置预览':preview,'快捷键':shortcuts,'恢复默认':()=>stack(kv([['三维背景',defaultBackground],['鼠标方案','工程']]),
      btn('恢复默认设置',restore))},actions:[btn('保存设置',save,{kind:'primary'})]};
}

function modelVersions(ctx) {
  const models=ctx.data.models;
  const current=ctx.model;
  const scopes=new Map(ctx.data.scopes.map(item=>[item.id,item.name]));
  const kinds=Array.from(new Set(models.map(item=>item.data_kind).filter(Boolean)));
  const states=Array.from(new Set(models.map(item=>item.status??item.stage).filter(Boolean)));
  const scope=select([['','全部研究区'],...scopes],'',draw,'按研究区筛选');
  const kind=select([['','全部数据域'],...kinds.map(value=>[value,value])],'',draw,'按类型筛选');
  const state=select([['','全部版本状态'],...states.map(value=>[value,value])],'',draw,'按状态筛选');
  const search=input('','search',{'aria-label':'查找模型版本',placeholder:'名称或版本 ID'});
  const list=div('v3-model-versions');
  const actions=[];
  function draw() {
    const query=search.value.trim().toLowerCase();
    const filtered=models.filter(item=>(!scope.value||item.scope_id===scope.value)&&(!kind.value||item.data_kind===kind.value)
      &&(!state.value||(item.status??item.stage)===state.value)&&(!query||`${item.name} ${item.id}`.toLowerCase().includes(query)));
    list.replaceChildren(table(['模型名称','研究区','数据域','状态','版本','父版本'],filtered.map(item=>[
      btn(item.name,()=>ctx.selectModel(item.id),{kind:'mini',title:item.id}),scopes.get(item.scope_id)??item.scope_id,
      item.data_kind,item.status??item.stage,item.version,item.parent_id
    ]),{message:'没有符合条件的模型版本'}));
  }
  draw();
  search.oninput=draw;
  if(current)actions.push(btn('打开此模型',()=>ctx.go('v3/02'),{kind:'primary'}));
  const parent=models.find(item=>item.id===current?.parent_id);
  if(parent)actions.push(btn('查看父版本',()=>ctx.selectModel(parent.id)));
  const sourceJob=ctx.data.jobs.find(job=>job.id===current?.source_job_id&&job.project_id===ctx.project.id);
  if(sourceJob)actions.push(btn('查看来源任务',()=>ctx.next('v4/44',{job:sourceJob.id,tab:'list',status:'all'})));
  if(current)actions.push(modelReferenceButton(ctx));
  if(current?.edit_namespace||current?.id===`${ctx.project.id}-static`)
    actions.push(btn('打开编辑草稿',async()=>{
      const {openModelEditor}=await import('./ui-model-editor.js');
      if(!ctx.signal.aborted)openModelEditor(ctx);
    }));
  const mapping=()=>modelMappingPane(ctx);
  const verify=()=>{
    const jobs=ctx.data.jobs.filter(job=>job.model_id===current?.id&&job.status==='succeeded');
    return table(['已完成任务','操作','引擎','配置摘要'],jobs.map(job=>[
      btn(job.id,()=>ctx.next('v3/44',{job:job.id}),{kind:'mini'}),job.operation,job.engine_id,job.request_hash
    ]),{message:'所选版本暂无已完成的计算记录'});
  };
  return {body:stack(search,list),side:stack(field('研究区',scope),field('数据域',kind),field('版本状态',state),records(ctx)),actions,
    resultTabs:{'模型版本':()=>kv([['当前版本',current?.id],['父版本',current?.parent_id],['来源任务',current?.source_job_id],
      ['坐标状态',current?.coordinate_status]]),'映射记录':mapping,'验证记录':verify}};
}

async function fieldAssets(ctx, role, label, sceneId) {
  const properties=['06','26'].includes(sceneId);
  const modelHasAsset=ctx.model?.scientific_type==='s04_field_prior'&&ctx.model.artifact_bindings?.[role];
  if(!modelHasAsset||properties&&ctx.options.propertyRegistry) {
    const {assetBrowser}=await import('./ui-management.js');
    const actions=properties&&modelHasAsset?[btn('查看模型物性',()=>ctx.update({propertyRegistry:false}))]:[];
    return {body:assetBrowser(ctx,properties?['pvt','relperm']:null),actions};
  }
  const {reviewDownload}=await import('./ui-field-review.js');
  const response=await fetch(ctx.url(`/models/${encodeURIComponent(ctx.model.id)}/field-files/${role}`,{project_id:ctx.project.id}),{signal:ctx.signal});
  if(!response.ok) throw Error(`${label}读取失败 HTTP ${response.status}`);
  const {readCSV}=await import('./ui-tabular.js');
  const parsed=readCSV(await response.text());
  const columns=parsed.columns;
  const rows=parsed.rows;
  const binding=ctx.model.artifact_bindings[role];
  if(sceneId==='28') {
    const {engineeringSchedule}=await import('./v4-engineering-schedule.js');
    return engineeringSchedule(ctx,parsed,binding,reviewDownload(ctx,role));
  }
  if(!Array.isArray(columns)||!Array.isArray(rows)) throw Error('文件没有可识别的表头');
  let preview=table(columns,rows.slice(0,100).map(r=>columns.map(c=>r[c])));
  let body=stack(text(`${fmt(rows.length)} 条 · 显示前 100 条`),preview);
  let side;
  if(role==='pvt'||role==='relperm') {
    const datasets=[...new Set(rows.map(r=>r.keyword))];
    const key=datasets.includes(ctx.options.propertyKey)?ctx.options.propertyKey:datasets[0];
    const act=rows.filter(r=>r.keyword===key);
    const kind=role==='pvt'?'pressure_MPa':'saturation';
    const metrics=role==='pvt'?[['formation_volume_factor','体积系数','地层体积／标准体积'],['viscosity_cP','黏度','cP']]
      : [['kr_displacing','驱替相相对渗透率','无量纲'],['kr_oil','油相相对渗透率','无量纲'],['pc_MPa','毛管压力','MPa']];
    const groups=[...new Set(act.map(r=>r.table))];
    const r=groups.includes(ctx.options.propertyRegion)?ctx.options.propertyRegion:groups[0];
    const records=act.filter(value=>value.table===r);
    const ordered=records.map(record=>({x:number(record[kind]),record})).filter(sample=>sample.x!=null).sort((a,b)=>a.x-b.x);
    const query=input(ordered[0]?.x??'','number',{step:'any',min:ordered[0]?.x,max:ordered.at(-1)?.x,'aria-label':'物性插值坐标'});
    const readout=div('v3-property-probe',text('选择原始记录或输入当前物性区间内的坐标。'));
    function sampleAt(x, exactRecord=null) {
      if(!Number.isFinite(x))return;
      const comparable=ordered.filter(item=>item.x===x);
      if(!exactRecord&&comparable.length>1) {
        readout.replaceChildren(empty('该坐标有多条已登记记录','可从原始数据表选择一条明确的记录。'));
        return;
      }
      const exact=exactRecord??comparable[0]?.record;
      const upper=ordered.findIndex(item=>item.x>x);
      const lo=ordered[upper-1], hi=ordered[upper];
      if(!exact&&(!lo||!hi)) {
        readout.replaceChildren(empty('查询超出登记区间'));
        return;
      }
      if(!exact&&[lo.x,hi.x].some(value=>ordered.filter(item=>item.x===value).length>1)) {
        readout.replaceChildren(empty('插值区间存在多条登记记录','请选择一个明确的原始数据点。'));
        return;
      }
      const values=metrics.map(([column,label,unit])=>{
        let value=exact?number(exact[column]):null;
        if(!exact) {
          const a=number(lo.record[column]), b=number(hi.record[column]);
          if(a!=null&&b!=null)value=a+(b-a)*(x-lo.x)/(hi.x-lo.x);
        }
        return {label,value,unit};
      });
      query.value=x;
      readout.dataset.result=JSON.stringify({x,values});
      readout.replaceChildren(kv([['物性表',key],['查询坐标',x],['方式',exact?'原始数据点':'线性插值']]),
        table(['属性','数值','单位'],values.map(({label,value,unit})=>[label,value,unit])));
      plots.forEach(plot=>plot._chart?.cursorAt(x));
    }
    const trace={模型:ctx.model.id,文件:binding.relative_path,'SHA-256':binding.sha256,关键字:key};
    if (r != null) trace.分表=r;
    const plots=metrics.map(([col,title,unit],i)=>chart(`${key} · ${title}`,records,
      [{key:col,label:title,seriesId:['A','B','C'][i]}],{x:kind,xLabel:role==='pvt'?'压力 (MPa)':'饱和度',yLabel:unit,source:trace,
        onPick:row=>sampleAt(number(row[kind]),row)}));
    preview=table(columns,records.slice(0,100).map(record=>columns.map(col=>record[col])),
      {onRow:index=>sampleAt(number(records[index][kind]),records[index])});
    body=stack(div('v3-charts',plots),readout);
    side=stack(field('物性表类型',select([['pvt','PVT'],['relperm','相对渗透率']],role,v=>ctx.update({propertyRole:v,propertyKey:null}),'物性表类型')),
      field('物性关键字',select(datasets,key,v=>ctx.update({propertyKey:v}),'物性关键字')),
      groups.length>1?field('相渗分区',select(groups.map(g=>[g,g]),r,v=>ctx.update({propertyRegion:v}),'相渗分区')):null,
      field(role==='pvt'?'查询压力 (MPa)':'查询饱和度',query),btn('查询物性',()=>{
        if(query.reportValidity())sampleAt(number(query.value));
      },{disabled:!ordered.length}));
  }
  const origin=()=>stack(kv([['模型版本',ctx.model.id],['源文件',binding.relative_path],['SHA-256',binding.sha256]]),reviewDownload(ctx,role));
  const unitRows=role==='pvt' ? [['压力','pressure_MPa','MPa'],['体积系数','formation_volume_factor','地层体积／标准体积'],['黏度','viscosity_cP','cP']]
    : [['饱和度','saturation','比例'],['相对渗透率','kr_oil / kr_displacing','无量纲'],['毛管压力','pc_MPa','MPa']];
  const units=()=>table(['物理量','原始字段','登记单位'],unitRows);
  const resultTabs={
    '06':{'原始数据表':preview,'单位检查':units,'版本记录':origin},
    '26':{'物性表':preview,'单位校验':units,'配置记录':origin},
  };
  const importProperty=['06','26'].includes(sceneId)&&writable(ctx)?btn('导入物性',async()=>{
    const {assetForm}=await import('./ui-management.js');
    return assetForm(ctx,role);
  }):null;
  const registry=properties?btn('查看项目物性',()=>ctx.update({propertyRegistry:true})):null;
  return {body,side,actions:[importProperty,registry,reviewDownload(ctx,role)],results:preview,resultTabs:resultTabs[sceneId]};
}

async function comparison(ctx) {
  const { planWorkspace }=await import('./ui-rc.js');
  let registry;
  const body=await planWorkspace({...ctx,rcModern:true,onPlanDetails:result=>{registry=result;}},'plans')
    ?? empty('所选模型没有可配置的 Restart 记录');
  if(!registry)return {body};
  const {restart,scenarios,wells}=registry;
  const list=()=>table(['方案','版本','方案来源','预测时长 (d)','井控事件'],scenarios.map(plan=>[
    plan.name,plan.version,plan.parent_id??'新建方案',plan.rc_plan.days,plan.rc_plan.events.length
  ]));
  const state=()=>stack(kv([['Restart',restart.job_id],['历史截止 (d)',restart.cutoff],['可用井',wells.length]]),
    text('保存时校验各井事件与 Restart 的适配情况。运行预测时可为本次任务提交压力及注入量约束。'));
  const info=()=>text('使用已登记的三相黑油模型并行预测。贝叶斯优化以同一 Restart 作比较，推荐方案的独立复算见发布成果。');
  return {body,resultTabs:{'方案列表':list,'约束检查':state,'算法说明':info},actions:[routeLink('43','打开方案结果对比')]};
}

async function research(ctx) {
  const id=ctx.model?.id;
  if(!id)return {body:empty('请选择已登记的模型版本')};
  const jobs=(await ctx.get('/jobs',{project_id:ctx.project.id})).items.filter(job=>job.model_id===id&&job.status==='succeeded'
    &&job.engine_id?.startsWith('seismic_nodsim.rc_plans_'));
  const archive=ctx.model.engineering_forward?await ctx.get(`/models/${id}/research`,{project_id:ctx.project.id}):null;
  const chosen=ctx.options.rcResult==='archive'?null:jobs.find(job=>job.id===ctx.options.rcResult)??jobs[0];
  const readResult=chosen?await (await import('./ui-rc.js')).readPublishedComparison(ctx,chosen):null;
  const chooseJob=jobs.length?field('成果任务',select([
    ...jobs.map(job=>[job.id,job.id]),...(archive?.available?[['archive','已登记工程研究归档']]:[])
  ],chosen?.id??'archive',rcResult=>ctx.update({rcResult,researchSchemes:null,researchWindow:null}),'成果任务')):null;
  let data=archive;
  if(readResult) {
    const {result,chosen:record}=readResult;
    const ids=record.request?.config?.scenario_ids??[];
    data={available:true,job_id:record.id,model_id:record.model_id,history_end_day:result.cutoff_day,relative_days:true,
      scope:readResult.comparison.data_kind??record.request?.data_kind,
      restart_job_id:result.source_job_id,checkpoint_sha256:record.request?.config?.restart_sha256,
      selected_plan:result.trials[result.selected]?.name,method:result.method,
      independent:result.independent,constraints:result.constraints,trials:result.trials,
      series:result.trials.flatMap((trial,index)=>Array.isArray(trial.days)?[{
        ...trial,trialIndex:index,id:result.method==='batch'?ids[index]??`${record.id}:${index}`:`${record.id}:${index}`
      }]:[])};
  }
  if(!data?.available)return {body:empty('所选模型尚未发布开发方案成果','可从已登记的 Restart 创建方案。'),
    actions:[routeLink('42','打开开发方案配置')],side:chooseJob};
  const schemes=data.series.map(record=>({...record,seriesId:researchSeriesId(record)}));
  const selected=new Set(ctx.options.researchSchemes??schemes.map(record=>record.seriesId));
  const entries=schemes.filter(record=>selected.has(record.seriesId));
  const metrics={oil:{key:'oil_sm3',name:'累计产油',unit:'sm³',endLabel:'周期累计产油'},
    pressure:{key:'mean_pressure_MPa',name:'平均压力',unit:'MPa',endLabel:'期末平均压力'}};
  const archivedPhaseRates = schemes.length>0&&schemes.every(record=>Array.isArray(record.water_cut_pct)&&Array.isArray(record.water_injected_sm3));
  if(readResult||archivedPhaseRates)Object.assign(metrics,{
    water_cut:{key:'water_cut_pct',name:'含水率',unit:'%',endLabel:'期末含水率'},
    oil_per_water:{key:'oil_per_water',name:'单位注水产油量',unit:'sm³/sm³',endLabel:'周期单位注水产油量'},
  });
  const metricId=Object.hasOwn(metrics,ctx.options.researchMetric)?ctx.options.researchMetric:'oil';
  const metric=metrics[metricId];
  let diagnostics;
  const requiresRates=['water_cut','oil_per_water'].includes(metricId);
  if(requiresRates&&readResult) {
    const values=await ctx.get(`/jobs/${data.job_id}/view`,{project_id:ctx.project.id,scientific:'scenario_series'});
    if(values.job_id!==data.job_id||values.model_id!==id)throw Error('方案诊断与当前任务不一致。');
    diagnostics=new Map(values.series.map(record=>[record.index,record]));
  }
  const indexed=entries.map(record=>{
    const trace=diagnostics ? diagnostics.get(record.trialIndex) : record;
    if(!trace||trace.name!==record.name||trace.days.length!==record.days.length||
      trace.days.some((day,i)=>day!==record.days[i]))throw Error('方案指标与登记的方案时间轴不一致。');
    const key=metricId==='oil_per_water'?'oil_sm3':metric.key;
    const values=trace[key];
    const water=trace.water_injected_sm3;
    const aligned=series=>Array.isArray(series)&&series.length===trace.days.length;
    if(!aligned(values)||(metricId==='oil_per_water'&&!aligned(water)))throw Error('方案指标与登记的时点不一致。');
    return new Map(trace.days.map((day,i)=>[day,{value:values[i]??null,water:water?.[i]??null}]));
  });
  const daySets=schemes.map(record=>new Set(record.days));
  const days=(schemes[0]?.days??[]).filter(day=>daySets.every(set=>set.has(day))).sort((a,b)=>a-b);
  const historyEnd=data.history_end_day;
  const relativeDays=data.relative_days??(data.scope==='research_forecast_from_engineering_prior');
  const timeOrigin=relativeDays?0:historyEnd;
  const stored=ctx.options.researchWindow;
  const start=days.includes(stored?.[0])?stored[0]:days[0];
  const end=days.includes(stored?.[1])?stored[1]:days.at(-1);
  const dateOptions=days.map(day=>[day,`${fmt(day-timeOrigin)} d`]);
  const from=select(dateOptions,start,null,'对比起点');
  const to=select(dateOptions,end,null,'对比终点');
  const updateWindow=btn('应用比较周期',()=>{
    const period=[Number(from.value),Number(to.value)];
    if(period[0]>=period[1])return ctx.notify('比较终点须晚于起点。',true);
    ctx.update({researchWindow:period});
  },{disabled:days.length<2});
  const series=entries.map(record=>({key:record.seriesId,label:record.name,seriesId:record.seriesId}));
  const times=[...new Set(entries.flatMap(record=>record.days))].filter(day=>day>=start&&day<=end).sort((a,b)=>a-b);
  function readAt(index,day) {
    const current=indexed[index].get(day);
    if(!Number.isFinite(current?.value))return null;
    if(metricId!=='oil'&&metricId!=='oil_per_water')return current.value;
    const baseline=indexed[index].get(start);
    if(!Number.isFinite(baseline?.value))return null;
    const oil=current.value-baseline.value;
    if(metricId==='oil')return oil;
    if(!Number.isFinite(current.water)||!Number.isFinite(baseline.water))return null;
    const injected=current.water-baseline.water;
    return injected>0 ? oil/injected : null;
  }
  const rows=times.map(day=>({day:day-timeOrigin,...Object.fromEntries(entries.map((record,i)=>[record.seriesId,readAt(i,day)]))}));
  const totals=Object.fromEntries(entries.map((record,i)=>[record.seriesId,readAt(i,end)]));
  const label=metric.endLabel;
  const filter=el('fieldset',{},el('legend',{},'对比方案'),schemes.map(record=>{
    const checkbox=el('input',{type:'checkbox',checked:selected.has(record.seriesId),'aria-label':`对比方案 ${record.name}`});
    checkbox.onchange=()=>{
      if(checkbox.checked)selected.add(record.seriesId);
      else selected.delete(record.seriesId);
      ctx.update({researchSchemes:[...selected]});
    };
    return el('label',{class:'v3-scheme-check'},checkbox,record.name);
  }));
  const controls=stack(chooseJob,filter,field('对比指标',select(Object.entries(metrics).map(([id,m])=>[id,m.name]),metricId,
    researchMetric=>ctx.update({researchMetric}),'对比指标')),row(field('起点',from),field('终点',to)),updateWindow,
    text('预测时间从历史截止日起算。可选日期来自各方案的共同时间步。'),
    metricId==='oil_per_water'?text('单位注水产油量使用对比起点至当前时刻的产油量除以同期注水量。'):null);
  const source=()=>kv([['模型',data.model_id],['来源任务',data.job_id],['数据性质',data.scope==='synthetic'?'合成算例':data.scope],['历史截止 (d)',historyEnd],
    ['重启任务',data.restart_job_id],['重启摘要',data.checkpoint_sha256],['推荐方案',data.selected_plan],['独立复算',data.independent?.feasible===true || data.independent_rerun?.feasible===true ? '已通过' : null],['周期 (d)',[start-timeOrigin,end-timeOrigin]]]);
  const results=()=>stack(table(['方案',`${label} (${metric.unit})`],entries.map(record=>[record.name,totals[record.seriesId]])),
    details('查看全程约束及指标',table(['方案','累计产油 (sm³)','累计注水 (sm³)','累计注气 (sm³)','约束检查'],data.trials.map(trial=>[
      trial.name,trial.produced_sm3?.oil,trial.injected_sm3?.water,trial.injected_sm3?.gas,
      trial.feasible===true?'通过':trial.reason??trial.violations??'未登记'
    ]))));
  const trace={模型:data.model_id,源任务:data.job_id,周期:`${start-timeOrigin}–${end-timeOrigin} d`,单位:metric.unit};
  const hasValues=rows.some(row=>entries.some(entry=>Number.isFinite(row[entry.seriesId])));
  const zeroInjection=metricId==='oil_per_water'&&entries.length&&times.length&&indexed.every(series=>{
    const first=series.get(start)?.water, last=series.get(end)?.water;
    return Number.isFinite(first)&&first===last;
  });
  const yRange=metricId==='water_cut'?[0,100]:undefined;
  const body=hasValues?div('v3-charts',chart(`${metric.name}趋势`,rows,series,{x:'day',xLabel:'预测时间 (d)',yLabel:metric.unit,yRange,source:trace}),
    chart(label,[{metric:label,...totals}],series,{x:'metric',category:true,bars:true,yLabel:metric.unit,yRange,source:trace})):
    zeroInjection ? empty('所选时段累计注水为零，单位注水产油量留空。') :
      empty('当前周期没有可比较的方案数据','可选择方案并设置共同时间窗。');
  return {body,side:controls,resultTabs:{'方案指标':results,'预测曲线':()=>table(['预测时间 (d)',...entries.map(record=>`${record.name} (${metric.unit})`)],
    rows.slice(0,200).map(record=>[record.day,...entries.map(entry=>record[entry.seriesId])])),'算法说明':source},
    actions:[btn('导出方案对比',()=>exportJSON('开发方案对比',{...data,selection:{metric:metricId,unit:metric.unit,days:[start,end],seriesIds:[...selected],rows,totals}})),
      readResult?downloadLink(ctx,'导出方案原始结果',`/artifacts/${encodeURIComponent(readResult.arrays.id)}/download`,{project_id:ctx.project.id},'scenarios.zip'):null],
    status:'已登记研究方案'};
}

function plannedControls(route,item) {
  const contract=plannedAdapters[item.id];
  const fields=Object.values(item.fields).map(({label,schema})=>field(label,
    input('', ['integer','number'].includes(schema.type)?'number':'text',{disabled:true,placeholder:'待注册能力后配置'}),schema.description));
  const info=()=>kv([['能力',contract.id],['状态','待接入'],['所需条件',contract.prerequisites],['成果用途',contract.supportedOutputs]]);
  return {side:stack(...fields,details('参数与成果接口',info())),info,
    actions:[el('button',{class:'btn primary',disabled:true,title:item.needs},route.action),
      btn('下载接口约定',()=>exportJSON(`${contract.id}-contract`,contract))]};
}

function reserved(ctx,route,item) {
  const controls=plannedControls(route,item);
  return {body:empty('当前暂无此类已验证成果',item.needs,'dynamic'),side:controls.side,actions:controls.actions,
    resultTabs:Object.fromEntries(route.results.map(label=>[label,label==='算法说明'?controls.info:()=>empty('待接入',item.needs)])),status:'待接入'};
}

function appendPlannedControls(view,route) {
  const item=diagnostic[route.id];
  const controls=plannedControls(route,item);
  return {...view,side:stack(view.side,details('待接入算法配置',stack(text(item.needs),controls.side))),
    actions:[...(view.actions??[]),...controls.actions]};
}

async function legacyPage(ctx,id,spec) {
  const [key,tab,mod]=spec;
  const module=await import(mod);
  const options=ctx.options;
  if(options.tab==null) options.tab=tab;
  if(id==='23') {
    let measurement;
    const body=await module[key]({...ctx,options,onReductionDetails:row=>{measurement=row;}});
    if(!measurement)return {body};
    const ready=()=>kv([['研究区',measurement.roi],['分块',measurement.block],['对照轴',measurement.axis],
      ['工况',measurement.mode],['交换比',measurement.ratio],['登记来源',measurement.source]]);
    return {body,side:ready(),resultTabs:{
      '验证指标':()=>table(['时刻 t*','Schur 耗时 (s)','直接解耗时 (s)','最大场差'],measurement.timings.map(record=>[
        record.time_star,record.elapsed_all_steps_s,record.reference_all_steps_s,record.max_field_difference
      ])),'误差统计':()=>table(['方法','时刻 t*','出口 q*','基准 q*','有符号相对误差 (%)'],measurement.comparisons.map(record=>[
        record.model,record.time_star,record.q_out_star,record.reference_q_out_star,record.relative_q_error_pct
      ]))}};
  }
  if(id==='29') {
    let run;
    const body=await module[key]({...ctx,options,solverWorkbench:true,onForwardDetails:data=>{run=data;}});
    const jobs=ctx.data.jobs.filter(job=>job.model_id===ctx.model?.id&&job.operation==='simulate');
    const active=jobs.find(job=>['queued','running','validating','cancel_requested'].includes(job.status));
    const job=jobs.find(job=>job.id===run?.job_id);
    const inspect=(id)=>btn('查看计算任务',()=>ctx.next('v3/44',{job:id}));
    const forward=forwardPlanControl(ctx);
    const noRun=()=>empty('当前版本尚无可浏览的正演诊断');
    const failures=jobs.filter(job=>job.status==='failed');
    return {body,side:stack(forward.control,forward.plan?forwardPlanSummary(ctx,forward.plan):records(ctx),kv([['当前计算任务',active?.id??run?.job_id],['实际状态',stateLabels[active?.status??job?.status]??null],
      ['已发布正演时间步',run?.step_count],['已登记失败任务',failures.length]])),actions:[forwardPlanSubmit(ctx,forward.plan),active||run?.job_id?inspect(active?.id??run?.job_id):null],
      resultTabs:{'迭代日志':()=>run?table(['起始 (d)','步长 (d)','接受状态','牛顿迭代记录'],
        run.attempts.map(step=>[step.start_day,step.dt,step.accepted,step.newton])):noRun(),
        '守恒误差':()=>run?table(['时间 (d)','步长 (d)','局部残差','组分相对守恒误差'],run.steps.map(step=>[
          step.day,step.dt,step.residual,step.relative_balance
        ])):noRun(),'失败记录':()=>table(['来源任务','阶段','错误'],failures.map(j=>[
          btn(j.id,()=>ctx.next('v3/44',{job:j.id}),{kind:'mini'}),j.phase,j.error
        ]),{message:'当前选定模型无登记的失败任务'})}};
  }
  if(id==='44') {
    const logs=div('v3-job-events',text('选择任务读取运行日志。'));
    const error=div('v3-job-error',text('选择任务查看错误详情。'));
    let currentJob;
    const snapshot=async()=>{
      const task=currentJob;
      if(!task)return empty('未选中任务');
      const binding=task.request?.reviewed_config;
      const record=task.engine_id==='seismic_nodsim.s03_forward'&&binding
        ? await ctx.get(`/projects/${encodeURIComponent(ctx.project.id)}/v2-configs/${encodeURIComponent(binding.id)}`) : null;
      if(record&&record.config_hash!==binding.sha256)throw Error('已登记的配置摘要与任务不一致。');
      return stack(kv([['任务',task.id],['模型',task.model_id],['引擎',task.engine_id],['输入 SHA-256',task.request_hash],
        ['正演方案',record?.simulation_plan?.id],['方案 SHA-256',record?.simulation_plan?.sha256]]),
        task.request ? details('原始请求',el('pre',{class:'jsonbox'},JSON.stringify(task.request,null,2))) : null);
    };
    let refreshSnapshot;
    const updateJob=(job,events=[])=>{
      const changed=currentJob?.id!==job?.id;
      currentJob=job;
      if(changed)refreshSnapshot?.();
      if(!job) {
        logs.replaceChildren(text('未选中任务。'));
        error.replaceChildren(text('未选中任务。'));
        return;
      }
      logs.replaceChildren(kv([['任务',job.id],['状态',stateLabels[job.status]??job.status]]),
        table(['序号','阶段','消息'],events.slice(-100).map(event=>[event.seq,event.kind??event.phase,event.message]),{message:'该任务暂无运行日志'}));
      error.replaceChildren(job.error ? note(fmt(job.error.message??job.error),'warn') : text('该任务没有登记错误。'),
        kv([['任务',job.id],['状态',stateLabels[job.status]??job.status],['阶段',job.phase],['错误代码',job.error?.code]]));
    };
    return {body:await module[key]({...ctx,key,options,onJobDetails:updateJob}),resultTabs:{'运行日志':logs,'错误详情':error,'配置快照':snapshot},bindResults:refresh=>{refreshSnapshot=()=>refresh('配置快照');}};
  }
  const view=await module[key]({...ctx,key,options});
  return {body:view};
}

async function networkCompare(ctx) {
  const base=ctx.model;
  if(!base?.scientific_type)return {body:empty('请选择已登记的建网版本')};
  const compatible=ctx.data.models.filter(model=>model.scientific_type&&model.scope_id===base.scope_id
    &&model.dataset===base.dataset&&model.coordinate_domain===base.coordinate_domain
    &&model.coordinate_status===base.coordinate_status);
  const choices=compatible.filter(model=>model.id!==base.id);
  if(!choices.length)return {body:empty('当前研究区只有一个可比较的科学网络版本','保存新的建网结果或参数子版本后，可在这里并排比较。'),results:modelTable(ctx)};
  const other=choices.find(model=>model.id===ctx.options.other)??choices[0];
  const [a,b]=await Promise.all([modelData(ctx),modelData({...ctx,model:other})]);
  const comparison=compareModelParameters(ctx,a,b,['基准','对照']);
  function statistics(result) {
    const nodes=Object.values(result.objects).filter(item=>Number.isSafeInteger(item.id));
    const recorded=nodes.filter(item=>Number.isFinite(item.pv));
    const total=recorded.length===nodes.length&&nodes.length?recorded.reduce((sum,node)=>sum+node.pv,0):null;
    const {counts}=result.scene;
    return [result.model.id,counts.nodes,counts.flow,counts.exchange,counts.wells,recorded.length,total];
  }
  async function sourceLog(model) {
    const id=model.source_job_id;
    if(!id)return empty('未登记模型建成任务',model.id);
    const endpoint=`/jobs/${encodeURIComponent(id)}`;
    const task=await ctx.get(endpoint,{project_id:ctx.project.id});
    if(task.project_id!==ctx.project.id)throw Error('模型来源任务所属项目不一致。');
    const events=await ctx.get(`${endpoint}/events`,{project_id:ctx.project.id});
    return stack(kv([['模型',model.id],['建成任务',task.id],['算法',task.engine_id],['请求摘要',task.request_hash],
      ['设置',Object.keys(task.request?.config??{}).join('、')]]),
      btn('打开来源任务',()=>ctx.next('v3/44',{job:task.id})),
      table(['序号','阶段','消息'],events.items.map(event=>[event.seq,event.kind,event.message]),{message:'该任务暂无运行日志'}));
  }
  const controls=stack(
    field('基准版本',select(compatible.map(model=>[model.id,model.name]),base.id,id=>ctx.selectModel(id),'基准版本')),
    field('对照版本',select(choices.map(model=>[model.id,model.name]),other.id,id=>ctx.update({other:id}),'对照版本')),
    comparison.controls);
  const logs=async()=>{
    const [left,right]=await Promise.all([sourceLog(base),sourceLog(other)]);
    return stack(details('基准建成记录',left,true),details('对照建成记录',right,true));
  };
  return {body:comparison.body,side:controls,actions:[comparison.exportControl],resultTabs:{'对比统计':()=>stack(comparison.summary(),
    table(['版本','节点','流动','交换','井','已登记 PV 节点','孔隙体积 (m³)'],[a,b].map(statistics))),
    '差异对象':comparison.resultRows,'运行日志':logs}};
}


async function build(ctx, route, runtime) {
  const id=route.id;
  if(id==='01')return projects(ctx,runtime);
  if(!ctx)return {body:empty('请选择项目','打开现有油藏项目或创建空白项目。'),actions:[routeLink('01','打开项目选择中心')]};
  if(['49','50','51','52','53','54'].includes(id)) {
    const {pathWorkbench}=await import('./v4-path-workbench.js');
    return pathWorkbench(ctx,id);
  }
  if(id==='45') {
    const {artifactLibrary}=await import('./v3-artifact-library.js');
    return artifactLibrary(ctx);
  }
  if(id==='46')return settings(ctx);
  if(['03','04','09'].includes(id))return seismic(ctx,id);
  if(id==='20') {
    const {structurePartitions}=await import('./v3-partitions.js');
    return appendPlannedControls(await structurePartitions(ctx),route);
  }
  if(id==='21')return equivalence(ctx,id);
  if(id==='10') {
    const {builderPanel}=await import('./ui-s03.js');
    const {importButton}=await import('./ui-rc.js');
    const configuration=builderPanel(ctx);
    const source=ctx.data.models.find(model=>model.id===`${ctx.project.id}-static`);
    const switchSource=source&&source.id!==ctx.model?.id
      ? btn('切换至原始索引模型',()=>ctx.selectModel(source.id)) : null;
    if(ctx.model?.scientific_type) {
      const current=await geometry(ctx,id);
      current.side=stack(configuration,switchSource,current.side);
      return current;
    }
    return {body:configuration ?? empty('从原始资料建立储渗网络','导入可用的 SEG-Y 属性、井轨迹和完井资料。'),
      side:stack(records(ctx),switchSource),actions:[importButton(ctx)],
      resultTabs:{'运行日志':taskTable(ctx)}};
  }
  if(['05','11'].includes(id)) {
    const {wellWorkbench}=await import('./v3-well-workbench.js');
    return (await wellWorkbench(ctx,id))??geometry(ctx,'11');
  }
  if(['12','13','14'].includes(id))return appendPlannedControls(await geometry(ctx,id),route);
  if(geometryIds.has(id))return geometry(ctx,id);
  if(id==='26') {
    const {planPropertyScene}=await import('./v3-plan-property.js');
    return planPropertyScene(ctx,()=>fieldAssets(ctx,ctx.options.propertyRole??'pvt','流体物性',id));
  }
  if(id==='06')return fieldAssets(ctx,ctx.options.propertyRole??'pvt','流体物性',id);
  if(id==='28') {
    const {publishedSchedule}=await import('./v3-schedule.js');
    const view=await publishedSchedule(ctx);
    if(view)return view;
  }
  if(id==='07') {
    const {productionDynamics}=await import('./v3-production-dynamics.js');
    return productionDynamics(ctx);
  }
  if(id==='28')return fieldAssets(ctx,'engineering_control_trace','井史制度',id);
  if(id==='27') {
    const {initialScene}=await import('./v3-initial-plan.js');
    return initialScene(ctx);
  }
  if(['30','31','48'].includes(id))return dynamicFields(ctx,id);
  if(['32','33','34','35'].includes(id)) {const {historyScene}=await import('./v3-history.js');return historyScene(ctx,id);}
  if(id==='24')return modelVersions(ctx);
  if(id==='25') {
    const {configurationButton}=await import('./ui-s03.js');
    const model=ctx.model;
    const forward=forwardPlanControl(ctx);
    const canSave=model?.source_job_id&&model.data_kind!=='field'&&!model.engineering_forward;
    const config=canSave?configurationButton(ctx,'forward',{savePlan:true}):null;
    const derive=canSave&&forward.plan?configurationButton(ctx,'forward',{savePlan:true,parent:forward.plan}):null;
    const jobs=ctx.data.jobs.filter(item=>item.operation==='simulate'&&item.model_id===model?.id);
    const summary=()=>forward.plan?forwardPlanSummary(ctx,forward.plan):kv([['计算模型',model?.id],['上游模型',model?.parent_id],['参数状态',model?.parameter_status],
      ['坐标约定',model?.coordinate_status],['配置版本',model?.configuration_id],['求解器',model?.engineering_forward?'三相工程黑油':'按已登记计算配置选择']]);
    const review=async()=>{
      if(!model)return empty('尚未选择计算模型');
      if(forward.plan)return forwardPlanPreflight(ctx,forward.plan);
      if(model.scientific_type!=='s04_field_prior')return stack(summary(),text('通用黑油的物性、初态、制度和数值参数由实际任务配置校验。'));
      const state=await ctx.get(`/models/${encodeURIComponent(model.id)}/gate`,{project_id:ctx.project.id,operation:'simulate'});
      return stack(kv([['模型 ID',model.id],['当前工程计算条件',state.ready?'已登记':'待核验'],['数据域',state.data_kind]]),
        table(['检查项','登记信息'],(state.blockers??[]).map(item=>[item.code,item.reason??item.required_input]),
          {message:'当前工程版本没有额外检查记录'}));
    };
    return {body:stack(panel('当前配置',summary()),panel('模型版本',modelTable(ctx))),side:stack(forward.control,summary()),
      resultTabs:{'配置摘要':summary,'前置检查':review,'版本记录':()=>stack(table(['方案名称','版本','父版本','输入摘要'],forward.plans.map(item=>[
        btn(item.name,()=>ctx.update({forwardPlanId:item.id}),{kind:'mini'}),item.revision,item.parent_id,item.plan_sha256
      ])),table(['计算任务','引擎','配置摘要','状态'],jobs.map(item=>[
        btn(item.id,()=>ctx.next('v3/44',{job:item.id}),{kind:'mini'}),item.engine_id,item.request_hash,stateLabels[item.status]??item.status
      ]),{message:'当前模型尚无正演任务配置'}))},
      actions:[config,derive,forward.plan?btn('检查方案初态',()=>ctx.next('v3/27',{forwardPlanId:forward.plan.id})):null,forward.plan?btn('使用此方案计算',()=>ctx.next('v3/29',{forwardPlanId:forward.plan.id})):null,forward.plan?btn('查看物性',()=>ctx.next('v3/26',{forwardPlanId:forward.plan.id})):routeLink('26','查看物性'),routeLink('28','查看注采制度'),routeLink('29','进入模拟计算')]};
  }
  if(id==='42')return comparison(ctx);
  if(id==='43')return research(ctx);
  if(id==='18')return networkCompare(ctx);
  if(id==='08'||id==='19') {
    const {attributeQuality,topologyQuality}=await import('./v3-quality.js');
    if(id==='19')return topologyQuality(ctx);
    const switchAssets=btn(ctx.options.qcAssets?'查看地震质控':'查看登记资产',()=>ctx.update({qcAssets:!ctx.options.qcAssets}));
    const view=ctx.options.qcAssets?await legacyPage(ctx,id,legacy[id]):await attributeQuality(ctx);
    if(view)return {...view,actions:[switchAssets,...(view.actions??[])]};
    return legacyPage(ctx,id,legacy[id]);
  }
  if(diagnostic[id]) {
    const fallback=reserved(ctx,route,diagnostic[id]);
    if(id==='36'||id==='38') {
      const {publishedDiagnosticView}=await import('./v4-diagnostic-view.js');
      return publishedDiagnosticView(ctx,id,fallback,diagnostic[id].needs,()=>geometry(ctx,'02'));
    }
    if(id==='40') {
      const {publishedOilInventory}=await import('./v3-oil-inventory.js');
      return publishedOilInventory(ctx,fallback);
    }
    if(id==='37') {
      const {publishedDiagnostics}=await import('./v3-history-diagnostics.js');
      return publishedDiagnostics(ctx,fallback);
    }
    return fallback;
  }
  if(legacy[id])return legacyPage(ctx,id,legacy[id]);
  throw Error('场景未绑定');
}

export async function renderScenario(route,ctx,runtime) {
  let content;
  try {content=await build(ctx,route,runtime);}
  catch(error) {
    if(ctx?.signal.aborted) throw error;
    const outcome=failureState(error);
    content={body:empty(outcome.title,why(error)),state:outcome.state,status:outcome.status,
      actions:[btn('重试读取',()=>ctx?.reload())]};
  }
  const right=el('aside',{class:'v3-inspector','aria-label':'场景操作面板','id':'v3-inspector'},
    el('details',{class:'v3-inspector-content',open:true},el('summary',{},'工作区设置'),
      div('v3-inspector-scroll',content.side ?? records(ctx))),
    div('v3-actions',content.actions??[]));
  const resize=el('button',{class:'v3-resize-inspector',type:'button','aria-label':'调整右侧面板宽度',title:'拖动或按左右方向键调整宽度'});
  right.prepend(resize);
  const state=content.state??workState(content.body,content.status);
  const workspace=el('div',{class:'v3-work-area','data-v3-state':state},content.body);
  const layout=div('v3-layout',el('section',{class:'v3-main','aria-label':route.title+'主区'},
    workspace,resultDock(route,ctx,content.results,content.resultTabs,content.bindResults)),right);
  let width=Number(localStorage.getItem('nodsim.v3.inspector')) || 284;
  function setWidth(value) {
    width=Math.max(230, Math.min(360,value));
    layout.style.setProperty('--v3-inspector-width',`${width}px`);
    localStorage.setItem('nodsim.v3.inspector',String(width));
  }
  setWidth(width);
  let drag;
  resize.onpointerdown=e=>{drag={x:e.clientX,width:right.getBoundingClientRect().width};resize.setPointerCapture(e.pointerId);};
  resize.onpointermove=e=>{if(drag)setWidth(drag.width+drag.x-e.clientX);};
  resize.onlostpointercapture=()=>{drag=undefined;};
  resize.onkeydown=e=>{if(e.key==='ArrowLeft'||e.key==='ArrowRight'){e.preventDefault();setWidth(width+(e.key==='ArrowLeft'?10:-10));}};
  return div('v3-frame',pageTabs(route),layout,
    div('v3-data-status',content.status?badge(content.status,['planned','stale','failed'].includes(state)?'warn':'info'):null,
      ctx?.model?.coordinate_status?text(`坐标状态 ${ctx.model.coordinate_status}`):null));
}
