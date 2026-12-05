import { engineeringContactSource, geometryTabs, readRegistered } from './v3-results.js';
import { btn, details, div, el, empty, exportCSV, exportJSON, field, fmt, kv, row, select, stack, table, text, why } from './ui-core.js';
import { downloadLink, fill, input, modal, resolvedModel } from './ui-workspace.js';
import { mountViewer } from './ui-viewer-bridge.js';
import { chart, sliceFigure } from './ui-plots.js';
import { tokens } from './v3-tokens.js';
import { chartSemantic } from './v3-theme.js';
import { consistentFieldFrames, validNodeSeriesRows, validWellSeries } from './v4-dynamic-data.js';

const fields = [['pressure','压力'],['water','含水饱和度'],['oil','含油饱和度'],['gas','含气饱和度']];
const sceneKinds = {'11':['W · 井','track','completion'],'12':['C'],'13':['F'],'14':['Mv','M','M_v','M_matrix'],'15':['flow','W · 井'],'16':['exchange','W · 井']};
const fieldColors = {pressure:'pressure',water:'Sw',oil:'So',gas:'Sg'};
const phaseFields=fields.slice(1);
const missingColor='#A8B5BF';
const hex = value => [1,3,5].map(i=>parseInt(value.slice(i,i+2),16)/255);

export function paint(scene, objects, fieldName) {
  const categorical = {...tokens.objects, Mv:tokens.objects.M, track:tokens.objects.W, 'W · 井':tokens.objects.W};
  const palette = fieldName && tokens.continuous[fieldColors[fieldName]];
  if (palette && scene.legend) scene.legend.stops = palette;
  for (const layer of scene.layers) {
    const constant = categorical[layer.name];
    if (!constant) continue;
    if (palette && ['C','F','Mv','M'].includes(layer.name)) {
      const color = id => {
        const value = objects[id]?.[fieldName];
        if (!Number.isFinite(value)) return hex(missingColor);
        const {min,max}=scene.legend;
        const t=Math.max(0,Math.min(1,(value-min)/(max-min||1)))*(palette.length-1);
        const i=Math.min(palette.length-2,Math.floor(t));
        const high=hex(palette[i+1]);
        return hex(palette[i]).map((v,j)=>v+(high[j]-v)*(t-i));
      };
      if (layer.xyz && Array.isArray(layer.ids)) layer.colors=layer.ids.flatMap(color);
    } else {
      layer.color=constant;
      if(Array.isArray(layer.colors)) delete layer.colors;
    }
  }
  return scene;
}

export async function modelData(ctx,id=ctx.model.id) {
  const data=await ctx.get(`/models/${encodeURIComponent(id)}/scientific`,{project_id:ctx.project.id});
  if(data.model?.id!==id||data.model?.project_id!==ctx.project.id||data.scene?.model!==id)
    throw Error('科学网络返回的项目或模型版本与请求不一致。');
  return data;
}
const emptyModel = () => empty('当前版本没有已登记的科学网络','请从地震约束建模页生成模型，或在顶部切换版本。','model');

export function viewerGroup(ctx, panels, tools={}) {
  const viewerSlots = panels.map(({name}) => {
    const host=div('v3-scene-host');
    return {host, element:div('v3-scene-cell',panels.length>1 ? el('h3',{},name) : null,host)};
  });
  const grid=div(`v3-scene-grid v3-scene-${panels.length}`,viewerSlots.map(item=>item.element));
  const body=div('v3-viewer-group',grid);
  const measurement=text('');
  measurement.setAttribute('role','status');
  let measure=null;
  const selectMeasure=btn('测量',()=>{
    measure=measure?null:[];
    selectMeasure.setAttribute('aria-pressed',String(Boolean(measure)));
    measurement.textContent=measure?'依次拾取两个位置。':'';
  });
  selectMeasure.setAttribute('aria-pressed','false');
  const plane=btn('任意剖切',()=>{
    const viewer=viewers.find(Boolean);
    if(!viewer)return;
    const state=viewer.getState();
    const vector=state.plane?.normal ?? [1,1,1];
    const center=state.plane?.point ?? state.camera.target;
    const normals=vector.map(value=>input(value,'number',{step:'any',required:true}));
    const points=center.map(value=>input(value,'number',{step:'any',required:true}));
    modal('设置任意剖切面',stack(text('在当前显示坐标中输入法向量与平面上的一点，保留法向量反向一侧。'),
      row(...normals.map((control,i)=>field(`法向 ${['X','Y','Z'][i]}`,control))),
      row(...points.map((control,i)=>field(`平面点 ${['X','Y','Z'][i]}`,control)))), '应用剖切',()=>{
        const value={normal:normals.map(control=>Number(control.value)),point:points.map(control=>Number(control.value))};
        const length=Math.hypot(...value.normal);
        if(!Number.isFinite(length)||length===0||!value.point.every(Number.isFinite)) {
          throw Error('请输入有限的剖切点坐标和非零法向量。');
        }
        viewers.forEach(viewer=>viewer?.setState({plane:value}));
      });
  });
  const clear=btn('清除斜切',()=>viewers.forEach(viewer=>viewer?.setState({plane:null})));
  const full=btn('全屏',async()=>{
    try { if(document.fullscreenElement===body) await document.exitFullscreen(); else await body.requestFullscreen(); }
    catch(error) {ctx.notify(why(error),true);}
  });
  function spatialBinding(scene) {
    if(!scene)return null;
    return {model:scene.model??null,source:scene.source??null,domain:scene.domain??null,
      roi:scene.roi??null,zMode:scene.zMode??null,axes:scene.axes??null};
  }
  const context=()=>({project:ctx.project.id,model:ctx.model?.id??null,scene:ctx.key,
    panels:children.map(panel=>spatialBinding(panel.scene))});
  function saveState() {
    if(viewers.length)exportJSON('NODSIM-视角',{context:context(),viewers:viewers.map(viewer=>viewer?.getState()??null)});
  }
  const save=btn('保存视角',saveState);
  const file=input('','file',{accept:'.json,application/json',hidden:true,'aria-label':'载入已保存的视角'});
  file.onchange=async()=>{
    const selected=file.files[0];
    if(!selected)return;
    try {
      if(selected.size>2*1024*1024)throw Error('视角文件过大');
      const record=JSON.parse(await selected.text());
      const current=context();
      if(!['project','model','scene'].every(key=>(record.context?.[key]??null)===current[key])||record.viewers?.length!==viewers.length)
        throw Error('视角文件与当前项目、版本或视图数不匹配');
      if(record.context.panels && JSON.stringify(record.context.panels)!==JSON.stringify(current.panels))
        throw Error('视角文件与当前空间来源不匹配');
      record.viewers.forEach((value,i)=>{if(viewers[i]&&value)viewers[i].setState(value);});
    } catch(error) {ctx.notify(why(error),true);}
    finally {file.value='';}
  };
  body.prepend(row(full,selectMeasure,plane,clear,save,btn('打开视角',()=>file.click()),file,measurement));
  const viewers=[];
  let children=panels;
  let synchronizing=false;
  let observer;
  const unlink=()=>{observer?.disconnect();viewers.splice(0).forEach(viewer=>viewer?.destroy());};
  const background = tools.background ?? localStorage.getItem('nodsim.v3.background') ?? '浅灰蓝';
  grid.dataset.background=background;
  const preset = () => ctx.options.inputPreset ?? localStorage.getItem('nodsim.v3.mouse') ?? 'engineering';
  const backgroundColor = {'浅灰蓝':'default','纯白':'white','深色':'dark'}[background] ?? 'default';
  function showContext(event, pick) {
    body.querySelector('.v3-context-menu')?.remove();
    const close = () => menu.remove();
    const menu=div('v3-context-menu',btn('查询此处对象',()=>{pick();close();}),
      btn('保存视角',()=>{saveState();close();}), btn('关闭',close));
    menu.style.left=`${Math.max(4,Math.min(event.clientX,window.innerWidth-164))}px`;
    menu.style.top=`${Math.max(4,Math.min(event.clientY,window.innerHeight-135))}px`;
    body.append(menu);
    menu.querySelector('button').focus();
  }
  observer=new ResizeObserver(()=>{
    if (!body.isConnected || ctx.signal.aborted || viewers.length) return;
    observer.disconnect();
    for (const [i,p] of children.entries()) {
      if(!p.scene) {
        viewerSlots[i].host.replaceChildren(empty(p.missing??'该变量缺失'));
        viewers.push(null);
        continue;
      }
      const v=mountViewer(viewerSlots[i].host,p.scene,{state:tools.state,background:hex(tokens.backgrounds[backgroundColor]),inputPreset:preset,
        reuseGeometry:tools.reuseGeometry,
        onContext:showContext,
        onBoxSelect:hits=>tools.boxSelect?.(hits,children[i]),
        onTogglePick:tools.togglePick ? hit=>measure ? false : tools.togglePick(hit,children[i]) : undefined,
        onPick:hit=>{
          if(measure) {
            if(measure.length>=2) measure=[];
            const current=children[i].scene;
            const previous=measure[0];
            if(previous&&previous.panel!==i) {
              const coordinatesMatch=tools.sync&&previous.domain===current.domain&&previous.roi===current.roi
                &&previous.zMode===current.zMode&&JSON.stringify(previous.axes)===JSON.stringify(current.axes);
              if(!coordinatesMatch)measure=[];
            }
            measure.push({position:hit.position,domain:current.domain,roi:current.roi,zMode:current.zMode,axes:current.axes,panel:i});
            if(measure.length===1) measurement.textContent='已选起点，请拾取终点。';
            else {
              const delta=measure[0].position.map((value,j)=>value-measure[1].position[j]);
              measurement.textContent=current.domain==='native_index' ? `索引距离 ${fmt(Math.hypot(...delta))}` :
                `坐标差 ${delta.map(value=>fmt(Math.abs(value))).join(' / ')} · 工程距离需核定空间基准`;
            }
          }
          tools.pick?.(hit,children[i]);
        },
        onChange:state=>{
          tools.change?.(state);
          if(synchronizing||viewers.length<2||(!tools.sync&&!tools.syncLayers))return;
          synchronizing=true;
          const linked={};
          if(tools.sync)linked.camera=state.camera;
          if(tools.syncLayers)linked.layers=state.layers;
          if(tools.sync&&tools.syncClip){linked.clip=state.clip;linked.plane=state.plane;}
          try { for (const [j,other] of viewers.entries()) if (j!==i) other?.setState(linked); }
          finally {synchronizing=false;}
        }});
      viewers.push(v);
    }
    tools.ready?.();
  });
  observer.observe(grid);
  ctx.onDispose(unlink);
  return {body,viewers,update(next) {
    const previous=children;
    children=next;
    next.forEach((panel,index)=>{
      const viewer=viewers[index];
      if(!viewer||!panel.scene||panel.scene===previous[index]?.scene)return;
      const state=tools.keepViewOnUpdate?viewer.getState():null;
      viewer.setScene(panel.scene);
      if(state)viewer.setState(state);
    });
  }};
}

function summarizeObject(record) {
  return kv(Object.entries(record).filter(([,v])=>v==null||['number','string','boolean'].includes(typeof v)).slice(0,22));
}

