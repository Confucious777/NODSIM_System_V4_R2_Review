import { btn, div, empty, loading, text, why } from './ui-core.js';
import { tokens } from './v3-tokens.js';

let scriptReady;
function loadRenderer() {
  if (window.Plotly) return Promise.resolve(window.Plotly);
  scriptReady ??= new Promise((resolve,reject) => {
    const script = document.createElement('script');
    script.src='/assets/vendor/plotly.min.js';
    script.onload=()=>window.Plotly ? resolve(window.Plotly) : reject(Error('未找到体渲染组件'));
    script.onerror=()=>{script.remove();reject(Error('体渲染组件读取失败'));};
    document.head.append(script);
  }).catch(error=>{scriptReady=null;throw error;});
  return scriptReady;
}

export function volumeViewer(ctx, volume, opacity, onPick) {
  if (!volume.in_range_count) return empty('取值区间内没有采样值','可调整阈值或切回剖面。');
  const box=div('v3-volume-box');
  const host=div('v3-volume-canvas',loading('正在生成三维等值面…'));
  host.setAttribute('aria-label','地震属性体渲染');
  const status=text(`${volume.candidate_count.toLocaleString()} 个原生索引采样点 · ${volume.source}`);
  let engine;
  const fit=btn('复位体渲染视角',()=>engine?.relayout(host,{'scene.camera':{eye:{x:1.55,y:1.5,z:1.12}}}));
  box.append(fit,host,status);
  const observer=new ResizeObserver(async()=>{
    observer.disconnect();
    try {
      engine=await loadRenderer();
      if(ctx.signal.aborted) return;
      const x=[],y=[],z=[];
      for(const [il,xl,k] of volume.positions) {x.push(xl);y.push(il);z.push(k);}
      const [isomin,isomax]=volume.range;
      const colors=tokens.continuous.seismic;
      const trace={type:'volume',x,y,z,value:volume.values,isomin,isomax,opacity:.04+.14*opacity,
        colorscale:colors.map((color,i)=>[i/(colors.length-1),color]),surface:{count:11},
        caps:{x:{show:false},y:{show:false},z:{show:false}}, colorbar:{title:'属性原值'},
        hovertemplate:'XL %{x}<br>IL %{y}<br>k %{z}<br>LOD %{value:.5g}<extra></extra>'};
      host.replaceChildren();
      await engine.newPlot(host,[trace],{margin:{l:0,r:8,t:4,b:0},paper_bgcolor:tokens.backgrounds.default,
        scene:{xaxis:{title:'XL'},yaxis:{title:'IL'},zaxis:{title:'k',autorange:'reversed'},aspectmode:'data'}},
        {responsive:true,displaylogo:false,scrollZoom:false,toImageButtonOptions:{format:'png',filename:'地震属性体',scale:2}});
      if(ctx.signal.aborted) {engine.purge(host);return;}
      host.on('plotly_click',event=>{
        const point=event.points?.[0];
        if(point&&Number.isInteger(point.pointNumber)) {
          const original=volume.positions[point.pointNumber];
          if(original)onPick(original);
        }
      });
    } catch(error) {if(!ctx.signal.aborted)host.replaceChildren(empty('体渲染失败',why(error)));}
  });
  observer.observe(host);
  ctx.onDispose(()=>{observer.disconnect();if(host._fullLayout)engine?.purge(host);});
  return box;
}
