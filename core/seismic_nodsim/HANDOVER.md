# Seismic-NODSIM V2.0.0 算法移交

## 接入步骤

1. 将 ZIP 解压到独立目录并建立 Python 3.11 环境。在包根目录执行 `python -m pip install .`。`requirements.txt` 保存 Windows 验证依赖。
2. 执行 `python -m unittest discover -s tests -v`，再分别重算标准小网、英买 60 天正演和 96 天集成。完整命令见下文。
3. 在主工程导入 `nodsim_core`、`nodsim_builder`、`nodsim_solver`、`nodsim_history` 及 `nodsim_handover`。建立宿主的配置注册表和可写运行目录。
4. 通过配置或直接 API 选择 `static`、`forward`、`history`、`predict` 或 `integrated`。当 `fit.persistent_pool=true` 时，`run_config` 用同一池执行参数筛选、ES-MDA 和留出预测。
5. 注册 Flask Blueprint，或以 `nodsim serve` 本机运行已登记任务。将 `/jobs/{id}` 对应的实际状态绑定到界面。日志由 `/jobs/{id}/log` 读取。

```powershell
python -m pip install .
python -m unittest discover -s tests -v
nodsim run configs/small.json --output runs/small
nodsim run configs/static.json --output runs/static
nodsim run configs/blackoil60.json --output runs/blackoil60
nodsim run configs/history96.json --output runs/history96
nodsim run configs/predict.json --output runs/predict
nodsim serve configs/service_registry.json --runs runs/http --port 5080
```

## 包结构

`src/` 为安装后的命名空间，`examples/` 为输入案例，`reference_results/` 为归档证据，`schemas/` 含 JSON 字段初检，`tests/` 含回归测试，`docs/sources/` 记录原始数据来源。`docs/stages/` 保留各阶段原说明，当前调用和移动路径以根目录文档为准。

`configs/static.json` 从随包几何检查点复建推荐方案。需从原地震开始时，在 `configs/builder_source.yaml` 设置缓存、原始归属材料及轨迹文件。`configs/static_raw.json` 接续几何、分区、路径核验与 A-R1 建网。`nodsim segy-cache` 也可由原始 SEG-Y 及审计元数据重新生成缓存。所有外部路径可通过配置改写。

## 版本边界

`nodsim_solver` 黑油实现按冻结版字节交接。移交版调整 Builder 输入定位和跨平台内存记录，移除废弃演示入口，添加持久池、Flask 和配置执行包装。`docs/PORTABILITY_CHANGES.md` 逐文件列出改动。原工程各阶段目录保留原始结果。工程版本为 2.0.0，以 SHA-256 清单识别本次交付。

现场相关算例需要从获准使用的工程资料中加载网络、物性、井控及观测。以下命令展示现场正演入口。

```powershell
nodsim field-replay examples/yingmai/network/network.json examples/field_replay/parameters.json examples/field_replay/schedule.json --output runs/field_replay
```

## 软件接入索引

- `API_REFERENCE.md` 函数、输入输出、错误和 HTTP 请求。
- `DATA_SCHEMA.md` 网络与物性、观测表、数组维度和物理单位。
- `THEORY.md` 守恒与同化方程。
- `PERFORMANCE.md` 工作站基准与推荐进程数。