export async function geometry(ctx, id) {
  const connectionScene = ['15','16'].includes(id);
  const canTraceConnection = connectionScene && ctx.catalog?.rois?.length;
  const archivedConnection = canTraceConnection ? btn('查看归档连接证据',()=>ctx.update({connectionEvidence:true})) : null;
  if(canTraceConnection && ctx.options.connectionEvidence) return connectionEvidence(ctx,id);
  if(id==='47'&&ctx.options.completionId) {
    const {nativeCompletionEvidence}=await import('./v3-well-workbench.js');
    return nativeCompletionEvidence(ctx,ctx.options.completionId);
  }
  if(id==='47' && ctx.catalog?.rois?.length) {
    if(ctx.options.edgeEvidenceKind) return connectionEvidence(ctx,id);
    return evidenceWorkbench(ctx);
  }
  if(id==='02' && ctx.options.channel) {
    const {channelView}=await import('./v3-channel-link.js');
    return channelView(ctx);
  }
  if (['12','13','14'].includes(id) && ctx.options.voxelEvidence) return voxelEvidence(ctx,id);
  if (!ctx.model?.scientific_type) {
    if(id==='17' && ctx.model?.data_kind==='real_index') {
      const module=await import('./ui-spatial.js');
      const namespace=ctx.model.edit_namespace || ctx.options.namespace || resolvedModel(ctx);
      const modelId=ctx.model.id;
      const read=(resource,params={})=>ctx.science(resource,{model:namespace,model_version_id:modelId,...params});
      const objects=async()=>{
        const page=await read('nodes',{limit:50});
        return stack(text(`显示前 ${fmt(page.items.length)} / ${fmt(page.total)} 个节点`),
          table(['节点编号','类型','原生索引','体素数'],page.items.map(node=>[
            node.id,node.kind,[node.il,node.xl,node.k],node.voxel_count,
          ])));
      };
      const history=async()=>{
        const data=await ctx.get(`/models/${encodeURIComponent(modelId)}/edit-history`,{project_id:ctx.project.id,namespace});
        return table(['父模型','子模型','操作者','提交时间','操作数'],data.items.map(entry=>[
          entry.parent_model_id,entry.child_model_id,entry.actor,entry.created_at,entry.operations.length,
        ]),{message:'当前模型没有已提交的编辑记录'});
      };
      const topology=async()=>{
        const data=await read('model');
        const counts=data.counts;
        return kv([['模型',data.id],['原生归档',namespace],['坐标域',data.domain??'native_index'],
          ['节点',counts.nodes],['连接',counts.edges],['实际启用连接',counts.active_edges],
          ['已归属体素',counts.assigned],['未归属体素',counts.unassigned],['来源',data.source]]);
      };
      return {body:await module.model({...ctx,key:'model'}),
        resultTabs:{'对象列表':objects,'编辑记录':history,'拓扑检查':topology}};
    }
    return {body:emptyModel(),actions:archivedConnection ? [archivedConnection] : []};
  }
  const payload=await modelData(ctx);
  if(id==='22') {
    const {parameterWorkbench}=await import('./v3-parameter-view.js');
    return parameterWorkbench(ctx,payload);
  }
  const selected=sceneKinds[id];
  if (selected) payload.scene.layers=payload.scene.layers.filter(layer=>selected.includes(layer.name));
  const records=payload.objects;
  const bodyId=ctx.model.id;
  const info=div('v3-object',text('选择井、节点或连接以检查原始记录。'));
  const selectedDetail=div('v3-object',text('尚未选择对象。'));
  const layerIds=new Set(payload.scene.layers.flatMap(layer=>(layer.ids||[]).map(String)));
  const choices=Object.entries(records).filter(([id])=>layerIds.has(id));
  let serial=0;
  const pick=async key=>{
    if (!key || !layerIds.has(key)) return;
    ctx.options.object=key;
    object.value=key;
    const token=++serial;
    try {
      const result=await ctx.get(`/models/${encodeURIComponent(bodyId)}/scientific`,{project_id:ctx.project.id,id:key});
      if (!ctx.signal.aborted && token===serial) {
        const ownership = result.object.source_ownership;
        const sourceFile = ctx.model.scientific_type === 's04_field_prior' && ownership && ctx.model.artifact_bindings?.source_mapping;
        info.replaceChildren(stack(summarizeObject(result.object),
          ownership ? kv([['源几何片块',ownership.geometry_patches],['原始体素',ownership.source_voxels],
            ['源片块编号示例',ownership.examples]]) : null,
          sourceFile ? downloadLink(ctx,'下载节点源归属表',`/models/${encodeURIComponent(bodyId)}/field-files/source_mapping`,
            {project_id:ctx.project.id},sourceFile.relative_path) : null,
          details('体素归属与原始字段',el('pre',{class:'jsonbox'},JSON.stringify(result.object,null,2)))));
        const source = connectionScene && ctx.model.scientific_type === 's04_field_prior' && result.object.type
          ? engineeringContactSource(ctx, key) : null;
        const pathTarget = connectionScene && result.object.type ? {kind:'edge',id:key} :
          ['12','13','14'].includes(id)&&Number.isInteger(result.object.id) ? {kind:'node',id:result.object.id} : null;
        const nativePaths = pathTarget && ctx.model.scientific_type==='s04_field_prior' ?
          btn('查看关联的登记路径',()=>ctx.next('v4/54',{pathEvidenceTarget:pathTarget,pathFilter:null,pathWell:null})) : null;
        selectedDetail.replaceChildren(stack(
          kv([['选中对象',key],['模型',result.model_id],['坐标域',result.coordinate_domain]]), summarizeObject(result.object), source, nativePaths,
        ));
      }
    } catch (e) {if (!ctx.signal.aborted && token===serial) info.replaceChildren(text(why(e)));}
  };
  const object=select([['','选择对象'],...choices.map(([key,value])=>[key,value.well ? `${key} · ${value.well}`:key])], ctx.options.object, pick,'井与计算对象');
  const view=viewerGroup(ctx,[{scene:paint(payload.scene,records)}],{background:ctx.options.background,pick:hit=>pick(String(hit.id)),state:ctx.state(`v3-${id}-camera`),
    change:s=>ctx.saveState(`v3-${id}-camera`,s)});
  if(layerIds.has(ctx.options.object))void pick(ctx.options.object);
  const actions=archivedConnection ? [archivedConnection] : [];
  if (['12','13','14'].includes(id) && ctx.catalog?.rois?.length) {
    actions.push(btn('查看解释体素',()=>ctx.update({voxelEvidence:true})));
  }
  if (id==='02') actions.push(btn('进入建模',()=>ctx.go('v3/09'),{kind:'primary'}));
  if (id==='17') {
    const {editControl}=await import('./ui-s03.js');
    const edit=ctx.model.scientific_type==='s04_field_prior' ? null : editControl(ctx,payload,()=>object.value);
    if(edit) actions.push(edit);
    else actions.push(text('此工程先验版本的成果已固定。可在具备编辑能力的模型版本上保存子版。'));
  }
  if (id==='10') {
    const {importButton}=await import('./ui-rc.js');
    actions.push(importButton(ctx));
  }
  return {body:payload.scene.layers.some(layer=>layer.ids?.length) ? view.body : empty('所选模型未登记此类对象','可检查输入资料与模型来源。'),
    side:stack(id==='02' ? row(btn('地震属性和剖面',()=>ctx.go('v3/03')),btn('等效对照',()=>ctx.go('v3/21')),
      btn('查看井间通道',()=>ctx.update({channel:true}))) : null, field('背景',select(['浅灰蓝','纯白','深色'],ctx.options.background ?? localStorage.getItem('nodsim.v3.background') ?? '浅灰蓝',v=>ctx.update({background:v}),'三维背景')),
      field('鼠标方案',select([['engineering','工程'],['web','Web']],ctx.options.inputPreset ?? localStorage.getItem('nodsim.v3.mouse') ?? 'engineering',v=>ctx.update({inputPreset:v}),'鼠标方案')),
      field('对象查询',object),info), actions,
    resultTabs:geometryTabs(id,ctx,choices,pick,selectedDetail,records),
    results:table(['节点','井','完井','坐标状态'],[[ctx.model.counts?.nodes,ctx.model.counts?.wells,ctx.model.counts?.completions,ctx.model.coordinate_status]])};
}

async function connectionEvidence(ctx,sceneId) {
  const evidenceMode=sceneId==='47';
  const kind=evidenceMode?ctx.options.edgeEvidenceKind:sceneId==='15'?'flow':'exchange';
  const example=ctx.catalog.examples?.contacts?.[kind];
  const archives=ctx.catalog.models.filter(model=>ctx.catalog.rois.includes(model.roi)&&model.block===16&&model.counts[kind]>0);
  const archive=archives.find(model=>model.id===ctx.options.connectionArchive)
    ?? archives.find(model=>model.id===example?.model) ?? archives[0];
  const back=evidenceMode ? btn('返回节点证据',()=>ctx.update({edgeEvidenceKind:null,connectionArchive:null,connectionEdge:null})) :
    btn('返回当前模型连接',()=>ctx.update({connectionEvidence:false}));
  if(!archive)return {body:empty('当前项目没有登记此类原生索引连接'),actions:[back]};
  const read=(resource,params)=>ctx.science(resource,{...params,model:archive.id,model_version_id:null});
  const edges=await read('edges',{kind,limit:80});
  const edgeId=ctx.options.connectionEdge ?? (archive.id===example?.model?example.edge:edges.items[0]?.id);
  const sourceControls=field('归档网络',select(archives.map(model=>[model.id,model.id]),archive.id,
    value=>ctx.update({connectionArchive:value,connectionEdge:null}),'归档网络'));
  if(!edgeId)return {body:empty('所选归档版本没有此类连接'),side:sourceControls,actions:[back]};
  const entry=input(edgeId,'text',{'aria-label':'归档连接编号',placeholder:`${kind}:1`});
  const resolveEntry=btn('查询连接',()=>{
    const value=entry.value.trim();
    if(!new RegExp(`^${kind}:[1-9]\\d*$`).test(value)) {
      ctx.notify(`请输入 ${kind}:序号。`,true);
      return;
    }
    ctx.update({connectionEdge:value});
  });
  const [scene,contact]=await Promise.all([
    read('scene',{view:'contacts',kind,edge:edgeId,limit:7200}),
    read('contact',{id:edgeId,limit:80})
  ]).catch(error=>{
    if(ctx.signal.aborted)throw error;
    return [null,{error}];
  });
  const choices=new Map(edges.items.map(edge=>[edge.id,`${edge.id} · ${edge.src} → ${edge.dst}`]));
  if(!choices.has(edgeId)&&scene)choices.set(edgeId,`${edgeId} · ${contact.src} → ${contact.dst}`);
  const edgeControl=field('归档连接',select([...choices],edgeId,value=>ctx.update({connectionEdge:value}),'归档连接'));
  const controls=stack(sourceControls,edgeControl,row(field('连接编号',entry),resolveEntry),
    text('此视图使用归档网络的 IL / XL / k 原生索引。工程模型的传导参数按各自版本查阅。'));
  if(!scene)return {body:empty('连接证据读取失败',why(contact.error)),side:controls,actions:[back],status:'读取失败'};
  const sample=div('v3-contact-face',text('选择共享面读取两侧原始属性。'));
  let selectedFace=null;
  let request=0;
  async function pickFace(faceId) {
    const stamp=++request;
    selectedFace=null;
    sample.replaceChildren(text('正在读取已登记共享面…'));
    try {
      const face=await read('face',{id:faceId});
      if(stamp!==request||ctx.signal.aborted)return;
      if(face.edge!==edgeId||face.src!==contact.src||face.dst!==contact.dst)throw Error('共享面与当前连接记录不一致。');
      selectedFace=face;
      const keys=Array.from(new Set([...Object.keys(face.src_attributes),...Object.keys(face.dst_attributes)]));
      sample.replaceChildren(kv([['共享面 ID',face.id],['端点 A 原生索引',face.src_voxel],['端点 B 原生索引',face.dst_voxel]]),
        table(['原始属性','A 样值','A 来源','B 样值','B 来源'],keys.map(key=>[
          key,face.src_attributes[key]?.value,face.src_attributes[key]?.source,face.dst_attributes[key]?.value,face.dst_attributes[key]?.source
        ])));
      show.viewers[0]?.selectObjects(scene.layers.filter(layer=>layer.kind==='contact_face')
        .map(layer=>[layer.name,[face.id]]));
    } catch(error) {
      if(stamp===request&&!ctx.signal.aborted)sample.replaceChildren(empty('共享面读取失败',why(error)),btn('重试读取',()=>pickFace(faceId)));
    }
  }
  const show=viewerGroup(ctx,[{scene}],{pick:hit=>{
    if(hit.kind==='contact_face')pickFace(String(hit.id));
  }});
  const summary=()=>kv([['归档模型',archive.id],['连接',contact.id],['端点 A',contact.src],['端点 B',contact.dst],
    ['共享面数',contact.total],['原始标签',contact.source],['坐标域','native_index']]);
  const evidence=stack(summary(),evidenceMode?null:sample,
    table(['原始共享面','轴','A 体素','B 体素','查看'],contact.items.map(face=>[
      face.id,face.axis,face.src_voxel,face.dst_voxel,btn('查询共享面',()=>pickFace(face.id),{kind:'mini'})
    ])));
  const edgeTable=()=>table(['连接','端点 A','端点 B','共享面数'],edges.items.map(edge=>[
    btn(edge.id,()=>ctx.update({connectionEdge:edge.id}),{kind:'mini'}),edge.src,edge.dst,edge.face_total
  ]));
  const tabs=evidenceMode ? {'体素归属':evidence,'属性样本':sample,'数据来源':summary} :
    kind==='flow' ? {'连接列表':edgeTable,'路径证据':evidence,'拓扑检查':summary}
    : {'交换边列表':edgeTable,'接触证据':evidence,'参数来源':()=>stack(summary(),text('归档共享面记录使用原生索引。当前版本尚无可直接引用的物理交换系数。'))};
  return {body:show.body,side:stack(controls,summary()),resultTabs:tabs,status:'归档连接 · 原生索引',
    actions:[back,btn('导出连接证据',()=>exportJSON('连接证据',{model:archive.id,contact,face:selectedFace}))]};
}

