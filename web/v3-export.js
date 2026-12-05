// PNG pHYs stores pixels per metre. Insert it before IDAT and preserve all other chunks.
export async function setPngResolution(blob, dpi) {
  const data = new Uint8Array(await blob.arrayBuffer());
  const view = new DataView(data.buffer);
  if (data.length < 33 || view.getUint32(0) !== 0x89504e47 || view.getUint32(4) !== 0x0d0a1a0a) throw Error('PNG 文件结构无效');
  const chunk = new Uint8Array(21);
  const meta = new DataView(chunk.buffer);
  meta.setUint32(0,9);
  chunk.set([112,72,89,115],4);
  const density = Math.round(dpi / .0254);
  meta.setUint32(8,density);
  meta.setUint32(12,density);
  chunk[16]=1;
  let crc=0xffffffff;
  for(const byte of chunk.subarray(4,17)) {
    crc ^= byte;
    for(let i=0;i<8;i++) crc=(crc>>>1)^((crc&1)?0xedb88320:0);
  }
  meta.setUint32(17,(crc ^ 0xffffffff)>>>0);
  const output=[data.subarray(0,8)];
  let inserted=false;
  for(let offset=8;offset+12<=data.length;) {
    const size=view.getUint32(offset)+12;
    if(offset+size>data.length)throw Error('PNG 文件数据块不完整');
    const type=view.getUint32(offset+4);
    if(type===0x49444154&&!inserted) {output.push(chunk);inserted=true;}
    if(type!==0x70485973)output.push(data.subarray(offset,offset+size));
    offset+=size;
  }
  if(!inserted)throw Error('PNG 图像数据为空');
  return new Blob(output,{type:'image/png'});
}

export function printSvg(svg,title) {
  const preview=window.open('','_blank');
  if(!preview) throw Error('浏览器未允许打开打印视图');
  const d=preview.document;
  d.title=title;
  const css=d.createElement('style');
  css.textContent = `
    @page { size: A4 landscape; margin: 12mm; }
    body { margin: 0; }
    svg { display: block; width: 100%; height: auto; }
    button { padding: 8px; margin-bottom: 12px; }
    @media print {
      button { display: none; }
      svg { max-height: 184mm; break-inside: avoid; }
    }
  `;
  d.head.append(css);
  const print=d.createElement('button');
  print.textContent='打印／另存为 PDF';
  print.onclick=()=>preview.print();
  d.body.replaceChildren(print,d.importNode(svg,true));
  preview.opener=null;
}

export async function svgToPng(svg, dpi, {maxSide=Infinity}={}) {
  const {width,height}=svg.viewBox.baseVal;
  if(!width||!height)throw Error('图件缺少有效的显示范围');
  const source=new Blob([new XMLSerializer().serializeToString(svg)],{type:'image/svg+xml'});
  const url=URL.createObjectURL(source);
  try {
    const image=new Image();
    await new Promise((resolve,reject)=>{
      image.onload=resolve;
      image.onerror=()=>reject(Error('无法读取矢量图件'));
      image.src=url;
    });
    const canvas=svg.ownerDocument.createElement('canvas');
    const scale=Math.min(dpi/96,maxSide/Math.max(width,height));
    canvas.width=Math.max(1,Math.round(width*scale));
    canvas.height=Math.max(1,Math.round(height*scale));
    canvas.getContext('2d').drawImage(image,0,0,canvas.width,canvas.height);
    const png=await new Promise(resolve=>canvas.toBlob(resolve,'image/png'));
    if(!png)throw Error('无法生成 PNG');
    return await setPngResolution(png,dpi);
  } finally {
    URL.revokeObjectURL(url);
  }
}
