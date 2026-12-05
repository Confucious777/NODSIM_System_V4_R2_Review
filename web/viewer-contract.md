# NODSIM 离线三维视窗接口

从本机 HTTP 服务提供 `web/` 下的 ES 模块和样式。入口自动加载同目录资源，使用 WebGL 2。主应用只需导入入口模块，并为容器分配宽度和高度。每次挂载独立拥有交互、图形资源和事件。

```js
import { mountViewer } from './viewer.js';
const viewer = mountViewer(container, scene, {
  state: savedState,
  compareScene,                       // 可选，同坐标域、同 ROI 的第二份场景
  onPick(hit) { showObject(hit); },
  onBoxSelect(hits) { showSelection(hits); },
  onChange(state) { saveView(state); }
});
// viewer.setScene(nextScene);          // 清除选择。相同空间范围保留相机
// viewer.setScene(nextScene, other);   // 更新两幅图。传 null 移除对比
// viewer.setState(savedState);        // 局部更新或恢复 getState() 的 JSON
// viewer.exportPNG();                 // 同步返回白底 PNG data URL
// await viewer.exportPNG({as:'blob', scale:2});
// viewer.destroy();                   // 可重复调用
```

## 场景和坐标

`scene.layers` 是有序数组。每层 `name` 是场景内唯一的稳定名称。`primitive` 为 `points`、`lines`、`triangles`，每个图元分别占 1、2、3 个连续顶点。`xyz` 为平坦数值数组或 TypedArray。线段端点和三角形顶点按图元展开。`ids[i]` 是第 i 个图元的**原始**数值或字符串 ID，允许 0 和重复 ID。相同标签的多个真实三角面可共享 ID。省略 `ids` 的图层只供显示。`colors` 为逐顶点 RGB，长度等于 `xyz.length`，分量为 0…1。`color` 为单层十六进制颜色。另可指定 `kind`、`namespace`、`visible`、`opacity`、`pointSize`（CSS 像素）。未给颜色时使用规范分类色。调用方在换场景前应保持传入数组只读。

- 默认三个分量保留输入顺序 `XL, IL, k`。渲染只翻转垂向显示，k 增大向下。输入已是 `XL, IL, −k` 时请设 `scene.zMode = 'negative-k'`。`'native-k'` 表示原始 k，`'up'` 表示普通笛卡尔 z 向上。视窗先读 `zMode`，其次读交接数据的 `xyz_order` 和 `k_positive`。缺少约定时，全非正且含负 z 的索引场景按 `negative-k` 解释，其余按 `native-k`。有符号物理坐标请显式设 `up`。`scene.axes = ['X','Y','Z']` 可覆盖标签。轴值、单位和时深关系取自调用方的坐标约定。
- `domain` 可为字符串或带 `id` / `name` 的对象。`roi` 可置于场景或域对象。数据中心已有的 `full`、`central`、`fault_track`、`cave_peak` 模型也可从 `__baseline` 或 `__block16` 版本标识关联 ROI。比较两个不同场景须能确定同一空间域和同一 ROI（全区可填 `full`），并保持三个轴及 z 约定一致。相机及 XYZ 剖切在两视图间共享，图层过滤独立。同一个场景对象可以直接双视对照。
- `source`、`counts` 原样来自调用方。界面分别列出提交绘制的图元数、载入数和提供的来源统计。显示步长只影响绘制和拾取，原序号、原 ID 以及来源总量保留。提交数在精确的片元剖切、遮挡及屏幕裁剪之前计数。
- 可选 `scene.legend = {label, unit, min, max, stops:[颜色,...]}` 描述与 `colors` 对齐的连续色标。多个色标可用 `scene.legends` 数组。项目动态场使用实际传入的 `p_range`、`q_range` 和无量纲标记，地震剖面使用对应属性的 `display_range`。缺少范围时显示图层图例。面标签、共享面及属性由数据提供方从原数组构建。拾取归属以被命中的图元 ID 为准。

## 相机、筛选与持久化

`getState()` 返回可直接 JSON 序列化的独立快照。`setState(patch)` 合并以下字段。`options.state` 使用同一结构。`onChange` 在交互或程序改变状态后按动画帧合并通知。调用方可用本地存储或项目配置持久化，工具栏也可导出或导入 JSON。