const axisNames = [['inline','Inline','IL'],['crossline','Crossline','XL'],['horizontal','水平','k']];
export async function seismic(ctx, id) {
  if (!ctx.catalog?.attributes?.length) {
    if (ctx.model?.artifact_bindings?.cache_fracture) {
      const {importedSeismic}=await import('./ui-rc.js');
      return {body:importedSeismic(ctx),status:'导入项目 · 属性缓存'};
    }
    const {importButton}=await import('./ui-rc.js');
    return {body:empty('当前项目没有登记地震属性','从本机导入与井轨迹使用同一基准的地震体。'),actions:[importButton(ctx)]};
  }
  // These attributes are registered on the project catalog, independently of the active simulation result.
  const readAttribute = (resource, params) => ctx.science(resource, {...params, model_version_id:null});
  const available=ctx.catalog.attributes;
  const attr=available.find(v=>v.id===ctx.options.attr) ?? available.find(v=>v.id==='C') ?? available[0];
  const attribute=select(available.map(a=>[a.id,a.name]),attr.id,value=>ctx.update({attr:value,point:null,range:null,roiBounds:null}),'属性体');
  const point=ctx.options.point ?? axisNames.map(([axis])=>attr.fixed[axis]);
  function movePoint(next) {
    if (id==='04' && next.every((value,index)=>value===point[index])) return;
    ctx.update({point:next});
  }
  const bounds=point.map((value,i)=>input(value,'number',{step:1,min:attr.origin[i],max:attr.origin[i]+attr.shape[i]-1,disabled:!attr.arbitrary,required:true}));
  const volumeMode=id==='09' ? 'slices' : (ctx.options.seismicRender ?? 'slices');
  const mode=select([['slices','三维切片'],['volume','体渲染 · 等值面'],['cloud','属性体采样 · 点云']],volumeMode,
    v=>ctx.update({seismicRender:v}),'属性渲染方式');
  if (!attr.arbitrary) for (const id of ['cloud','volume']) mode.querySelector(`[value="${id}"]`).disabled=true;
  const range=ctx.options.range ?? (attr.id==='R' ? [1.88,2] : attr.range);
  const limits=range.map(v=>input(v,'number',{step:'any',required:true}));
  const opacity=input('', 'range', {min:.1,max:1,step:.05,'aria-label':'属性透明度'});
  opacity.value=String(ctx.options.opacity ?? .85);
  opacity.onchange=()=>ctx.update({opacity:Number(opacity.value)});
  const updateRange=btn('应用显示范围',()=>{
    const next=limits.map(control=>Number(control.value));
    if (limits.some(control=>!control.reportValidity())||next[0]>=next[1])return ctx.notify('色标上限须大于下限。',true);
    ctx.update({range:next});
  });
  const exposed=stack(field('属性体',attribute),id==='03'?field('渲染方式',mode):null,field('显示下限',limits[0]),field('显示上限',limits[1]),updateRange,id!=='04'?field('不透明度',opacity):null,...bounds.map((control,i)=>field(id==='04'&&i===2?'样点 k':axisNames[i][1],control)),
    btn('定位剖面',()=>{
      if(bounds.every(control=>control.reportValidity()))movePoint(bounds.map(control=>Number(control.value)));
    },
      {disabled:!attr.arbitrary,title:attr.arbitrary?'按三轴索引定位切片':'该属性当前仅有已登记的固定剖面'}),
    details('坐标与数据来源',kv([['注册文件',attr.source],['原生尺寸',attr.shape],['坐标类型','IL / XL / k'],['时深基准','待核实']])));
  const sample=div('v3-point',text('点击切片查看原始样点。'));
  const sampleResult=div('v3-point-result',text('等待拾取剖面样点。'));
  let sampleRequest=0;
  const roiSelection=el('div',{'data-role':'roi-selection','aria-live':'polite'},
    text('在切片上框选，或直接输入 IL / XL / k 范围。'));
  const roiLabels=['IL 下界','IL 上界','XL 下界','XL 上界','k 下界','k 上界'];
  const savedBounds = ctx.scope?.coordinate_domain === 'native_index' ? ctx.scope.bounds?.flat() : null;
  const hasSavedBounds = savedBounds?.length === 6 && savedBounds.every(Number.isInteger);
  const displayedBounds = ctx.options.roiBounds ?? (hasSavedBounds ? savedBounds : null);
  const roiControls=id==='09' ? roiLabels.map((label,i)=>{
    const axis=Math.floor(i/2);
    const min=attr.origin[axis], max=min+attr.shape[axis]-1;
    return input(displayedBounds?.[i] ?? (i%2 ? max : min),'number',
      {min,max,step:1,required:true,'aria-label':`研究区 ${label}`});
  }) : [];
  const roiResult=id==='09' ? div('v3-roi-range') : null;
  const readBounds=()=>[0,2,4].map(i=>[roiControls[i].valueAsNumber,roiControls[i+1].valueAsNumber]);
  let refreshRoiWells=()=>{};
  function updateRoi() {
    ctx.options.roiBounds=roiControls.map(control=>control.value);
    roiResult.replaceChildren(table(['轴','下界','上界'],readBounds().map(([lo,hi],i)=>[
      axisNames[i][2],Number.isFinite(lo)?lo:'未填写',Number.isFinite(hi)?hi:'未填写'
    ])));
    refreshRoiWells();
  }
  function selectRoi(hits) {
    const centers=hits.map(hit=>String(hit.id).split(',').map(Number))
      .filter(coords=>coords.length===3&&coords.every(Number.isSafeInteger));
    if (!centers.length) {
      roiSelection.replaceChildren(text('框内没有可见样点，保留当前输入范围。'));
      return;
    }
    const extents=centers[0].map(value=>[value,value]);
    for (const coords of centers) coords.forEach((value,i)=>{
      extents[i][0]=Math.min(extents[i][0],value);
      extents[i][1]=Math.max(extents[i][1],value);
    });
    extents.flat().forEach((value,i)=>{roiControls[i].value=value;});
    roiSelection.replaceChildren(text(`所选 ${centers.length} 个显示样点的索引范围。请核对未显示区域及目标完井。`));
    updateRoi();
  }
  if(id==='09') {
    for(const control of roiControls) control.addEventListener('input',()=>{
      roiSelection.replaceChildren(text('当前范围来自手动输入。'));
      updateRoi();
    });
    updateRoi();
    if (hasSavedBounds && roiControls.some(control => !control.validity.valid)) {
      roiSelection.replaceChildren(text('登记边界超出当前属性体的原生索引范围。请核对六个边界值。'));
    }
  }
  let selectedPoint=ctx.options.point??(id==='04'?point:null);
  let originalSample;
  let savedSlices;
  function pick(coords, move=false) {
    selectedPoint=coords;
    if(move && attr.arbitrary) {movePoint(coords);return;}
    const request=++sampleRequest;
    fill(ctx,sample,async()=>{
      try {
        const p=await readAttribute('point',{attr:attr.id,il:coords[0],xl:coords[1],k:coords[2]});
        const values=[['原生坐标',coords],['原始样值',p.value],['来源',p.source],['单位',p.attribute_unit ?? '未核定'],
          ['质控',p.qc==='suspect_negative'?'疑似负值':p.qc]];
        if(!ctx.signal.aborted&&request===sampleRequest) {
          originalSample=p;
          sampleResult.replaceChildren(kv(values));
        }
        return kv(values);
      } catch(error) {
        if(!ctx.signal.aborted&&request===sampleRequest)sampleResult.replaceChildren(empty('原始样点读取失败',why(error)));
        throw error;
      }
    });
  }
  if(selectedPoint)pick(selectedPoint);
  let view;
  if (id==='04') {
    const indices=Object.fromEntries(axisNames.map(([, ,key],j)=>[key,point[j]]));
    const planeAxes=[['k','XL'],['k','IL'],['IL','XL']];
    const parts=await Promise.all(axisNames.map(([axis],i)=>{
      const [rowAxis,colAxis]=planeAxes[i];
      return readAttribute('slice',{attr:attr.id,axis,index:point[i],rows:180,cols:220,
        row_pin:indices[rowAxis],col_pin:indices[colAxis]});
    }));
    savedSlices=parts.map(p=>({axis:p.axis,index:p.index,source:p.source,sample_shape:p.sample_shape}));
    view=div('v3-slice-grid',parts.map((p,i)=>sliceFigure(p,`${i===2?'水平 k':axisNames[i][1]} ${p.index}`,...range,(r,c)=>{
      const selected={...indices,[p.row_axis]:r,[p.col_axis]:c};
      pick([selected.IL,selected.XL,selected.k],true);
    },{focus:{row:indices[p.row_axis],col:indices[p.col_axis]}})));
  } else if (volumeMode==='volume'&&attr.arbitrary) {
    const volume=await readAttribute('volume-preview',{attr:attr.id,min:range[0],max:range[1],mode:'grid'});
    const {volumeViewer}=await import('./v3-volume.js');
    view=volumeViewer(ctx,volume,ctx.options.opacity??.85,p=>pick(p));
  } else if (volumeMode==='cloud'&&attr.arbitrary) {
    const volume=await readAttribute('volume-preview',{attr:attr.id,min:range[0],max:range[1]});
    const palette=tokens.continuous.seismic;
    function viridis(value) {
      const x=Math.max(0,Math.min(1,(value-range[0])/(range[1]-range[0])))*(palette.length-1);
      const a=Math.min(Math.floor(x),palette.length-2);const b=hex(palette[a+1]);
      return hex(palette[a]).map((v,i)=>v+(b[i]-v)*(x-a));
    }
    const scene={model:volume.id,domain:volume.domain,source:volume.source,roi:'full',view:'seismic',zMode:'native-k',
      legend:{label:attr.name,unit:'属性原值',min:range[0],max:range[1],stops:palette},layers:[{name:'三维属性采样',primitive:'points',
      opacity:ctx.options.opacity??.85,xyz:volume.positions.flatMap(([il,xl,k])=>[xl,il,k]),ids:volume.positions.map(p=>p.join(',')),
      colors:volume.values.flatMap(viridis),pointSize:6}]};
    view=volume.positions.length ? viewerGroup(ctx,[{scene}],{pick:hit=>pick(String(hit.id).split(',').map(Number))}).body :
      empty('当前显示范围内没有采样点','调整取值区间或切换三维切片。');
  } else {
    const [il,xl,k]=point;
    const rangeOptions=range[0]<range[1]?{display_min:range[0],display_max:range[1]}:{};
    const scene=await readAttribute('scene',{view:'seismic',attr:attr.id,limit:16000,il,xl,k,...rangeOptions});
    for(const layer of scene.layers)layer.opacity=ctx.options.opacity??.85;
    view=viewerGroup(ctx,[{scene}],{
      pick:hit=>{const values=String(hit.id).split(',').map(Number);if(values.length===3&&values.every(Number.isFinite))pick(values);},
      boxSelect:id==='09' ? selectRoi : undefined
    }).body;
  }
  const h=await readAttribute('histogram',{attr:attr.id});
  const hist=chart('原始属性分布',h.bins,[{key:'count',label:'样本数',color:chartSemantic.histogram,v3Color:chartSemantic.histogram}],
    {x:'left_edge',xLabel:'属性组下界',yLabel:'样本数',bars:true,logY:true,small:true,source:{数据源:h.source,属性:attr.id}});
  const {importButton}=await import('./ui-rc.js');
  const {newScope}=id==='09' ? await import('./ui-management.js') : {};
  function saveRoi(parent) {
    if(!roiControls.every(control=>control.reportValidity()))return;
    const selected=readBounds();
    if(selected.some(([lo,hi])=>lo>hi))return ctx.notify('研究区下界不能大于上界。',true);
    newScope(ctx,parent,{bounds:selected,roi:'',evidence:`地震属性 ${attr.id}，原生 IL/XL/k 索引。来源 ${attr.source}。`});
  }
  const actions=id==='09'?[btn('登记研究区',()=>saveRoi(null),{kind:'primary'}),
    btn('派生研究区',()=>saveRoi(ctx.scope),{disabled:ctx.scope?.coordinate_domain!=='native_index'})]:[importButton(ctx)];
  if(id==='04') {
    const link=ctx.options.completionEvidenceLink;
    const matchingCompletion=link?.modelId===ctx.model?.id&&link?.attr===attr.id&&
      Array.isArray(link.point)&&link.point.length===3&&point.every((value,index)=>value===link.point[index]);
    if(matchingCompletion) {
      actions.unshift(btn('返回完井证据',()=>ctx.next('v3/47',{completionId:link.completionId,ledgerPiece:link.ledgerPiece})));
    }
    const file=input('','file',{accept:'.json,application/json',hidden:true,'aria-label':'载入剖面视图'});
    file.onchange=async()=>{
      const selected=file.files[0];
      if(!selected)return;
      try {
        if(selected.size>128*1024)throw Error('剖面配置文件过大。');
        const state=JSON.parse(await selected.text());
        const attribute=available.find(item=>item.id===state.attr);
        if(state.project_id!==ctx.project.id||state.model_id!==(ctx.model?.id??null)||!attribute)throw Error('剖面配置与当前项目或模型不匹配。');
        if(!Array.isArray(state.point)||state.point.length!==3||!state.point.every((value,index)=>
          Number.isSafeInteger(value)&&value>=attribute.origin[index]&&value<attribute.origin[index]+attribute.shape[index])) {
          throw Error('剖面索引超出属性范围。');
        }
        if(!Array.isArray(state.range)||state.range.length!==2||!state.range.every(Number.isFinite)||state.range[0]>state.range[1]) {
          throw Error('剖面配置色标无效。');
        }
        ctx.update({attr:attribute.id,point:state.point,range:state.range,completionEvidenceLink:null});
      } catch(error) {if(!ctx.signal.aborted)ctx.notify(why(error),true);}
      finally {file.value='';}
    };
    actions.unshift(btn('保存剖面视图',()=>exportJSON('NODSIM 三向剖面',{
      project_id:ctx.project.id,model_id:ctx.model?.id??null,attr:attr.id,point,range,
      sample:originalSample??null,sections:savedSlices,completion_evidence:matchingCompletion?link:null,
    })),btn('打开剖面视图',()=>file.click()),file);
  }
  const statistics=()=>stack(kv([['来源',h.source],['全体样点数',h.sample_total]]),
    table(['原始统计项','数值'],Object.entries(h.stats??{})));
  const fileInfo=async()=>{
    const header=await readAttribute('attribute',{attr:attr.id});
    return stack(kv([['属性',header.id],['来源',header.source],['元数据来源',header.metadata_source],
      ['原生维度',header.shape],['索引起点',header.origin]]),
      table(['文件头／元数据','登记值'],Object.entries(header.metadata??{})));
  };
  let roiPanel, resultTabs=id==='03' ? {'属性直方图':hist,'样值统计':statistics,'文件头':fileInfo}
    : {'拾取样值':sampleResult,'直方图':hist,'文件信息':fileInfo};
  if(id==='09') {
    const {roiWellCandidates}=await import('./v3-well-workbench.js');
    const wellTarget=div('v3-roi-well-list');
    let cachedTrajectory;
    async function computeWellStatus() {
      cachedTrajectory??=readRegistered(ctx,'well_trajectory').catch(error=>{cachedTrajectory=null;throw error;});
      const trajectory=await cachedTrajectory;
      const bounds=readBounds();
      if(bounds.some(([lo,hi])=>!Number.isFinite(lo)||!Number.isFinite(hi)||lo>hi))return empty('请填写有效的研究区范围');
      return roiWellCandidates(ctx,bounds,trajectory);
    }
    refreshRoiWells=()=>{if(wellTarget.isConnected)fill(ctx,wellTarget,computeWellStatus);};
    const wellStatus=async()=>{
      wellTarget.replaceChildren(await computeWellStatus());
      return wellTarget;
    };
    roiPanel=stack(el('h3',{},'研究区索引范围'),div('fieldpair',roiControls.map((control,i)=>field(roiLabels[i],control))),roiSelection);
    resultTabs={'区域范围':roiResult,'包含井列表':wellStatus};
  }
  if(id==='03') actions.push(btn('在三向剖面查看',()=>ctx.next('v3/04',{attr:attr.id,point:selectedPoint??point})));
  if(id==='04') actions.push(btn('在三维属性体查看',()=>ctx.next('v3/03',{attr:attr.id,point:selectedPoint??point,seismicRender:'slices'})));
  return {body:view,side:stack(roiPanel,exposed,sample),actions,resultTabs,
    results:stack(hist,kv([['来源',h.source],['全体样点数',h.sample_total],['最大值',h.stats?.max],['P95',h.stats?.P95]])),status:'原生索引 · 有界采样'};
}

