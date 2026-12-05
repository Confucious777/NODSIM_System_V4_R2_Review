# NODSIM 主工作台接口

## 页面与截图入口

从平台启动的本机 HTTP 地址打开以下路径。每个页面均可直接进入、刷新或使用浏览器前进与后退。截图使用相同路由，建议核对 1366 × 768 和 1920 × 1080 两种视口。

| 顺序 | 页面 | 路由 |
| --- | --- | --- |
| 01 | 项目概览 | `/#overview` |
| 02 | 数据与地震属性 | `/#seismic` |
| 03 | 基本单元提取 | `/#units` |
| 04 | 连接关系查询 | `/#contacts` |
| 05 | 三维模型工作台 | `/#model` |
| 06 | 网络分块与降阶 | `/#reduction` |
| 07 | 物理参数与正演 | `/#simulation` |
| 08 | 历史拟合 | `/#history` |
| 09 | 动态分析与优化 | `/#dynamic` |
| 10 | 计算任务与成果 | `/#jobs` |

`/?project_id=yingmai#overview` 可指定项目。未指定时恢复标签页上次的项目，首次打开优先使用 `yingmai`。页面标签、图层和控件均为原生 HTML、CSS、ES 模块。科学图表从数值记录绘制。部署时从同源提供整个 `web/` 目录。

## 项目和版本

- 项目列表、引擎注册表分别来自 `GET /api/v1/projects` 和 `/api/v1/capabilities`。项目内读取 `models`、`assets`、`scopes`、`scenarios`、`configs`、`results`，列表均使用 `items`。
- 项目创建可提交 `{name,description}` 或附带 `import_from:"yingmai"`。项目 ZIP 导入向 `POST /api/v1/projects/import` 发送 `application/zip` 原始文件，服务端返回新项目 ID。导出使用 `GET /api/v1/projects/{id}/export`。
- `PATCH /api/v1/projects/{id}` 保存名称、说明或归档状态。工程 CSV 向项目 `assets` 提交 `{name,role,unit,content}`。表头与单位从 `/engineering/templates` 读取，UTF-8 文本上限为 4 MiB。可核对来源引用、原件 SHA-256 和质控记录。
- 项目、研究域及模型切换使当前视图与选择失效，取消进行中的页面读取并释放视窗。源数据请求包含 `project_id`。科研数据的 `409` 及 `blockers` 显示在当前项目页面。项目中的模型或任务引用均从当前项目清单获取。
- 科研工作台使用 `model_version_id` 指定业务版本。`model` 是数组的来源命名空间，如 `fault_track__block16`。接口详情见 `datahub/CONTRACT.md`。由任务发布的派生模型在成果页打开其独立文件。视图配置以新版本写入项目 `configs`，可按模块、模型和研究域恢复。工程参数配置另按引擎与模型绑定。

## 三维与数字图表

- `GET /api/v1/data/scene?view=…&project_id=…&format=ndg1` 支持 `network`、`seismic`、`units`、`contacts`、`fine`、`coarse`、`dynamic`。成功的 `application/vnd.nodsim.geometry` 经 `scene-wire.js` 的 `decodeScene(ArrayBuffer)` 解码。兼容 JSON 成功响应，错误响应按 JSON 解析。
- 页面向 `mountViewer(container,scene,{onPick,onChange,state,…})` 传入实际场景。对象键为模型＋节点编号或模型＋边类型＋边编号。三向数据保持原生 IL / XL / k，图元位置使用 XL / IL / k。图层、剖切、相机、框选及 PNG 导出由视窗组件提供。
- 地震页取 `/data/slice`、`histogram`、`point`。辅助切片按返回的行列坐标定位原值。任意切片选择受属性体 `arbitrary` 状态约束。单元页按 `/data/voxel` 查询同址原始属性、掩膜、分类与归属，并可分页查看 `/data/ownership` 返回的精确坐标。连接页按同一 `model,id` 查询接触面和端点，拾取共享面使用 `/data/face`。模型页的完整图分页查询独立于显示预算。
- 分块页按同一 ROI 读取 fine / coarse 并同步相机。点击节点可查看对照模型的同址标签交集。单相试验指标按 ROI、轴、工况、分块与交换比筛选。动态页使用已登记 `times`、`node_pressure_star` 与 `edge_flux_star`。p*、q*、t* 均为无量纲量。
- 正演和拟合读取已登记的合成 `well` / `history` 源表，或同项目已发布的 `well_series` / `history_series`。按井、控制状态或时间窗筛选，缺测断线。曲线支持指向读数、键盘左右定位和 CSV / SVG 导出。现场门禁取 `GET /models/{id}/gate`。

## 任务与成果

向 `POST /api/v1/jobs` 传入 `project_id`、`model_id`、`operation`、`engine_id`、`parameters`。引擎和参数范围来自注册表。英买基线的合成运行解析到 `yingmai-synthetic`，真实索引试验解析到 `yingmai-static`。复制项目按其模型清单解析独立 ID。