```js
{
  version: 1,
  camera: {target: [x,y,z], yaw, pitch, span}, // 原坐标中心，弧度，正交短边跨度
  clip: {x:[null,null], y:[null,null], z:[null,null]}, // 包含端点，null 表示开放
  layers: { [layerName]: {visible:true, opacity:1, stride:1} },
  compareLayers: {}, split:false, axes:true
}
```

轨道旋转以 z 为垂向。左拖旋转，右拖/中拖或 Shift+左拖平移，滚轮以光标为中心缩放，双指缩放/平移。顶视图中 XL 朝右、IL 朝上。正视与侧视保留垂向。适配按可见层与当前剖切范围取景，复位恢复全场景初始斜视和开放剖切。两幅对照图共用同一台正交相机。场景或筛选变化时清除选择。方向轴和浅色线框表示载入数据的坐标方向与范围。按图层合成半透明图元，图层内沿输入次序混合。

## 拾取、框选与导出

单击返回最前方可见图元的原 ID。空白单击清除选择。`onPick` 在单击命中或按 ID 成功定位时调用。`method` 可取 `pick`、`box` 或 `search`。回调为 `{id,kind,namespace,layer,position,primitive,primitiveIndex,view,nativeK,source}`，其中 `position` 为原始 xyz，`primitiveIndex` 为输入层内 0 起图元序号，`view` 为 `'primary'` 或 `'compare'`。点返回原顶点，线返回命中位置在线段上的投影。沿视线方向的线段返回剖切后离相机最近的端点。三角形返回命中位置的重心插值。`nativeK` 在 `up` 模式为 `null`。拾取使用带深度的 GPU ID 缓冲，透明度为 0 或关闭的层不可选。

选择“框选”或按住 Alt 后拖框，在起始视图内选取框中实际通过深度及剖切测试的对象。`onBoxSelect(hits)` 按 `(layer,kind,namespace,id)` 去重，每个对象包含一个实际命中的图元和位置。“查找 ID”定位载入层中的原始 ID，按名称选层后用当前剖切范围内的实际图元定位。ID 已载入但被筛选排除时，界面显示原因。工具栏支持导出 PNG 和相机/过滤 JSON。`exportPNG({scale:1|2|3|4, as:'dataURL'|'blob'})` 以当前构图重新绘制，包含视图名、方向轴、图例和来源信息。与容器关联的资源、监听器、尺寸观察器、GPU 缓冲及拾取目标在 `destroy()` 释放。WebGL 不可用或上下文丢失时显示原因。恢复上下文后按当前状态重建。

## 本机浏览器验证 · 2026-12-02

全区测量读取 V1.3 交接包 `03_static_network/network.vtp` 的原始顶点、节点 ID、类型和线端点，并与 `edges.npz` 的 flow、exchange 两组端点逐行比对。浏览器按类型批量提交全部 355,572 个节点与 293,491 条边，显示步长为 1。

| 项目 | 实测 |
| --- | --- |
| 环境 | Windows，Chrome 158 无头模式，ANGLE / D3D11，RTX 4070 SUPER，i9-13900KF |
| 尺寸 | 浏览器 1366 × 768，绘图区 1091 × 523，DPR 1 |
| 全量首帧 | 本次 57.3 ms，从传入已解析的 TypedArray 到 GPU 绘制与同步像素读回完成 |
| 旋转 | 连续改变相机 20 帧，每帧同步读回，短测均值 175.7 帧/秒 |
| 内存 | 浏览器报告 JS 已用堆约 61.0 MiB。该口径只统计 JS 堆 |
| 原始对象与资源恢复 | 按 ID 定位 `flow:137461`，主动释放并恢复 WebGL 上下文后重绘通过，WebGL 错误码为 0 |

独立验收页在本机回环地址运行，使用标明为合成的测试场景。覆盖点、边、三角面遮挡拾取，原始坐标插值，正 k 与 −k 正视方向，裁剪后的端视线段，大坐标偏移，跨批次 32 位拾取，框选重复 ID 去重，不透明度与 PNG 像素，配置 JSON 保存和导入，同域双图与 ROI 门禁，鼠标和双指导航，1366 × 768 和 1920 × 1080 尺寸，销毁及重新挂载。独立验收页和输入仅在临时测试目录使用。