export const outputEngines = new Set(['seismic_nodsim.tn_forward','seismic_nodsim.s03_forward','seismic_nodsim.s03_future','seismic_nodsim.blackoil60','seismic_nodsim.posterior96']);
export async function dynamicFields(ctx,id) {
  const jobs=(await ctx.get('/jobs',{project_id:ctx.project.id})).items.filter(j=>j.model_id===ctx.model?.id&&j.status==='succeeded'&&outputEngines.has(j.engine_id));
  if(!jobs.length) return {body:empty('所选模型没有已发布的动态场','前往模拟计算，或选择存在正演成果的模型版本。','simulation'),actions:[btn('前往模拟计算',()=>ctx.go('v3/29'))]};
  const job=jobs.find(j=>j.id===ctx.options.job) ?? jobs[0];
  const comparison=id==='48';
  const layout=comparison&&['single','pair','quad'].includes(ctx.options.dynamicLayout)?ctx.options.dynamicLayout:'quad';
  const variable=fields.find(([key])=>key===ctx.options.dynamicCompareVariable)??fields[1];
  const counterpart=variable[0]==='pressure'?fields[1]:variable;
  const layouts={quad:fields,pair:[fields[0],counterpart],single:[variable]};
  const variables=comparison ? layouts[layout] : [id==='31' ? (phaseFields.find(([k])=>k===ctx.options.variable)??phaseFields[0]) : fields[0]];
  const read=(variable,step,signal)=>ctx.get(`/jobs/${job.id}/view`,
    {project_id:ctx.project.id,scientific:'dynamic',field:variable,step},signal);
  let frameContract;
  async function frames(step,signal) {
    const result=await Promise.all(variables.map(async ([key])=>{
      try {return await read(key,step,signal);}
      catch(error) {
        if(error.payload?.code==='SCIENTIFIC_FIELD_MISSING')return null;
        throw error;
      }
    }));
    const first=result.find(Boolean);
    const mismatch=result.some((item,index)=>{
      if(!item)return false;
      const [key]=variables[index];
      const unit=key==='pressure'?'MPa':'1';
      return item.job_id!==job.id||item.model_id!==job.model_id||item.scene?.model!==job.model_id||
        item.field!==key||item.unit!==unit||item.step!==step||
        !/^[a-f0-9]{64}$/.test(item.network_sha256??'')||item.network_sha256!==first.network_sha256||
        !Array.isArray(item.times)||item.times.length!==first.times.length||
        !Number.isFinite(item.times[step])||item.times.some((day,offset)=>day!==first.times[offset]);
    });
    if(mismatch)throw Error('动态场所属模型、任务、变量或时间步不一致。');
    let checked;
    try {checked=consistentFieldFrames(result,variables,frameContract);}
    catch {checked=null;}
    if(!checked||first?.times.some((day,index)=>!Number.isFinite(day)||(index>0&&day<=first.times[index-1]))) {
      throw Error('动态场数值、色标或数组轴不符合登记契约。');
    }
    frameContract??=checked;
    return result;
  }
  const requested=id==='27' ? 0 : Math.max(0,Number(ctx.options.step)||0);
  const taskField=()=>field('已发布任务',select(jobs.map(j=>[j.id,j.id]),job.id,v=>ctx.update({job:v,step:0}),'动态任务'));
  function dynamicControls() {
    return stack(taskField(),field('布局',select([['quad','四视窗'],['pair','压力与饱和度'],['single','单视窗']],layout,
      dynamicLayout=>ctx.update({dynamicLayout}),'动态视窗布局')),
      layout!=='quad'?field('对照变量',select(layout==='pair'?fields.slice(1):fields,
        layout==='pair'&&variable[0]==='pressure'?'water':variable[0],
        dynamicCompareVariable=>ctx.update({dynamicCompareVariable}),'动态对照变量')):null);
  }
  let inputs=await frames(requested);
  const first=inputs.find(Boolean);
  const phaseSelector=()=>field('饱和度变量',select(phaseFields,variables[0][0],v=>ctx.update({variable:v}),'饱和度变量'));
  if(!first)return {body:empty('所选变量缺失','请选择已发布的变量或计算任务。'),
    side:comparison?dynamicControls():stack(taskField(),id==='31'?phaseSelector():null)};
  const [seriesKey,seriesLabel]=variables[inputs.indexOf(first)];
  let step=first.step;
  const convert=values=>values.map((record,index)=>{
    const [key,label]=variables[index];
    if(!record)return {name:label,missing:`${label}缺失`,scene:null,record:null};
    record.scene.source=job.id;
    return {name:`${label} (${record.unit})`,scene:paint(record.scene,record.objects,key),record};
  });
  const cameraSync=el('input',{type:'checkbox',checked:ctx.options.dynamicCameraSync!==false,'aria-label':'动态相机同步'});
  let marked, markedLayer, markedField, series, seriesRequest;
  const inspector=div('v3-object',text('拾取节点或完井以查看对应数值。'));
  const seriesBox=div('v3-dynamic-series',text('选择储集单元查看发布任务的时间曲线。'));
  const statusBox=div('v3-dynamic-state',text('选择对象查看当前时间步的原值。'));
  const fluxBox=div('v3-dynamic-flux',text('点选连接或完井查看当前时间步的相流量。'));
  const view=viewerGroup(ctx,convert(inputs),{
    get sync(){return comparison&&cameraSync.checked;},
    syncLayers:comparison,
    keepViewOnUpdate:true,
    reuseGeometry:true,
    pick:(hit,panel)=>selectObject(hit.id,hit.layer,panel),
  });
  cameraSync.onchange=()=>{
    ctx.options.dynamicCameraSync=cameraSync.checked;
    const active=view.viewers.filter(Boolean);
    if(cameraSync.checked&&active.length) {
      const state=active[0].getState();
      active.slice(1).forEach(viewer=>viewer.setState({camera:state.camera,layers:state.layers}));
    }
  };
  const nodeLayers=new Map(first.scene.layers.filter(layer=>layer.primitive==='points')
    .flatMap(layer=>layer.ids.filter(key=>typeof first.objects[key]?.id==='number').map(key=>[String(key),layer.name])));
  const nodeControl=select([['','选择储集单元'],...Array.from(nodeLayers,([key,layer])=>[key,`${layer} · ${key}`])],
    '', key=>{if(key)selectObject(key,nodeLayers.get(key));},'动态储集单元');
  function updateObject() {
    if(marked==null) return;
    const rows=inputs.map((p,i)=>{
      const value=p?.objects[marked]?.[variables[i][0]];
      return [variables[i][1],value??'无有效值',p?.unit??'变量缺失'];
    });
    statusBox.replaceChildren(kv([['对象',marked],['时间 (d)',first.times[step]],['来源任务',job.id]]),
      table(['物理量','原始值','单位'],rows));
    const flux=inputs.find(Boolean)?.objects[marked]?.phase_rate_sm3_d;
    fluxBox.replaceChildren(flux ? stack(kv([['连接',marked],['时间 (d)',first.times[step]],['来源任务',job.id]]),
      table(['相','流量 (sm³/d)'],Object.entries(flux))) : text('当前对象无连接流量记录。点选连接或完井查看。'));
  }
  function drawSeries() {
    if(!series) return;
    seriesBox.replaceChildren(chart(`节点 ${series.node_id} · ${seriesLabel}`,series.rows,
      [{key:'value',label:seriesLabel}],{x:'day',xLabel:'时间 (d)',yLabel:series.unit,
        selectX:first.times[step],onPick:row=>setTime(row.step),source:{源任务:series.job_id,模型:ctx.model.id},note:`${series.job_id} · ${series.rows.length} / ${series.step_count} 个时间步`}));
  }
  function selectObject(key, layer, panel) {
    marked=key; markedLayer=layer; markedField=panel?.record?.field??seriesKey;
    const record=(panel?.record ?? inputs.find(Boolean))?.objects[marked];
    if(record) inspector.replaceChildren(summarizeObject(record));
    view.viewers.forEach(viewer=>viewer?.selectObject(layer,key));
    updateObject();
    if(id!=='48') return;
    seriesRequest?.abort();
    series=null;
    nodeControl.value=nodeLayers.has(String(key)) ? String(key) : '';
    if(!nodeControl.value) {
      seriesBox.replaceChildren(text('当前选中的是井或连接。选择储集单元查看状态时间曲线。'));
      return;
    }
    seriesBox.replaceChildren(text('读取已发布的节点时间序列…'));
    const request=new AbortController();
    seriesRequest=request;
    ctx.get(`/jobs/${job.id}/view`,{project_id:ctx.project.id,scientific:'node_series',node:String(key),field:seriesKey},request.signal)
      .then(data=>{
        if(ctx.signal.aborted||request.signal.aborted)return;
        if(data.job_id!==job.id||data.model_id!==job.model_id||String(data.node_id)!==String(key)||
           data.field!==seriesKey||data.unit!==first.unit||data.network_sha256!==first.network_sha256||
           data.step_count!==first.times.length||!validNodeSeriesRows(data.rows,first.times,seriesKey)) {
          throw Error('节点曲线与当前模型、任务或变量不一致。');
        }
        series=data;
        drawSeries();
      })
      .catch(error=>{if(!ctx.signal.aborted&&!request.signal.aborted)seriesBox.replaceChildren(text(why(error)));});
  }
  const lab=el('output',{'aria-live':'polite'},`${fmt(first.times[step])} d`);
  const slider=input('', 'range', {min:0,max:first.times.length-1,'aria-label':'计算时间步'});
  slider.value=String(step);
  let frameRequest, timer, playing=false;
  function schedulePlayback() {
    clearTimeout(timer);
    if(playing&&!frameRequest&&!ctx.signal.aborted) {
      timer=setTimeout(()=>void setTime((step+1)%first.times.length,true),1000);
    }
  }
  function stopPlayback() {
    playing=false;
    clearTimeout(timer);
    if(frameRequest?.automatic)frameRequest.controller.abort();
    play.textContent='播放';
  }
  async function setTime(next,automatic=false) {
    if(!Number.isSafeInteger(next)||next<0||next>=first.times.length)return;
    clearTimeout(timer);
    frameRequest?.controller.abort();
    const request={controller:new AbortController(),automatic};
    frameRequest=request;
    const signal=request.controller.signal;
    try {
      const values=await frames(next,signal);
      if(signal.aborted||ctx.signal.aborted)return;
      if(values.some((record,index)=>Boolean(record)!==Boolean(inputs[index])))throw Error('动态变量登记状态已变化，请刷新视图。');
      const frame=values.find(Boolean);
      if(!frame||frame.network_sha256!==first.network_sha256||frame.times.length!==first.times.length||
         frame.times.some((day,index)=>day!==first.times[index]))throw Error('计算网络或时间轴已变化，请刷新视图。');
      view.update(convert(values));
      inputs=values; step=next; ctx.options.step=step; slider.value=step; lab.textContent=`${fmt(first.times[step])} d`;
      body.dataset.day=String(first.times[step]);
      const selected=inputs.find(item=>item?.field===markedField)?.objects[marked];
      if(marked!=null&&selected)inspector.replaceChildren(summarizeObject(selected));
      if(marked!=null){view.viewers.forEach(viewer=>viewer?.selectObject(markedLayer,marked));updateObject();drawSeries();}
      updateExportOverview();
    } catch(error) {
      if(!ctx.signal.aborted&&!signal.aborted) {
        request.controller.abort();
        stopPlayback();
        slider.value=String(step);
        ctx.notify(why(error),true);
      }
    } finally {
      if(frameRequest===request){frameRequest=null;schedulePlayback();}
    }
  }
  slider.addEventListener('change',()=>setTime(Number(slider.value)));
  const play=btn('播放',()=>{
    if(playing){stopPlayback();return;}
    playing=true;
    play.textContent='暂停';
    schedulePlayback();
  });
  ctx.onDispose(()=>{stopPlayback();frameRequest?.controller.abort();seriesRequest?.abort();});
  const wellIds=Object.entries(first.objects).filter(([,record])=>record.well&&record.marker).map(([well])=>well);
  const forward=(well=wellIds[0])=>ctx.get(`/jobs/${job.id}/view`,{project_id:ctx.project.id,scientific:'forward',well});
  const wellCurves=()=>{
    if(!wellIds.length)return empty('该任务未登记井时间序列');
    const target=div('v3-well-series');
    const draw=well=>fill(ctx,target,async()=>{
      const output=await forward(well);
      if(!validWellSeries(output,{job:job.id,model:job.model_id,network:first.network_sha256,times:first.times,well})) {
        throw Error('井曲线与当前模型、任务或时间轴不一致。');
      }
      const rows=output.rows;
      const stride=Math.max(1,Math.ceil(rows.length/700));
      const displayed=rows.filter((_,index)=>index%stride===0||index===rows.length-1);
      const chartView=chart(`${well} · 逐井相量`,displayed,[{key:'oil',label:'油'},{key:'water',label:'水'},{key:'gas',label:'气'}],{
        x:'day',xLabel:'时间 (d)',yLabel:'sm³/d',source:{源任务:output.job_id,模型:output.model_id,井名:well,
          网络SHA256:output.axes.network_sha256,显示样点:displayed.length,全量时间步:rows.length},
        note:`${output.job_id} · ${displayed.length} / ${rows.length} 个时间步`,onPick:record=>{
          const index=first.times.indexOf(record.day);
          if(index>=0)setTime(index);
        }
      });
      const exportWell=btn('导出逐井全量 CSV',()=>exportCSV(`逐井动态-${output.well}-${output.job_id}`,
        ['井名','来源任务','模型版本','网络SHA256','时间_d','井底压力_MPa','井控模式',
          '油相_sm3_d','水相_sm3_d','气相_sm3_d','累计产油_sm3','累计产水_sm3','累计产气_sm3',
          '累计注油_sm3','累计注水_sm3','累计注气_sm3'],
        rows.map(record=>[output.well,output.job_id,output.model_id,output.axes.network_sha256,
          record.day,record.bhp,record.mode,record.oil,record.water,record.gas,
          record.oil_produced,record.water_produced,record.gas_produced,
          record.oil_injected,record.water_injected,record.gas_injected])),{glyph:'download'});
      return stack(chartView,row(exportWell,text('相流量按完井求和，负值为产出，正值为注入。')));
    });
    const well=select(wellIds,wellIds[0],draw,'结果井');
    draw(well.value);
    return stack(field('井',well),target);
  };
  const conservation=async()=>{
    const output=await forward();
    return stack(kv([['任务',output.job_id],['时间步总数',output.step_count]]),
      table(['时间 (d)','步长 (d)','局部残差','饱和度闭合','组分相对误差'],output.steps.map(s=>[
        s.day,s.dt,s.residual,s.closure,s.relative_balance
      ])));
  };
  async function readInitialization(includeState=false) {
    const data=await ctx.get(`/jobs/${job.id}/view`,{project_id:ctx.project.id,scientific:'initial_inventory',
      include_state:includeState?1:null});
    const nodes=Object.values(first.objects).filter(item=>typeof item.id==='number');
    if(data.job_id!==job.id||data.model_id!==job.model_id||data.step!==0||data.day!==first.times[0]||
      data.network_sha256!==first.network_sha256||data.volume_reference!=='surface'||!Array.isArray(data.rows)||
      data.rows.length!==nodes.length||new Set(data.rows.map(item=>item.id)).size!==nodes.length||
      data.rows.some(item=>!Number.isSafeInteger(item.id)||first.objects[item.id]?.id!==item.id)) {
      throw Error('初始状态或存量与选定任务的模型和数组轴不一致。');
    }
    return data;
  }
  const initial=async()=>{
    const data=await readInitialization(true);
    if(!Array.isArray(data.state_rows)||data.state_rows.length!==data.rows.length||data.state_rows.some((item,index)=>
      item.id!==data.rows[index].id||item.pressure_MPa!==first.objects[item.id]?.pressure)) {
      throw Error('起算态未与首个压力帧的储集单元对齐。');
    }
    const state=data.state_rows.map(item=>[item.id,item.pressure_MPa,item.pv_m3,item.sw,item.so,item.sg]);
    return stack(kv([['来源任务',data.job_id],['模型',data.model_id],['初始化时刻 (d)',data.day],['发布数组',data.array_source]]),
      btn('导出起算态 CSV',()=>exportCSV(`起算态-${data.job_id}`,[
        'project_id','model_id','job_id','network_sha256','array_source','day','step','node_id','pressure_MPa','pv_m3','sw','so','sg',
      ],state.map(values=>[ctx.project.id,data.model_id,data.job_id,data.network_sha256,data.array_source,data.day,data.step,...values]))),
      table(['节点','初始压力 (MPa)','初始孔隙体积 (m³)','Sw','So','Sg'],state));
  };
  const closure=async()=>{
    const phases=await Promise.all(phaseFields.map(([key])=>read(key,0)));
    const matching=phases.every((record,index)=>record.job_id===job.id&&record.model_id===job.model_id&&
      record.scene?.model===job.model_id&&record.network_sha256===first.network_sha256&&record.step===0&&
      record.field===phaseFields[index][0]&&record.unit==='1'&&Array.isArray(record.times)&&
      record.times.length===first.times.length&&record.times.every((day,i)=>day===first.times[i]));
    if(!matching||!consistentFieldFrames(phases,phaseFields,{geometry:frameContract.geometry,ranges:[]})) {
      throw Error('初始饱和度与当前任务的相态或数组轴不一致。');
    }
    return table(['节点','Sw','So','Sg','闭合差'],Object.entries(first.objects).filter(([,o])=>typeof o.id==='number').map(([key])=>{
      const values=phases.map((p,i)=>p.objects[key]?.[['water','oil','gas'][i]]);
      return [key,...values,values.every(Number.isFinite)?values.reduce((sum,value)=>sum+value,0)-1:null];
    }));
  };
  const inventory=async()=>{
    const data=await readInitialization();
    return stack(kv([['源任务',data.job_id],['模型',data.model_id],['初始化时刻 (d)',data.day],
      ['水组分合计 (sm³)',data.total_sm3.water],['油组分合计 (sm³)',data.total_sm3.oil],['气组分合计 (sm³)',data.total_sm3.gas]]),
      table(['节点','水组分 (sm³)','油组分 (sm³)','气组分 (sm³)'],data.rows.map(item=>[
        item.id,item.water,item.oil,item.gas
      ])),btn('导出初始存量',()=>exportJSON('初始组分存量',data)));
  };
  let configureInitial;
  if(id==='27'&&ctx.model?.scientific_type!=='s04_field_prior') {
    const {configurationButton}=await import('./ui-s03.js');
    configureInitial=configurationButton(ctx,ctx.model.scientific_type==='s03_posterior'?'future':'forward');
  }
  const timeline=id==='27' ? null : row(play,field('计算时间步',slider),lab);
  const body=stack(view.body,timeline);
  body.dataset.day=String(first.times[step]);
  const exportOverview=stack();
  const metadata=()=>({project_id:ctx.project.id,model_id:job.model_id,job_id:job.id,network_sha256:first.network_sha256,layout,step,day:first.times[step],
    coordinate_status:ctx.model.coordinate_status, sync_camera:cameraSync.checked,fields:variables.map(([key,label],index)=>({key,label,
      unit:inputs[index]?.unit??null,range:inputs[index]?.range??null,missing_count:inputs[index]?.missing_count??null,view:view.viewers[index]?.getState()??null}))});
  function updateExportOverview() {
    if(!comparison)return;
    const config=metadata();
    exportOverview.replaceChildren(kv([['任务',config.job_id],['模型',config.model_id],['导出时刻 (d)',config.day],
      ['时间步',config.step],['色标','各变量独立量纲及范围']]),
      table(['变量','单位','色标范围','缺失单元'],config.fields.map(field=>[field.label,field.unit??'变量缺失',field.range,field.missing_count])));
  }
  updateExportOverview();
  const exportNodes=btn('导出当前帧节点 CSV',async()=>{
    const snapshot=metadata();
    const frames=inputs;
    try {
      const {exportDynamicNodeCSV}=await import('./v3-dynamic-export.js');
      if(!ctx.signal.aborted)exportDynamicNodeCSV(snapshot,frames);
    } catch(error) {if(!ctx.signal.aborted)ctx.notify(why(error),true);}
  });
  const exportView=btn('导出对比 PNG',async()=>{
    if(!view.viewers.some(Boolean))return;
    exportView.disabled=true;
    try {
      const {exportDynamicComparison}=await import('./v3-dynamic-export.js');
      if(!ctx.signal.aborted)await exportDynamicComparison(view.viewers,metadata());
    } catch(error) {if(!ctx.signal.aborted)ctx.notify(why(error),true);}
    finally {exportView.disabled=false;}
  });
  return {body,side:stack(comparison?dynamicControls():taskField(),comparison?field('相机同步',cameraSync):null,
      id==='31' ? phaseSelector() : null,inspector),
    results:kv([['任务',job.id],['模型',job.model_id],['时间步数',first.times.length],['原始结果单位',first.unit]]),
    resultTabs:{
      '27':{'初始状态表':initial,'饱和度检查':closure,'存量检查':inventory},
      '30':{'生产曲线':wellCurves,'节点状态':statusBox,'守恒检查':conservation},
      '31':{'单井曲线':wellCurves,'节点状态':statusBox,'连接流量':fluxBox},
      '48':{'时间曲线':stack(field('储集单元',nodeControl),seriesBox),'单元状态':statusBox,
        '导出配置':exportOverview}
    }[id],
    actions:[configureInitial,id!=='27'?exportNodes:null,comparison?exportView:null,comparison?btn('导出视窗配置',()=>exportJSON('NODSIM 动态对比配置',metadata())):null,id!=='27'?btn('查看同刻油组分库存',()=>ctx.next('v4/40',{
      oilJob:job.id,oilStep:step,oilMetric:'oil_component_sm3',oilThreshold:null,oilScale:null
    })):null,downloadLink(ctx,'导出成果清单',`/jobs/${job.id}/manifest`)],status:'已发布模拟结果'};
}

