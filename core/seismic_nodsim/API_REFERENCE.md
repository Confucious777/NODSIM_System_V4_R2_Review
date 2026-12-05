# 程序接口

## 建网和地震数据

| 入口 | 输入和输出 | 单位与错误 |
|---|---|---|
| `nodsim_builder.seismic_io.CacheCatalog(index)` | 接收 `索引.json` 路径。`cube_info(name)` 返回该属性元数据，`open_cube(name)` 返回只读 `numpy.memmap`，轴是 Inline 偏移、Crossline 偏移、原样点。 | 体素原始属性值保留原编码。缺属性为 `KeyError`，相对路径越界、形状或 dtype 变化为 `ValueError`。 |
| `nodsim_builder.segy_words.iter_trace_blocks(path,start_trace=0,stop_trace=None,block_traces=8192)` | 迭代 `(首道索引, 240 字节道头 uint8 矩阵, float64 样点矩阵)`。 | 索引从 0 开始，结束道位排除。布局不兼容用 `ValueError`，超出文件用 `EOFError`。 |
| `nodsim_builder.seismic_io.create_cache(source_dir,audit_json,cache_dir)` | 从八份已审计 SEG-Y 建立逐样点核验后的 NPY 缓存，返回索引 `Path`。 | 文件校验值、精度或形状不符报错，目标目录必须为新目录。 |
| `nodsim_builder.stage_a_source.run(root,output,config)` | `config` 给出地震缓存、分段完井及轨迹的位置。输出 `geometric_support.npz` 等中间文件。返回 `None`。 | 仅读取审计约定的名义地震空间。尺寸、原始样点冲突和关键输入缺失返回异常。 |
| `nodsim_builder.stage_a_r1.run(root,configuration,output)` | 按储层几何检查点和候选配置建网。`configuration.inputs` 路径相对 `root`。产物 `B_fracture_carrier/network.json`。返回 `None`。 | 坐标与井轨迹用 m。输入归属、连通性和 PV 不一致时报错。 |
| `nodsim_core.network.load(path)`、`write(path,data)`、`validate(data)` | 从 JSON 加载并校验，或按规范写入标准字典。`validate` 返回规模及合计 PV。`write` 返回 `None`。 | 格式缺项、ID、端点或版本冲突报错。参见 `DATA_SCHEMA.md`。 |

## Solver、并行和历史拟合

```python
from nodsim_core.network import load
from nodsim_solver import simulate, simulate_batch, well_at
from nodsim_cpu.pool import PersistentForwardPool
from nodsim_handover import run_config

network = load("examples/yingmai/network/network.json")
result = simulate(network, "examples/blackoil60/parameters.json",
                  "examples/blackoil60/schedule.json", {"dt": 1})
if result["status"] == "success":
    row = well_at(result, "W-A", 60.0)
```

| 入口 | 输入和返回 | 错误与单位 |
|---|---|---|
| `simulate(model,parameters,schedule,options=None)` | 四项均可传标准字典，前三项亦可为 JSON 文件路径，`options` 也可由 JSON 读取。返回状态、原因、字段数组、事件与完井键及 `metrics`。`options` 支持续算。 | 守恒账本按地面 sm³，节点压力用 MPa，时间用 day。输入不合法返回失败字典。收敛失败返回最近接受时刻及失败原因。 |
| `well_at(result,well_name,day)` | 查找精确保存时刻，返回 `day`、`component_rate`、`bhp`、`mode`。 | 井名和保存时刻缺失触发 `ValueError`。速率正号为注入。 |
| `simulate_batch(model,parameter_ensemble,schedule,options=None,*,workers=1)` | 返回按输入顺序排列的正演结果。 | `workers` 为正整数。独立断点由调用方按成员单独管理。 |
| `PersistentForwardPool(workers)` | 用 `with` 建立上下文。池可直接作为 `forward_batch`，与 `simulate_batch` 同签名。`prewarm(model,params,schedule,options)` 返回 PID 和 BLAS 线程数。 | Windows 在主入口下创建，批次保持一线程 BLAS。池内 `workers` 与传入数量须一致。 |
| `Parameterization(network,groups).parameters(log_m,base)` | 返回注入分组倍率的参数字典。调用 `posterior_network(log_m)` 可把倍率写入标准网络副本。 | `log_m` 属于分组边界，参数为无量纲倍率。错误 ID 或分组重叠触发 `ValueError`。 |
| `history_match(model,parameters,schedule,observations,groups,*,history_end,options=None,members=40,alphas=(4.,4.,4.,4.),seed=2026,workers=1,forward_batch=None)` | 返回 `status`、先验/后验集合、实际使用的观测、`stages`、`iterations` 和尝试证据。 | `history_end` 为模拟天，严格位于制度内。观测按误差尺度白化。缺有效观察或膨胀系数非法报 `ValueError`，成员恢复失败返回失败状态。 |
| `forecast(model,parameters,schedule,observations,groups,prior,posterior,*,history_end,options=None,workers=1,forward_batch=None)` | 使用先前冻结集合得出留出期响应，返回 `rows`、`audit`、`plan`、`runs` 与 `status`。 | 无独立预测观测时报错，失败成员逐项记录。 |
| `nodsim_handover.run_config(config_path,destination=None)` | 运行 JSON/YAML 的五种模式，返回生成目录 `Path`。校正后的网络可用 `predict` 或 `simulate` 重算。 | 证据不足抛 `FieldBlocked`，可读状态与失败理由记录在 `status.json`。存在同名输出目录时抛 `FileExistsError`。 |

### 结果与进度

正演 `attempts` 含 `start_day`、`dt`、`accepted`、迭代历史和失败原因。历史同化的 `iterations`、`stages[i].attempts` 保存每批用时和成员异常。`nodsim_integration.report.export_forecast` 生成 `responses.csv`、`per_well_error.csv`、集合与点模型产物。`nodsim_examples.v20d.figures.make_figures(output,input_case,tracks)` 针对 D01 格式的正演目录、合成真值目录和轨迹 CSV 输出 PNG、SVG、HTML 与累计对比数据。`nodsim_builder.stage_a_figures.export_vtp(network,path)` 输出节点和边的三维模型。图件函数在文件缺失或坐标格式错误时回传相应异常。

### Flask 调用

`nodsim_handover.service.create_blueprint(registry,runs_root,max_active=1)` 可注册到接收项目中。`create_app` 默认使用 `/api/nodsim` 前缀。两者接收管理端配置的案例名到本地配置路径的映射，计算在独立进程执行。

| HTTP | 请求 / 响应 |
|---|---|
| `GET /api/nodsim/cases` | 200，已登记的案例名。 |
| `POST /api/nodsim/jobs` | JSON `{"case":"small"}`。202 返回 `job_id`、案例和状态。请求格式错误为 400，未登记为 404，超过并发数为 429。 |
| `GET /api/nodsim/jobs/{id}` | 返回运行状态 `running/success/failed/blocked/unknown`，并按已生成结果附失败原因、阶段或退出码。 |
| `GET /api/nodsim/jobs/{id}/log` | 返回最多 64 KiB 的日志尾部文本。 |
| `GET /api/nodsim/jobs/{id}/files/{name}` | 下载允许列表中的状态、正演、观测或后验数据文件。 |

服务案例通过 `configs/service_registry.json` 指定。调用 HTTP 时带上 `Content-Type: application/json`。任务的 `output` 自动生成在服务运行根目录。URL 由接收系统配置。

