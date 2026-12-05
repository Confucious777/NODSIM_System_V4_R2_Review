import { btn, div, el, empty, exportCSV, exportJSON, field, fmt, kv, pathID, select, stack, table, text, why } from './ui-core.js';
import { downloadLink, input } from './ui-workspace.js';

const previewLimit=128*1024;
const columns=['id','job_id','model_id','role','relative_path','size_bytes','sha256','data_kind'];
const filename=record=>record.relative_path??record.path??record.name??record.id;
const endpoint=record=>`/artifacts/${pathID(record.id)}/download`;

export function artifactLibrary(ctx) {
  const records=ctx.data.results.filter(record=>!record.project_id||record.project_id===ctx.project.id);
  const list=div('v3-library-list');
  const preview=div('v3-artifact-preview');
  const info=div('v3-artifact-info');
  const provenance=div('v3-artifact-source',text('选择一项成果查看来源记录。'));
  const actions=div('stack');
  const summary=div('v3-artifact-summary');
  const history=div('v3-artifact-exports');
  const events=ctx.options.libraryExports??(ctx.options.libraryExports=[]);
  const storageKey=`nodsim.v4.artifacts:${ctx.project.id}`;
  let saved={};
  try { saved=JSON.parse(sessionStorage.getItem(storageKey))??{}; } catch { /* Session storage may be unavailable. */ }
  let selected=records.find(record=>record.id===saved.artifact);
  let filtered=[], sequence=0;
  const q=input(typeof saved.query==='string'?saved.query:'','search',{'aria-label':'成果筛选',placeholder:'名称、用途、任务或摘要'});
  const models=select([['','全部模型'],...ctx.data.models.map(model=>[model.id,model.name])],saved.model??'',draw,'成果模型');
  const roles=select([['','全部用途'],...Array.from(new Set(records.map(record=>record.role).filter(Boolean))).map(role=>[role,role])],
    saved.role??'',draw,'成果用途');
  q.addEventListener('input',draw);

  function drawHistory() {
    history.replaceChildren(text('本标签页发出的导出操作。下载进度由浏览器显示。'),
      table(['请求时间','操作','文件'],events.map(event=>[event.at,event.label,event.target]),
        {message:'当前标签页尚无导出操作'}));
  }
  function appendEvent(label,target) {
    events.unshift({at:new Date().toISOString(),label,target});
    if(events.length>50)events.length=50;
    drawHistory();
  }
  function updateSelection(record) {
    selected=record;
    try {
      sessionStorage.setItem(storageKey,JSON.stringify({artifact:record?.id,query:q.value,model:models.value,role:roles.value}));
    } catch { /* The library still works without session storage. */ }
    sequence++;
    preview.replaceChildren();
    if(!record) {
      info.replaceChildren(text('未选择成果。'));
      provenance.replaceChildren(text('未选择成果。'));
      actions.replaceChildren();
      return;
    }
    const sourceValues=[['文件',filename(record)],['用途',record.role],['模型',record.model_id],['生成任务',record.job_id],
      ['数据种类',record.data_kind],['坐标域',record.coordinate_domain],['单位',record.units],['字节数',record.size_bytes],['SHA-256',record.sha256]];
    info.replaceChildren(kv(sourceValues.slice(0,4)));
    provenance.replaceChildren(kv(sourceValues),btn('查看生成任务',()=>ctx.next('v4/44',{job:record.job_id,tab:'list',status:'all'})));
    const link=downloadLink(ctx,'导出选中项',endpoint(record),{project_id:ctx.project.id,verify:1},filename(record).split('/').at(-1));
    link.addEventListener('click',()=>appendEvent('请求下载',filename(record)));
    const mayPreview=/\.(?:json|csv|txt|log|md)$/i.test(filename(record))&&record.size_bytes<=previewLimit;
    const metadata={
      ...Object.fromEntries(columns.map(name=>[name,record[name]??null])),
      project_id:record.project_id??ctx.project.id, relative_path:filename(record),
      coordinate_domain:record.coordinate_domain??null, units:record.units??null,
    };
    actions.replaceChildren(link,btn('导出登记元数据',()=>{
      exportJSON('成果记录-'+record.id,metadata);
      appendEvent('生成元数据 JSON',filename(record));
    }),btn('预览登记文件',()=>loadPreview(record),{disabled:!mayPreview,
      title:mayPreview?'预览小型登记文本':'可预览不超过 128 KiB 的文本文件'}));
  }
  async function loadPreview(record) {
    const request=++sequence;
    preview.replaceChildren(text('正在读取已登记文件…'));
    try {
      const response=await fetch(ctx.url(endpoint(record),{project_id:ctx.project.id,preview:1}),{signal:ctx.signal});
      if(!response.ok)throw Error(`登记文件读取失败（HTTP ${response.status}）`);
      const bytes=await response.arrayBuffer();
      if(bytes.byteLength!==record.size_bytes)throw Error('登记成果长度与文件不一致');
      if(request===sequence&&!ctx.signal.aborted)preview.replaceChildren(el('pre',{class:'jsonbox'},new TextDecoder().decode(bytes)));
    } catch(error) {
      if(request===sequence&&!ctx.signal.aborted)preview.replaceChildren(empty('登记文件预览失败',why(error)));
    }
  }
  function draw() {
    const term=q.value.trim().toLowerCase();
    filtered=records.filter(record=>(!models.value||record.model_id===models.value)&&(!roles.value||record.role===roles.value)
      &&[filename(record),record.role,record.job_id,record.sha256].join(' ').toLowerCase().includes(term));
    updateSelection(filtered.find(record=>record.id===selected?.id)??filtered[0]);
    list.replaceChildren(table(['登记文件','用途','来源任务','体积'],filtered.map(record=>[
      btn(filename(record),()=>updateSelection(record),{kind:'mini'}),record.role,record.job_id,`${fmt(record.size_bytes)} B`
    ]),{message:'当前筛选没有已发布成果'}));
    summary.replaceChildren(kv([['项目',ctx.project.name],['登记成果',records.length],['当前筛选',filtered.length]]),
      btn('导出当前索引',()=>{
        exportCSV('成果索引',columns,filtered.map(record=>columns.map(name=>name==='relative_path'?filename(record):record[name])));
        appendEvent('生成索引 CSV','成果索引.csv');
      },{disabled:!filtered.length}));
  }
  draw();
  drawHistory();
  return {body:stack(list,preview),side:stack(field('筛选',q),field('模型',models),field('成果类型',roles),info),
    actions:[actions],resultTabs:{'文件清单':summary,'来源记录':provenance,'导出历史':history},status:'已发布成果'};
}