export async function equivalence(ctx, id) {
  const names = [['central','中央区'],['fault_track','断裂带'],['cave_peak','洞穴峰区']];
  if (!ctx.catalog?.rois?.length) return {body:empty('当前项目没有登记同域几何等效对照')};
  const supported=names.filter(([key])=>ctx.catalog.rois.includes(key));
  const roi=supported.some(([key])=>key===ctx.options.roi) ? ctx.options.roi : supported[0][0];
  const mode=ctx.options.compareDisplay ?? (id==='20'?'fine':'pair');
  const archived=(resource,params)=>ctx.science(resource,{...params,model_version_id:null});
  const query={roi,limit:5500};
  const [fine,coarse]=await Promise.all([archived('scene',{...query,view:'fine'}),archived('scene',{...query,view:'coarse'})]);
  if(fine.model===coarse.model||fine.roi!==roi||coarse.roi!==roi||fine.domain!=='native_index'||coarse.domain!==fine.domain||
    JSON.stringify(fine.axes)!==JSON.stringify(coarse.axes)||fine.zMode!==coarse.zMode) {
    throw Error('精细与等效模型的原生坐标不兼容。');
  }
  const nameFine='精细几何网络';
  const nameCoarse='几何等效候选';
  const items = mode==='pair' ? [{name:nameFine,scene:fine},{name:nameCoarse,scene:coarse}]
    : mode==='coarse' ? [{name:nameCoarse,scene:coarse}] : [{name:nameFine,scene:fine}];
  if (mode==='overlay') items[0].scene={...fine, model:'细网与等效候选叠合',source:`${fine.source} + ${coarse.source}`,
    layers:[...fine.layers.map(l=>({...l,name:`精细 · ${l.name}`,opacity:.32})),...coarse.layers.map(l=>({...l,name:`等效 · ${l.name}`}))]};
  const obj=div('v3-object',text('选择视窗中的图元追溯对应版本与原始记录。'));
  const mapping=div('v3-owner-mapping',text('在面板中选择等效节点查看其精细归属。'));
  const coarseNodes=new Map(coarse.layers.filter(layer=>layer.primitive==='points')
    .flatMap(layer=>Array.from(layer.ids,node=>[String(node),`${node} · ${layer.name}`])));
  const coarseSelect=select([['','选择等效节点'],...coarseNodes],'',selectCoarse,'等效节点');
  let mappingRequest=0;
  function highlight(viewerIndex, scene, ids, prefix='') {
    const groups=scene.layers.filter(layer=>layer.primitive==='points')
      .map(layer=>[prefix+layer.name,layer.ids.filter(node=>ids.has(String(node)))]);
    return show.viewers[viewerIndex]?.selectObjects(groups)??0;
  }
  async function exportOwnership(owner, button, request) {
    const rows=[];
    const limit=2048;
    button.disabled=true;
    try {
      for(let offset=0;offset<owner.total;offset+=limit) {
        const page=await archived('ownership',{model:coarse.model,other:fine.model,id:owner.id,limit,offset,include_other_labels:1});
        if(ctx.signal.aborted||request!==mappingRequest)return;
        if(page.model!==owner.model||page.id!==owner.id||page.total!==owner.total||page.offset!==offset||
          page.domain!==owner.domain||page.source!==owner.source||page.overlap?.source!==owner.overlap.source||
          page.overlap?.model!==fine.model||page.coordinate_order?.join('/')!=='IL/XL/k'||
          page.items.length!==Math.min(limit,owner.total-offset)||
          !Array.isArray(page.other_labels)||page.other_labels.length!==page.items.length) {
          throw Error('导出所用的原始标签或体素归属不一致。');
        }
        page.items.forEach((point,index)=>rows.push([ctx.project.id,roi,page.domain,page.model,page.id,page.source,
          page.overlap.model,page.other_labels[index],page.overlap.source,...point]));
      }
      exportCSV(`逐体素归属-${owner.model}-${owner.id}`,[
        'project_id','roi','coordinate_domain','coarse_model','coarse_label','coarse_source',
        'fine_model','fine_label','fine_source','il','xl','k',
      ],rows);
    } catch (error) {
      if(!ctx.signal.aborted&&request===mappingRequest)ctx.notify(why(error),true);
    } finally {button.disabled=false;}
  }
  async function selectCoarse(nodeId) {
    const request=++mappingRequest;
    if(!nodeId) {
      show.viewers.forEach(viewer=>viewer.selectObjects([]));
      show.body.querySelector('.v3-scene-cell')?.removeAttribute('data-selected-members');
      mapping.replaceChildren(text('在面板中选择等效节点查看其精细归属。'));
      fill(ctx,obj,()=>text('选择视窗中的图元追溯对应版本与原始记录。'));
      return;
    }
    coarseSelect.value=String(nodeId);
    mapping.replaceChildren(text('正在读取原始体素所有权…'));
    fill(ctx,obj,async()=>{
      const record=await archived('node',{model:coarse.model,id:nodeId});
      return stack(kv([['来源模型',coarse.model],['对象 ID',nodeId]]),summarizeObject(record));
    });
    try {
      const owner=await archived('ownership',{model:coarse.model,other:fine.model,id:nodeId,limit:1});
      if(ctx.signal.aborted||request!==mappingRequest)return;
      const labels=owner.overlap?.items;
      if(owner.model!==coarse.model||String(owner.id)!==String(nodeId)||owner.overlap?.model!==fine.model||
        owner.domain!=='native_index'||!Array.isArray(labels)||labels.reduce((sum,row)=>sum+row.voxels,0)!==owner.total) {
        throw Error('体素归属与当前精细或等效模型不一致。');
      }
      const memberIds=new Set(labels.filter(row=>row.label!==0).map(row=>String(row.label)));
      const coarseIds=new Set([String(nodeId)]);
      let count=0;
      if(mode==='overlay') {
        const layers=items[0].scene.layers.filter(layer=>layer.primitive==='points').map(layer=>{
          const ids=layer.name.startsWith('精细 · ')?memberIds:coarseIds;
          return [layer.name,layer.ids.filter(node=>ids.has(String(node)))];
        });
        const total=show.viewers[0]?.selectObjects(layers)??0;
        count=Math.max(0,total-1);
      } else {
        if(mode==='pair'||mode==='fine')count=highlight(0,fine,memberIds);
        if(mode==='pair'||mode==='coarse')highlight(mode==='pair'?1:0,coarse,coarseIds);
      }
      show.body.querySelector('.v3-scene-cell')?.setAttribute('data-selected-members',String(count));
      const exportButton=btn('导出逐体素归属 CSV',()=>exportOwnership(owner,exportButton,request));
      mapping.replaceChildren(kv([['等效模型',owner.model],['等效节点',owner.id],['精细模型',owner.overlap.model],
        ['已登记体素',owner.total],['已加载并高亮的精细节点',count],['体素标签来源',owner.source],['精细标签来源',owner.overlap.source]]),
        exportButton,table(['精细节点','重叠体素'],labels.map(row=>[row.label===0?'无正标签':row.label,row.voxels])));
    } catch(error) {
      if(ctx.signal.aborted||request!==mappingRequest)return;
      show.viewers.forEach(viewer=>viewer.selectObjects([]));
      mapping.replaceChildren(empty('节点映射暂不可读',why(error)),btn('重试读取',()=>selectCoarse(nodeId)));
    }
  }
  const show=viewerGroup(ctx,items,{sync:mode==='pair',pick:hit=>{
    const model=hit.namespace;
    if (!model || ![fine.model,coarse.model].includes(model)) return;
    const isEdge=String(hit.id).includes(':');
    if(model===coarse.model&&!isEdge)return selectCoarse(hit.id);
    fill(ctx,obj,async()=>{
      const record=await archived(isEdge?'edge':'node',{model,id:hit.id});
      return stack(kv([['来源模型',model],['对象 ID',hit.id]]),summarizeObject(record));
    });
  }});
  return {body:show.body,side:stack(field('同一研究区',select(supported,roi,v=>ctx.update({roi:v}),'同一研究区')),
      field('显示方式',select([['fine','单视图 · 精细'],['coarse','单视图 · 等效'],['pair','双视图 · 相机同步'],['overlay','叠合']],mode,v=>ctx.update({compareDisplay:v}),'等效显示方式')),field('等效节点',coarseSelect),obj),
    results:table(['注册模型','节点','流动连接','交换连接','数据来源'], [fine,coarse].map(scene=>[scene.model,scene.counts.nodes,scene.counts.flow,scene.counts.exchange,scene.source])),
    resultTabs:{'节点映射':mapping,'分区归属':mapping,'模型统计':()=>stack(kv([['精细模型',fine.model],['等效模型',coarse.model]]),
      table(['图元类型','精细模型','等效模型','压缩率 (%)'],[
        ['nodes','节点'],['flow','流动连接'],['exchange','交换连接'],
      ].map(([key,title])=>{
        const a=fine.counts[key], b=coarse.counts[key];
        return [title,a,b,a>0 ? 100*(a-b)/a : null];
      }))),'等效误差':async()=>{
      const measurement=await archived('measurements',{name:'errors',model:coarse.model});
      return stack(kv([['登记来源',measurement.source],['模型',coarse.model]]),
        table(measurement.columns,measurement.rows.map(record=>measurement.columns.map(key=>record[key])),
          {message:'当前模型未登记等效误差记录'}));
    }},
    actions:[btn('查看同域等效验证',()=>ctx.go('v3/23'))],status:'原生索引 · 同域几何等效对照'};
}


