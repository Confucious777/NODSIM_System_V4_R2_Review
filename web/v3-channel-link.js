import { btn, empty, text } from './ui-core.js';
export async function channelView(ctx) {
  const back=btn('返回节点网络',()=>ctx.update({channel:false}));
  if(ctx.model?.id==='yingmai-s04-prior-4ca3eaa0f98c') {
    const demo=await fetch('/yingmai-channel-data.js',{method:'HEAD',signal:ctx.signal});
    if(demo.ok) {
      const {channelWorkbench}=await import('./ui-model-channels.js');
      return {body:channelWorkbench(ctx),actions:[back],results:text('候选井对 · 来源为英买地震解释体素和已登记井轨迹。')};
    }
  }
  return {body:empty('当前版本没有登记井间通道图件','可返回节点网络查看此版本的已登记连接。'),actions:[back]};
}
