# V2 工作流 DAG 服务

## 当前能力

`platform.asset_qc` `2.0.0` 执行 `inspect_data` 并发布 `qc_report`。它重新读取登记资产，核对字节数和 SHA-256。工程 CSV 还会按登记用途与单位重新执行表格校验。受信交付清单下的 ZIP 与 NPZ 只校验文件字节和登记摘要。报告记录每个输入的资产 ID、用途、数据域、实际摘要、目录摘要和质检结果，以及流程配置、模型、范围、尝试和上游产物的来源信息。

科学适配延期。对应的阶段定义、依赖、结构化配置和预期角色可以保存。依赖满足后，预留阶段以 `blocked` 和 `ENGINE_RESERVED` 结束。其后续阶段以 `DEPENDENCY_BLOCKED` 阻塞。预留和阻塞阶段的 `outputs` 为空。质检只发布质检报告，项目中的模型、场景和现场物理门禁沿用既有业务接口。

## 接口

HTTP 路径使用 `/api/v1` 前缀。服务调用使用 `WorkflowsV2(store).dispatch(method, path, q, b)`，其中 `path` 去掉此前缀。关闭时调用 `.close()`。

| 方法和路径 | 参数 | 返回 |
| --- | --- | --- |
| `GET /workflows` | `project_id`，默认 `yingmai` | `{items}`，按项目列出运行摘要 |
| `POST /workflows` | 下文的工作流定义，可选查询参数 `project_id` 须与正文一致 | 初始 `queued` 的运行详情，后台随后调度 |
| `GET /workflows/templates` | 无 | `{schema_version, templates, items}`，`items` 等同于 `templates` |
| `GET /workflows/{id}` | `project_id` 可选 | 定义、配置 SHA-256、流程状态、拓扑顺序的 `stages` 和完整尝试历史 |
| `POST /workflows/{id}/cancel` | 空正文或 `{}`，可选 `project_id` | 更新后的详情。运行中的进程停止后登记终态 |
| `POST /workflows/{id}/resume` | 空正文或 `{}`，可选 `project_id` | 更新后的详情，包含新建的尝试 |
| `GET /workflows/{id}/events` | 可选 `project_id`、`after_seq` 和 `limit` | `{items, next_after_seq, has_more}`。`after_seq` 默认 0，`limit` 默认 200，可设 1–1000 |
| `GET /workflows/{id}/results` | `project_id` 可选 | `{items}`，每项包含阶段 ID、角色、文件名、字节数、SHA-256 和下载地址 |
| `GET /workflows/{id}/artifacts/{artifact_id}/download` | `project_id` 可选 | 校验字节数和 SHA-256 后返回原始 JSON 字节。直接调用返回 `(bytes, "application/json; charset=utf-8")` |
| `GET /workflows/{id}/export` | `project_id` 可选 | `{schema_version, workflow, events, results}`，其中 `results[].content` 是经重新校验的报告 |

查询参数中指定其他项目的工作流或成果时返回 404。工作流 ID 在同一工作区内唯一。归档项目可读，提交、取消和恢复返回 `409 ARCHIVED`。调用服务时，工作流路径以外的路由返回 `None`。其余错误使用 `server.store.Fault`。

项目快照可调用 `WorkflowsV2.project_export(project_id)`。它在同一个 SQLite 读事务中返回 `{items, exports}`。`items` 是工作流列表，`exports` 是对应的完整导出对象，结构与 `/workflows/{id}/export` 一致。可将这些对象分别序列化到项目 ZIP。存在校验失败的成果时，导出返回 `409 RESULT_INTEGRITY`。

## 提交与模板

请求字段沿用 `handoff_v2/02_接口与配置/workflow_request.schema.json`。复制模板的 `stage` 字段并填写唯一阶段 ID、数据域和输入。`templates[].runnable`、`blocked_reason`、`requires_source_asset` 和 `engine_choices` 可直接用于界面。模板版本固定为 `2.0.0`。`graph_inspect` 使用工作流保留标识 `reserved.graph_inspect`。同操作的其他预留配置引擎由 V2 配置注册表提供。

将示例中的项目 ID、资产 ID 和摘要替换为项目资产目录中的实际值。