async function voxelEvidence(ctx,id) {
  const mediaScene=id==='14';
  const kind=mediaScene ? (ctx.options.voxelKind==='M_matrix'?'M_matrix':'M_v') : id==='13'?'F':'C';
  const ref=ctx.catalog.examples?.traces?.find(trace=>trace.object_type===(mediaScene?'M':kind));
  const names=ctx.catalog.rois;
  const defaultRegion=ref?.ROI?.replace(/__block16$/,'');
  const roi=names.includes(ctx.options.voxelRegion)?ctx.options.voxelRegion:names.includes(defaultRegion)?defaultRegion:names[0];
  const back=btn('返回节点网络',()=>ctx.update({voxelEvidence:false}));
  if(!roi)return {body:empty('当前项目没有登记解释体素'),actions:[back]};
  const region=field('归档研究区',select(names,roi,v=>ctx.update({voxelRegion:v,voxelNode:null}),'体素研究区'));
  const archive=(resource,params)=>ctx.science(resource,{...params,model_version_id:null});
  const media=mediaScene ? field('归档单元类型',select([['M_v','孔洞 Mᵥ'],['M_matrix','基质 Mₘ']],kind,
    voxelKind=>ctx.update({voxelKind,voxelNode:null}),'归档单元类型')) : null;
  const surface=await archive('scene',{view:'units',kind,roi,limit:8000,...(ctx.options.voxelNode?{node:ctx.options.voxelNode}:{})});
  if(!surface.node||!surface.layers.length) {
    const message=kind==='M_matrix'?'当前研究区未登记基质单元':'该研究区无此类解释体素';
    return {body:empty(message,surface.source),side:stack(region,media),actions:[back]};
  }
  const query={model:surface.model,id:surface.node};
  const fine=mediaScene ? ctx.catalog.models?.find(model=>model.roi===roi&&model.block===8&&model.id!==surface.model) : null;
  const comparison=fine ? {other:fine.id} : {};
  const [detail,ownership,nodes,model]=await Promise.all([
    archive('node',query),archive('ownership',{...query,limit:30,...comparison}),archive('nodes',{model:surface.model,kind,limit:80}),
    archive('model',{model:surface.model}),
  ]);
  for(const layer of surface.layers) {
    const color=tokens.objects[kind==='M_v'?'M':kind];
    if(color)layer.color=color;
  }
  const inspector=div('v3-object',text('拾取体素表面或选择登记的归属体素。'));
  function pick(coordinates) {
    const [il,xl,k]=coordinates;
    fill(ctx,inspector,async()=>{
      const sample=await archive('voxel',{model:surface.model,il,xl,k});
      const fields=Object.entries(sample.raw??{}).map(([name,value])=>[name,value.value,value.source]);
      const groups=surface.layers.map(layer=>[layer.name,[coordinates.join(',')]]);
      view.viewers[0]?.selectObjects(groups);
      return stack(kv([['来源模型',surface.model],['原生索引',coordinates],['原生所有者',sample.owner],
        ['类型',sample.kind],['标签来源',sample.source]]),table(['属性','原始样值','来源'],fields));
    });
  }
  const view=viewerGroup(ctx,[{scene:surface}],{pick:hit=>{
    const coordinates=String(hit.id).split(',').map(Number);
    if(coordinates.length===3&&coordinates.every(Number.isSafeInteger))pick(coordinates);
  }});
  const choose=field('对象',select([...new Map([detail,...nodes.items].map(item=>[
    String(item.id),[String(item.id),`${item.id} · ${fmt(item.voxel_count)} 体素`]
  ])).values()],surface.node,voxelNode=>ctx.update({voxelNode}),'归档对象编号'));
  const summary=()=>kv([['归档几何模型',surface.model],['解释单元',surface.node],['体素数量',ownership.total],
    ['结构分量',detail.component],['源记录',ownership.source],['坐标域','native_index']]);
  const config=()=>stack(kv([['归档参数摘要',model.config?.input_hash],['分类规则',model.config?.config?.classifier]]),
    table(['原生建网参数','值'],Object.entries(model.config?.config??{})));
  const evidence=()=>{
    const preview=table(['IL','XL','k','查看'],ownership.items.map(coordinates=>[
      ...coordinates,btn('查看归属体素',()=>pick(coordinates),{kind:'mini'})
    ]));
    if(!ownership.overlap)return stack(summary(),preview);
    const {overlap}=ownership;
    const mapped=overlap.items.reduce((total,row)=>total+row.voxels,0);
    const mapping=table(['精细模型原始标签','重叠体素'],overlap.items.map(({label,voxels})=>[label===0?'未归属':label,voxels]));
    mapping.querySelector('table').setAttribute('aria-label','同域归属映射');
    return stack(summary(),kv([['同域精细模型',overlap.model],['精细模型标签来源',overlap.source],['同域重叠体素合计',mapped]]),
      mapping,text('体素归属样点'),preview);
  };
  const poreVolume=()=>stack(summary(),detail.pv==null ? text('物理孔隙体积未登记') :
    kv([['孔隙体积',detail.pv],['单位',detail.pv_unit],['参数状态',detail.physical_status]]));
  const tabs={
    '12':{'对象属性':summary,'体积统计':summary,'提取证据':evidence},
    '13':{'通道列表':summary,'分段信息':config,'路径证据':evidence},
    '14':{'对象属性':summary,'PV 统计':poreVolume,'归属检查':evidence},
  };
  return {body:view.body,side:stack(region,media,choose,inspector),resultTabs:tabs[id],results:summary(),
    actions:[back,btn('导出来源配置',()=>exportJSON('解释体素来源',{model:surface.model,source:surface.source,
      node:surface.node,roi,parameters:model.config,ownership}))],status:'归档解释体素 · 原生索引'};
}

