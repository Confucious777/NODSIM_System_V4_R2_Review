# 输入输出协议与单位

`schemas/*.schema.json` 定义结构初检。程序端依次核对 ID、长度、范围、物理约束和对应组分。数模 POD 等大型数组以本地路径传入。

## 网络 JSON

| 字段 | 结构及含义 |
|---|---|
| `schema_version` | `1.0`。`budget` 必须覆盖储层节点数。`component_count` 与储层边构成的连通分量数一致。 |
| `units` | 键 `xyz='m'`、`PV='m3'`、`Tflow='m3/(day*MPa)'`、`Tex='m3/(day*MPa)'`、`WI='m3/(day*MPa)'`。后三项参考黏度 1 cP。 |
| `nodes` | 连续从 0 开始的 `id`，`xyz=[x,y,z]`，`medium=cavity/fracture/vug/matrix`，正 `pv` 和一次归属的 `pv_by_medium`。 |
| `links` | `a,b` 均为节点 ID，要求 `a<b` 且节点对唯一。`Tflow`、`Tex` 为非负，合计为正。 |
| `wells`、`completions` | 井名列表。每条完井有 `id`、`well`、`node`、`WI`、`md_in`、`md_out`。允许多条完井连接同一节点和同一口井。轨迹坐标可由 `xyz_in`、`xyz_out` 提供。 |
| `parameter_status`、`coordinate_status` | 标记参数、井震空间的证据级别。重力要求 Solver 接受的明确深度来源。 |

## 正演参数、制度和运行选项

| 输入 | 字段 |
|---|---|
| `parameters.physics` | `gravity`、`disgas`、`vapoil` 为布尔值。`p_ref` 用 MPa，`rock_cr` 用 MPa⁻¹，黏度 cP。`swc/sor/sgr`、`krw_end/kro_end/krg_end`、`nw/no/ng` 定义有效相渗。`pcow_mpa/pcgo_mpa` 用 MPa。`regions` 按介质覆盖上述属性。 |
| `physics.pvt_tables` | `oil` 按 `rs` 分支列出 `p_MPa`、`B`、`mu_cP`。`gas` 按 `p_MPa` 分支列出 `rv`、`B`、`mu_cP`，首项为饱和 Rv。`water` 用键 `reference_pressure_mpa`、`formation_volume_factor`、`compressibility_per_mpa`、`viscosity_cp` 和可选 `viscosibility_per_mpa`。`densities` 使用地面密度 `rho_w_sc/rho_o_sc/rho_g_sc`，kg/m³。 |
| `parameters.initial` | `pressure` 为 MPa，`sw`、`sg` 为无量纲，油饱和度由闭合得到。`rs_fraction` 为初始溶解气饱和比例。可传标量或网络节点顺序的数组。`physics` 和 `initial` 可引用相对于参数 JSON 的独立文件。 |
| `parameters.multipliers` | `PV/Tflow/Tex/WI` 各自可为标量、协议序列或 ID 映射。节点键为字符串 ID，边键 `a:b`，完井键为原标识。 |
| `schedule` | `end_day` 与严格递增 `events`，首个事件在第 0 天。每个事件完整列出 `wells`。`mode` 取 schema 中的关井、定压、定产及注水、注气模式。`target` 对压力为 MPa，对体积流量为 sm³/d。可选 `bhp_limit` 和 `reference_depth_m`。 |
| `options` | `dt`/`min_dt`/`stop_day` 用 day。`max_newton` 为整数。`tol` 控制放缩残差。`backend` 默认为 `auto`，可选 CPU 稠密、CPU 稀疏及 CUDA 线性后端。`checkpoint`、`restart` 为文件路径。`n2_tracer` 是自由气被动示踪开关。 |
| `groups` | `name`、`kind`、`ids`、`lower`、`upper`、`log_std`。倍率范围满足 `0<lower<1<upper`，组内无量纲，同一属性目标只归一组。 |

## 历史观察表及地震检查点

History 长表字段为 `day,start_day,location,kind,value,sigma,unit`。`start_day` 用于产率积分窗口。`location` 为井名或压力节点 ID。油水气日产量正值表生产，单位 sm³/d。`bhp/pressure` 用 MPa，`water_cut` 用 fraction，`gor` 用 sm³/sm³。同一观察的 `sigma` 与值共用单位。Integration 的日历表可用 CSV/XLSX，日期规范和列见 `templates/v20d`。原始控制、未分类、缺失、跨时段的记录在审核表中标注。

地震数组为 `[Inline偏移, Crossline偏移, 原样点]`。`索引.json` 给出原线号、形状、dtype、原文件及数组 SHA-256。八体的空间坐标和单位证据在 `docs/sources/`。`geometric_support.npz` 含 `xyz`, `center`, `role`, `voxels`, `pairs`, `face_area`, `distance_m`。`open_completion_geometry.csv` 保留每段测深、坐标及体素属性。`source_mapping.npz` 记录空间归属。`configs/builder_source.yaml` 明确各预处理输入。

## 结果与索引轴

首轴是接受时刻，`day[0]` 是零时长快照。`dt` 是接受步长。时刻末率对应该步生效的制度。相序和组分序均为水、油、气。

| 字段 | 轴、单位及正负号 |
|---|---|
| `pressure`,`saturation`,`component_concentration`,`rs`,`rv`,`pv` | 时间 × 储层节点。三分量数组再加相或组分轴。压力 MPa，饱和度无量纲，PV 地层 m³。组分浓度为 sm³ / 地层 m³。 |
| `edge_phase_rate`,`edge_reservoir_rate`,`edge_component_rate` | 时间 × 边 × 三分量。分别是地面相率、地层相率和地面组分率。正号表示 `edge_index` 第一列到第二列。 |
| `exchange_phase_rate`,`exchange_component_rate` | 同上，提取 Tex 贡献。 |
| `completion_rate`,`completion_phase_rate`,`completion_reservoir_rate` | 时间 × 完井 × 组分或相。地面组分率、地面相率和地层相率。用 `completion_ids` 与 `completion_nodes` 对齐。正号为注入。 |
| `well_rate`,`well_bhp`,`well_mode` | 时间 × 井，井组分率加三分量轴。率用 sm³/d，井底压力用 MPa。井序由 `well_names` 给出。 |
| `inventory`,`cumulative_net`,`absolute_balance`,`relative_balance`,`saturation_closure` | 全组账本。组分库存、累计净注入与绝对守恒误差用 sm³；相对误差与闭合无量纲。 |
| `attempts`,`metrics`,`status`,`reason` | 元数据与求解证据。运行状态及错误由 JSON 保存，数组由 NPZ 保存。 |

历史输出 `prior`、`posterior` 为成员 × 分组的对数参数，阶段 `responses` 为成员 × 被采纳观测。`history_audit.json` 与 `forecast_audit.json` 记录筛选及失败。`posterior_network.json` 已吸收后验倍率，与未附该倍率的物性配对。`forecast_summary.json` 分时段保留误差和覆盖率。HTTP `job.json` 和核心 `status.json` 是不同层的状态记录。