```json
{
  "schema_version": "2.0-workflow",
  "project_id": "project-example",
  "workflow_id": "qc-and-simulation",
  "stages": [
    {
      "stage_id": "qc",
      "operation": "inspect_data",
      "engine_id": "platform.asset_qc",
      "engine_version": "2.0.0",
      "data_kind": "field",
      "depends_on": [],
      "inputs": [{"role": "trajectory", "asset_id": "asset-example", "sha256": "0000000000000000000000000000000000000000000000000000000000000000"}],
      "config": {},
      "expected_roles": ["qc_report"]
    },
    {
      "stage_id": "forward",
      "operation": "simulate",
      "engine_id": "reserved.simulation",
      "engine_version": "2.0.0",
      "data_kind": "field",
      "depends_on": ["qc"],
      "inputs": [{"role": "source_qc", "from_stage": "qc", "output_role": "qc_report"}],
      "config": {},
      "expected_roles": ["simulation_run"]
    }
  ]
}
```

- 每个流程支持 1–64 个阶段，每个阶段最多 64 个输入。ID 和角色使用 1–128 位 ASCII 字母、数字、点、下划线或连字符，首位为字母或数字。`templates` 为保留工作流 ID。
- 资产输入必须同项目、同数据域、登记角色一致且绑定登记 SHA-256。质检阶段至少需要一个直接登记的来源资产，并将 `expected_roles` 设为 `["qc_report"]`。
- `config` 支持 `model_id`、`model_version`、`model_sha256`、`scope_id`、`scope_sha256`、`coordinate_domain`。模型、范围和已绑定的资产须一致。目录摘要为 `Store.obj(...)` 返回对象按 `server.store.dumps` 规范序列化后的 UTF-8 SHA-256。预留引擎还接受各自 V2 配置模式声明的参数。
- `from_stage` 须为 `depends_on` 中的直接依赖。`output_role` 须由该父阶段声明。通过数据边传递结果要求同数据域，已知的模型、范围和坐标域须兼容。只依赖状态的边可用于安排不同数据域阶段的先后顺序。
- 拒绝循环、未知依赖、重复 ID、重复输入、未知引擎或版本、无效角色、跨项目引用和客户端文件路径。文件来源仅来自 Store 登记，项目上传件固定在该项目的按摘要命名目录下。

## 状态、重启和复现

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> running: 依赖成功且校验有效
    queued --> blocked: 依赖未成功或引擎预留
    queued --> failed: 快照或上游产物校验失败
    queued --> cancelled: 取消可调度阶段
    running --> succeeded: 结果登记完成
    running --> failed: 质检或发布失败
    running --> cancelling: 请求取消
    cancelling --> cancelled: 进程退出或恢复取消请求
    running --> interrupted: 服务停止或重启
```

流程状态取各当前阶段状态，优先顺序是 `cancelling`、`running`、`queued`、`failed`、`interrupted`、`cancelled`、`blocked`、`succeeded`。事件记录流程和阶段的状态变化。阶段的 `progress` 为 `null`，运行时有心跳时间戳。`blocked` 阶段的 `blockers` 包含结构化 `code` 和 `reason`，依赖错误还包含上游阶段及尝试状态。

每个工作区由一个调度实例持有运行锁。质检在独立只读进程内执行，单工作区同一时刻最多执行一个质检进程，默认超时 600 秒。服务停止会中断活动阶段。异常退出后，启动时将未完成的运行尝试登记为 `interrupted`，已发出的取消请求登记为 `cancelled`。其他仍可调度的队列项继续处理。文件先写入临时文件，原子移到成果目录，再用 SQLite 事务登记摘要和成功状态。恢复时清理中断尝试留下的未登记文件。

`resume` 对失败、取消或中断的阶段以及相应依赖阻塞阶段创建新的 `job_id` 和递增的 `attempt`，并保留 `parent_job_id`、旧状态与事件。已成功的阶段沿用原尝试和成果。可重试的阶段仍使用原始配置和目录快照，校验目录记录和实际输入字节。目录已变更时应提交新的工作流。没有可重试阶段时返回 `409 NO_RETRY`。支持整个阶段重跑，质检阶段没有部分进度检查点。

工作流、尝试、结果和事件使用现有 Store SQLite 的附加表。V1 的 `jobs`、`events`、`artifacts`、作业注册表和数据库用户版本保持兼容。

## 验证

在项目目录运行工作流测试。

```powershell
& 'F:/英买/NODSIM_System_V2.0/runtime/python.exe' -B -m unittest discover -s 'F:/英买/NODSIM_System_V2.0/tests' -p 'test_v2_workflows.py' -v
```

测试覆盖实际 CSV 与登记 NPZ 质检、延期阶段与依赖阻塞、篡改后的输入与产物、目录与项目隔离、真实进程取消、恢复新尝试、重启与未登记文件清理、事件分页、成果下载和完整项目工作流导出。
