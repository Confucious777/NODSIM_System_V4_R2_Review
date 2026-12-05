/** NDG1 positions/colours retain GPU-native 32-bit precision; source queries retain original values. */
export function decodeScene(buffer) {
  const view = new DataView(buffer);
  if (view.byteLength < 8 || view.getUint32(0, false) !== 0x4e444731) throw new Error('三维数据包格式错误');
  const headerSize = view.getUint32(4, true);
  const payload = 8 + Math.ceil(headerSize / 4) * 4;
  if (payload > buffer.byteLength) throw new Error('三维数据包截断');
  const scene = JSON.parse(new TextDecoder().decode(new Uint8Array(buffer, 8, headerSize)));
  for (const layer of scene.layers) {
    for (const [key, entry] of Object.entries(layer._arrays)) {
      if (entry.offset < 0 || entry.length < 0 || payload + entry.offset + entry.length * 4 > buffer.byteLength) throw new Error('无效数组长度');
      const ArrayType = entry.type === 'i32' ? Int32Array : Float32Array;
      layer[key] = new ArrayType(buffer, payload + entry.offset, entry.length);
    }
    delete layer._arrays;
  }
  return scene;
}