任务页通过 `GET /jobs?project_id=…`、`GET /jobs/{id}` 和 `GET /jobs/{id}/events?after_seq=…` 轮询。进度缺失时显示引擎未报告百分比，重试和取消分别使用 `POST /jobs/{id}/retry`、`POST /jobs/{id}/cancel`。离开任务页面后，服务端继续执行。

成功任务通过 `/jobs/{id}/manifest` 与 `/jobs/{id}/artifacts` 展示来源、版本、单位、摘要与文件。文件下载使用 `/artifacts/{id}/download`。**打开计算结果** 在新标签页进入 `/result.html?job=<id>`。

## 主界面文件

| 文件 | 职责 |
| --- | --- |
| `index.html`、`app.css`、`app.js` | 统一壳层、响应式布局、路由、项目切换与读取生命周期 |
| `ui-core.js`、`ui-workspace.js` | DOM 安全控件、接口请求、任务表单、配置版本与视窗生命周期 |
| `ui-viewer-bridge.js` | 接入独立交付的 `viewer.js` |
| `ui-plots.js`、`ui-tabular.js` | 数值曲线、直方图、采样切片、工程表预览与导出 |
| `ui-management.js`、`ui-jobs.js` | 项目、工程资料、版本、后台任务和成果 |
| `ui-seismic.js`、`ui-spatial.js` | 地震属性、单元、接触面及完整图查询 |
| `ui-analysis.js`、`ui-series.js` | 分块、单相状态、合成正演与历史拟合 |

## V2 页面和浏览器验收定位

十个原有路由与登录入口沿用 V1。V2 配置与能力登记独立读取 `/v2/config-schema`、`/v2/capabilities` 和 `/projects/{id}/v2-configs`。任务页继续提供 V1 后台任务和成果档案。

| 功能 | 浏览器验收定位 |
| --- | --- |
| 项目及模块准备 | 任一页面 `#v2-preparation > summary`（`V2 配置与算法状态`），展开后点 `新建 V2 配置`。对话框标签为 `V2 配置名称`、`V2 配置类型`、`V2 配置模型版本`、`V2 配置数据类型`、`V2 配置参数 JSON`，提交按钮 `保存 V2 配置`。展开 `配置输入资产` 后，复选框名称为 `{资产名称} · {用途}`。 |
| 工作流 | `#jobs` 的 `工作流` 标签页，容器 `#v2-workflows`。`提交工作流` 打开对话框，默认包含资料检查阶段。定位 `工作流 ID`，按需要选择 `工作流数据类型`、`工作流模型版本` 或用 `工作流阶段类型` 和 `添加阶段` 配置下游。选登记资产后点击 `运行工作流`。 |
| 状态、取消及重试 | 按工作流 ID 选择记录，见 `阶段依赖与运行记录` 和 `工作流事件`。动作按钮为 `取消工作流`、`重试工作流`。重试沿用不可变快照，由服务端登记新 attempt。仅含延期算法的门禁阻塞没有可重试的阶段。 |
| 成果 | `查看成果 qc_report` 展开实际报告，`下载成果 qc_report` 下载登记原件，`导出工作流记录` 输出工作流、事件和成果记录。`#jobs` 的 `项目导出` 标签页提供 `下载 V2 项目 ZIP`。 |
| 手工编辑 | `#model` 完整源模型区的 `#v2-edit-model`（`编辑模型`）。选中图对象后可点 `编辑所选对象`。对话框 `#v2-model-editor`，名称 `模型手工编辑`。点 `创建编辑草稿`，选择 `编辑操作` 并填对象 ID、`编辑原因`、`编辑证据`，点 `添加操作`、`预览编辑`，核对 `#v2-edit-preview`，再点 `提交模型版本`。 |
| 版本和来源 | 提交后使用 `选择新版本` 或顶部 `当前模型版本`。`模型编辑来源与版本映射` 可查版本链及所有权映射。未提交草稿可按 ID 使用 `载入编辑草稿`，或点 `取消编辑草稿`。 |

工作流通过 `GET /workflows/templates` 取得阶段定义，`POST /workflows` 提交，`GET /workflows?project_id=…`、`GET /workflows/{id}` 和 `GET /workflows/{id}/events?after_seq=…` 追踪。动作使用 `POST /workflows/{id}/cancel` 和 `POST /workflows/{id}/resume`，均发送 `{}`。`GET /workflows/{id}/export` 提供已校验的报告内容。登记原件使用 `/workflows/{id}/artifacts/{artifact_id}/download`。资料检查走 `platform.asset_qc`。延期科学阶段使用服务端模板指定的预留引擎并显示门禁。

编辑通过 `GET /models/{id}/edit-source` 获取命名空间和基线摘要。`POST /models/{id}/edit-drafts` 建立草稿，`GET /edit-drafts/{id}` 载入。`POST /edit-drafts/{id}/preview` 发送 `{operations}`，`POST /edit-drafts/{id}/commit` 仅提交预览返回的 `expected_hash`。取消使用 `POST /edit-drafts/{id}/cancel`。`GET /models/{id}/edit-history`、`GET /models/{id}/mappings` 读取版本和所有权。以上编辑接口附 `project_id`。派生模型用 `edit_namespace` 和 `model_version_id` 访问原三维场景及对象查询接口。
