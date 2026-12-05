// Read published v1 artifacts from servers that expose only manifest/download endpoints.
// This also verifies hashes before constructing the view. Application results are never substituted.
async function readFile(file) {
  const res=await fetch(file.download_url); if(!res.ok) throw Error(`读取计算文件失败 ${res.status}`);
  const bytes=await res.arrayBuffer();
  const hash=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes)),b=>b.toString(16).padStart(2,'0')).join('');
  if(hash!==file.sha256)throw Error('已发布文件摘要不符');return bytes;
}
const text=buf=>new TextDecoder().decode(buf);
function csv(buffer){
  const rows=[];let row=[],cell='',quoted=false;const s=text(buffer).replace(/^\uFEFF/,'');
  for(let i=0;i<s.length;i++){const ch=s[i];if(ch==='"'){if(quoted && s[i+1]==='"'){cell+='"';i++;}else quoted=!quoted;}else if(ch===','&&!quoted){row.push(cell);cell='';}else if(ch==='\n'&&!quoted){row.push(cell.replace(/\r$/,''));rows.push(row);row=[];cell='';}else cell+=ch;}
  if(row.length||cell){row.push(cell.replace(/\r$/,''));rows.push(row);}const head=rows.shift()||[];
  return rows.map(values=>Object.fromEntries(head.map((k,i)=>{const v=values[i];return [k,v===''||v==null?null:Number.isFinite(+v)?+v:v];})));
}
const colours={C:'#00A087',F:'#D9854F',M:'#4C9BC4',flow:'#C18B5B',exchange:'#5C9BB8'};
export async function publishedView(endpoint){
  async function get(url){const res=await fetch(url);const value=await res.json();if(!res.ok)throw Error(value.message);return value;}
  const [job,m,files]=await Promise.all([get(endpoint),get(endpoint+'/manifest'),get(endpoint+'/artifacts')]);const entries=Object.fromEntries(files.items.map(f=>[f.role,f]));
  const v={job_id:job.id,operation:job.operation,model_id:job.model_id,engine_id:job.engine_id,data_kind:m.data_kind,metrics:m.metrics,kind:'metrics'};
  if(entries.topology_metrics)v.kind='topology';
  if(entries.history_series||entries.well_series){v.kind='series';v.series_type=entries.history_series?'history_series':'well_series';v.rows=csv(await readFile(entries[v.series_type]));}
  if(entries.nodes?.relative_path.endsWith('.csv') && entries.edges?.relative_path.endsWith('.csv')){
    const nodes=csv(await readFile(entries.nodes)),edges=csv(await readFile(entries.edges)),byId=new Map(nodes.map(n=>[n.node_id,n]));const layers=[],details={};const xyz=n=>[n.xl_mean,n.il_mean,n.k_mean];
    for(const k of new Set(nodes.map(n=>n.node_type))){const ns=nodes.filter(n=>n.node_type===k);layers.push({name:k,kind:'node',namespace:job.id,primitive:'points',xyz:ns.flatMap(xyz),ids:ns.map(n=>n.node_id),color:colours[k]});ns.forEach(n=>{details[n.node_id]=n;});}
    for(const k of ['flow','exchange']){const es=edges.filter(e=>e.edge_type===k);const ids=es.map((e,i)=>k+':'+(i+1));layers.push({name:k,kind:'edge',namespace:job.id,primitive:'lines',xyz:es.flatMap(e=>[...xyz(byId.get(e.src_id)),...xyz(byId.get(e.dst_id))]),ids,color:colours[k]});es.forEach((e,i)=>details[ids[i]]=e);}
    Object.assign(v,{kind:'geometry',details,scene:{domain:'native_index',zMode:'native-k',axes:['XL','IL','k'],roi:'roi24',source:job.id,counts:{nodes:nodes.length,edges:edges.length},layers}});
  }
  return v;
}