async function evidenceWorkbench(ctx) {
  const names=ctx.catalog.rois;
  const roi=names.includes(ctx.options.evidenceRoi) ? ctx.options.evidenceRoi : names.includes('cave_peak') ? 'cave_peak' : names[0];
  const categories=[['C','洞穴 C'],['F','输运 F'],['M_v','孔洞 Mᵥ'],['M_matrix','基质 M']];
  const attributeByKind={C:'C',F:'F',M_v:'V',M_matrix:'P'};
  const kind=ctx.options.evidenceKind ?? 'C';
  const attr=attributeByKind[kind];
  const archived=(resource,params)=>ctx.science(resource,{...params,model_version_id:null});
  const focus=ctx.options.evidenceNode;
  const plan=await archived('scene',{view:'units',kind,roi,limit:5000,...(focus ? {node:focus} : {})});
  const changeObject=(evidenceKind,evidenceNode=null,evidenceCoordinate=null)=>ctx.update({evidenceKind,evidenceNode,evidenceCoordinate});
  const side=stack(field('研究区',select(names,roi,v=>ctx.update({evidenceRoi:v,evidenceNode:null,evidenceCoordinate:null}),'证据研究区')),
    field('解释单元',select(categories,kind,v=>changeObject(v),'证据单元类型')));
  if(!plan.node)return {body:empty('当前研究区没有此类解释单元'),side};
  const equivalent=ctx.catalog.models?.find(model=>model.roi===roi&&model.id===plan.model);
  const baseline=ctx.catalog.models?.find(model=>model.roi===roi&&model.block===8&&model.id!==plan.model);
  const mapping=baseline ? {other:baseline.id} : {};
  const pageSize=20;
  const [detail,network,available,owner,configuration]=await Promise.all([
    archived('node',{model:plan.model,id:plan.node}),
    archived('scene',{view:'coarse',roi,limit:4500,node:plan.node}),
    archived('nodes',{model:plan.model,kind,limit:48}),
    archived('ownership',{model:plan.model,id:plan.node,limit:pageSize,...mapping}),
    archived('model',{model:plan.model})
  ]);
  function readSection(il) {
    const bounds=equivalent?.origin ? {
      row0:equivalent.origin[2],row1:equivalent.origin[2]+equivalent.shape[2]-1,
      col0:equivalent.origin[1],col1:equivalent.origin[1]+equivalent.shape[1]-1
    } : {};
    return archived('scene',{view:'seismic',attr,axis:'inline',index:il,limit:4400,...bounds});
  }
  const initial=ctx.options.evidenceCoordinate ?? owner.items[0];
  let section=await readSection(initial?.[0] ?? Math.round(detail.il));
  let displayedSection=section;
  const sampleTable=div('v3-evidence-sample',text('选择一个体素查询原始样值。'));
  const pickStatus=div('v3-object',text('点选剖面、体素、归属列表或网络节点查看同一原生索引。'));
  const reverseBox=div('v3-object');
  const cameraToggle=input('','checkbox',{'aria-label':'同步证据相机'});
  cameraToggle.checked=ctx.options.evidenceSyncCamera!==false;

  let sample, reverseOwnership, sampleRequest=0, reverseRequest=0;
  let ownershipPage=owner, ownershipRequest=0;
  const panels=()=>[{name:'地震属性剖面',scene:displayedSection},{name:'解释体素表面',scene:plan},{name:'几何分块网络',scene:network}];
  function highlight() {
    if(!sample)return;
    const id=sample.coordinates.join(',');
    const count=[displayedSection,plan].map((scene,index)=>show.viewers[index]?.selectObjects(scene.layers.map(layer=>[layer.name,[id]]))??0);
    const nodes=sample.owner!=null&&network.model===plan.model ? network.layers.filter(layer=>layer.primitive==='points')
      .map(layer=>[layer.name,[sample.owner]]) : [];
    count.push(show.viewers[2]?.selectObjects(nodes)??0);
    show.body.querySelectorAll('.v3-scene-cell').forEach((cell,index)=>{cell.dataset.selectedEvidence=String(count[index]);});
    show.body.querySelector('.v3-scene-cell').dataset.sliceIl=String(section.planes[0].index);
    pickStatus.replaceChildren(kv([['原生坐标',sample.coordinates],['原生所有者',sample.owner],['原始样值',sample.value],
      ['剖面 IL',section.planes[0].index],['剖面 / 体素 / 网络高亮',count]]));
  }
  async function displaySample(coordinates) {
    const request=++sampleRequest;
    const [il,xl,k]=coordinates;
    const loc={il,xl,k};
    sampleTable.replaceChildren(text('正在读取该体素的原始样值…'));
    sample=null;
    try {
      const [point,label,sectionAtSample]=await Promise.all([
        archived('point',{attr,...loc}),archived('voxel',{model:plan.model,...loc}),
        section.planes[0].index===il ? section : readSection(il)
      ]);
      if(ctx.signal.aborted||request!==sampleRequest)return;
      if(label.owner!=null&&label.owner!==plan.node&&Object.hasOwn(attributeByKind,label.kind)) {
        return changeObject(label.kind,label.owner,coordinates);
      }
      section=sectionAtSample;
      sample={coordinates,owner:label.owner,value:point.value,source:point.source,qc:point.qc,labelSource:label.source};
      const id=coordinates.join(',');
      // The exact sample can fall between decimated display cells. Mark its raw location explicitly.
      const layers=section.layers.some(layer=>layer.ids.includes(id)) ? section.layers : [...section.layers,{
        name:'原始样点',kind:'seismic',primitive:'points',xyz:[xl,il,k],ids:[id],pointSize:9,color:tokens.objects.W,source:point.source
      }];
      displayedSection={...section,roi,layers};
      show.update(panels());
      sampleTable.replaceChildren(kv([['原生坐标',coordinates],['原始样值',sample.value],['数据来源',sample.source],
        ['原生所有者',sample.owner],['原始标签源',sample.labelSource],['样值质控',sample.qc]]));
      highlight();
    } catch(error) {
      if(ctx.signal.aborted||request!==sampleRequest)return;
      show.viewers.forEach(viewer=>viewer.selectObjects([]));
      show.body.querySelectorAll('.v3-scene-cell').forEach(cell=>{cell.dataset.selectedEvidence='0';});
      pickStatus.replaceChildren(text('样值读取失败。请重新选择或重试。'));
      sampleTable.replaceChildren(empty('原始证据读取失败',why(error)),btn('重试读取',()=>displaySample(coordinates)));
    }
  }
  async function readReverse(node) {
    const request=++reverseRequest;
    reverseOwnership=null;
    reverseBox.replaceChildren(text('正在读取精细节点的归属…'));
    try {
      const data=await archived('ownership',{model:baseline.id,id:node,other:plan.model,limit:20});
      if(ctx.signal.aborted||request!==reverseRequest)return;
      reverseOwnership=data;
      reverseBox.replaceChildren(el('strong',{},'精细节点回查'),kv([['精细模型',data.model],['精细节点',data.id],
        ['体素标签来源',data.source],['等效模型',data.overlap.model],['等效标签来源',data.overlap.source]]),
        table(['等效节点','重叠体素','操作'],data.overlap.items.map(({label,voxels})=>[
          label||'无正标签',voxels,label ? btn(`定位等效节点 ${label}`,async()=>{
            try {
              const target=await archived('node',{model:plan.model,id:label});
              if(request===reverseRequest&&Object.hasOwn(attributeByKind,target.kind))changeObject(target.kind,label);
            } catch(error) {if(!ctx.signal.aborted&&request===reverseRequest)ctx.notify(why(error),true);}
          },{kind:'mini'}) : null
        ])));
    } catch(error) {
      if(!ctx.signal.aborted&&request===reverseRequest)reverseBox.replaceChildren(empty('精细归属读取失败',why(error)),
        btn('重试读取',()=>readReverse(node)));
    }
  }
  function synchronizeCameras() {
    if(ctx.signal.aborted||!cameraToggle.checked||!show.viewers.length)return;
    const {camera}=show.viewers[0].getState();
    show.viewers.slice(1).forEach(viewer=>viewer.setState({camera}));
  }
  const show=viewerGroup(ctx,panels(),{
    get sync(){return cameraToggle.checked;},
    ready:()=>{
      highlight();
      // Each viewer fits its own scene on its first draw. Link the fitted cameras afterward.
      requestAnimationFrame(synchronizeCameras);
    },
    pick:(hit,panel)=>{
      if(panel.scene===network) {
        if(hit.namespace!==plan.model)return;
        if(hit.primitive==='points'&&Object.hasOwn(attributeByKind,hit.kind)&&Number(hit.id)!==plan.node) {
          changeObject(hit.kind,hit.id);
        } else if(hit.primitive==='lines'&&['flow','exchange'].includes(hit.kind)&&String(hit.id).startsWith(hit.kind+':')) {
          ctx.update({edgeEvidenceKind:hit.kind,connectionArchive:plan.model,connectionEdge:String(hit.id)});
        }
        return;
      }
      const coordinates=String(hit.id).split(',').map(Number);
      if(coordinates.length===3&&coordinates.every(Number.isSafeInteger))displaySample(coordinates);
    }
  });
  cameraToggle.onchange=()=>{
    ctx.options.evidenceSyncCamera=cameraToggle.checked;
    synchronizeCameras();
  };
  if(initial) await displaySample(initial);
  const nodes=available.items || available.rows || [];
  if(nodes.length)side.append(field('解释对象',select([...new Map([detail,...nodes].map(item=>[String(item.id),[String(item.id),`${item.id} · ${fmt(item.voxel_count)} 体素`]])).values()],String(plan.node),
    v=>changeObject(kind,v),'证据对象编号')));
  side.append(field('同步相机',cameraToggle),pickStatus,summarizeObject(detail));
  const ownershipRows=div('v3-object');
  function showOwnershipPage() {
    const {offset,items,total}=ownershipPage;
    ownershipRows.replaceChildren(
      row(offset>0 ? btn('上一页',()=>readOwnershipPage(offset-pageSize),{kind:'mini'}) : null,
        text(`体素 ${offset+1}–${offset+items.length} / ${total}`),
        offset+items.length<total ? btn('下一页',()=>readOwnershipPage(offset+pageSize),{kind:'mini'}) : null),
      table(['IL','XL','k','原始样值'],items.map(coordinates=>[...coordinates,
        btn('查看体素',()=>displaySample(coordinates),{kind:'mini'})])));
  }
  async function readOwnershipPage(offset) {
    const request=++ownershipRequest;
    ownershipRows.replaceChildren(text('正在读取体素清单…'));
    try {
      const page=await archived('ownership',{model:plan.model,id:plan.node,offset,limit:pageSize});
      if(ctx.signal.aborted||request!==ownershipRequest)return;
      ownershipPage=page;
      showOwnershipPage();
    } catch(error) {
      if(!ctx.signal.aborted&&request===ownershipRequest)ownershipRows.replaceChildren(empty('体素清单读取失败',why(error)),
        btn('重试读取',()=>readOwnershipPage(offset)),btn('返回已加载页',showOwnershipPage));
    }
  }
  showOwnershipPage();
  const evidence=stack(kv([['解释模型',plan.model],['解释单元 ID',plan.node],['体素归属总数',owner.total],['体素来源',owner.source]]),
    ownershipRows);
  if(owner.overlap) evidence.append(kv([['精细模型',owner.overlap.model],['精细标签来源',owner.overlap.source],['映射依据','同一研究区原生体素重叠']]),
    table(['精细节点','重叠体素','操作'],owner.overlap.items.map(({label,voxels})=>[
      label||'无正标签',voxels,label ? btn(`反查精细节点 ${label}`,()=>readReverse(label),{kind:'mini'}) : null
    ])),reverseBox);
  return {body:show.body,side,results:evidence,
    resultTabs:{'属性样本':sampleTable,'数据来源':()=>stack(kv([['体素归属',owner.source],['属性剖面',section.source],
      ['网络来源',network.source],['解释模型',plan.model],['归档参数摘要',configuration.config?.input_hash]]),
      table(['归档参数','值'],Object.entries(configuration.config?.config??{})))},
    actions:[btn('导出证据',()=>exportJSON('解释单元证据',{model:plan.model,node:plan.node,detail,ownershipPreview:owner,ownershipPage,sample,
      reverseOwnership,archivedConfiguration:configuration.config,sectionSource:section.source,networkSource:network.source}))],
    status:'归档解释与等效几何 · 原生索引'};
}
