import { exportCSV, fmt, saveFile } from './ui-core.js';

export function exportDynamicNodeCSV(metadata, frames) {
  const published = frames.find(Boolean);
  const {scene, objects} = published;
  const headers = [
    '节点ID', '介质', ...scene.axes, '坐标域', '坐标状态', '来源任务', '模型版本',
    '项目', '网络SHA256', '步序', '时间_d',
    ...metadata.fields.map(field => `${field.key}_${field.unit ?? (field.key === 'pressure' ? 'MPa' : '1')}`),
  ];
  const rows = [];
  for (const layer of scene.layers) {
    if (layer.primitive !== 'points') continue;
    for (const [index, id] of layer.ids.entries()) {
      const object = objects[id];
      if (!Number.isSafeInteger(object?.id)) continue;
      rows.push([
        id, object.role, ...layer.xyz.slice(index * 3, index * 3 + 3), scene.domain,
        metadata.coordinate_status, metadata.job_id, metadata.model_id, metadata.project_id,
        metadata.network_sha256, metadata.step, metadata.day,
        ...metadata.fields.map((field, fieldIndex) => frames[fieldIndex]?.objects[id]?.[field.key] ?? null),
      ]);
    }
  }
  exportCSV(`NODSIM 动态节点-${metadata.job_id}-${metadata.step}`, headers, rows);
}

export async function exportDynamicComparison(viewers, metadata) {
  const uploads = await Promise.allSettled(viewers.map(async viewer => viewer
    ? createImageBitmap(await viewer.exportPNG({as: 'blob', scale: 2})) : null));
  const images = uploads.map(result => result.status === 'fulfilled' ? result.value : null);
  try {
    const failed = uploads.find(result => result.status === 'rejected');
    if (failed) throw failed.reason;
    const width = Math.max(480, ...images.map(image => image?.width ?? 0));
    const height = Math.max(300, ...images.map(image => image?.height ?? 0));
    const columns = metadata.layout === 'single' ? 1 : 2;
    const rows = Math.ceil(metadata.fields.length / columns);
    const padding = 28;
    const header = 108;
    const caption = 46;
    const canvas = document.createElement('canvas');
    canvas.width = (width + padding) * columns + padding;
    canvas.height = header + (height + caption + padding) * rows + padding;
    const context = canvas.getContext('2d');
    context.fillStyle = '#fff';
    context.fillRect(0, 0, canvas.width, canvas.height);
    context.fillStyle = '#172d40';
    context.font = 'bold 28px Arial, Microsoft YaHei';
    context.fillText(`${fmt(metadata.day)} d  ·  第 ${metadata.step} 步`, padding, 42);
    context.font = '20px Arial, Microsoft YaHei';
    context.fillText(`${metadata.model_id}  ·  ${metadata.job_id}`, padding, 79, canvas.width - 2 * padding);
    metadata.fields.forEach((field, index) => {
      const x = padding + (index % columns) * (width + padding);
      const y = header + Math.floor(index / columns) * (height + caption + padding);
      const image = images[index];
      const range = field.range ? `  ·  ${field.range.map(value => fmt(value)).join(' – ')}` : '';
      context.fillStyle = '#172d40';
      context.fillText(`${field.label}${field.unit ? ` (${field.unit})` : ''}${range}`, x, y + 28, width);
      if (image) {
        context.drawImage(image, x, y + caption);
      } else {
        context.fillStyle = '#edf2f6';
        context.fillRect(x, y + caption, width, height);
        context.fillStyle = '#40566b';
        context.fillText('该变量缺失', x + padding, y + caption + 44);
      }
    });
    const raster = await new Promise((resolve, reject) => canvas.toBlob(
      blob => blob ? resolve(blob) : reject(Error('对比图编码失败')), 'image/png'));
    saveFile(`NODSIM 动态对比 - ${metadata.job_id} - ${metadata.step}.png`, raster, 'image/png');
  } finally {
    images.forEach(image => image?.close());
  }
}
