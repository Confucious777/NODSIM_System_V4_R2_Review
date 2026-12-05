# NODSIM System V4.0 R2

NODSIM 节点网络油藏数值模拟系统的 V4.0 R2 公开源码审查版，基于主工程提交 `82cb172`。前端路由默认进入 `#v4/01`，场景目录包含 54 个工作场景。

| 审查内容 | 源码入口 |
| --- | --- |
| 前端入口与导航 | [web/app.js](web/app.js) · [场景目录](web/v3-catalog.js) · [工作台](web/v3-workbench.js) |
| 三维通道与投影 | [通道工作台](web/v4-path-workbench.js) · [三维渲染](web/viewer.js) · [通道数据接口](server/path_results.py) |
| 后端 API 与任务执行 | [server/app.py](server/app.py) · [OpenAPI](docs/openapi.json) · [任务管理](worker/supervisor.py) |
| 核心算法 | [Builder](core/seismic_nodsim/src/nodsim_builder) · [Solver](core/seismic_nodsim/src/nodsim_solver) · [History](core/seismic_nodsim/src/nodsim_history) · [Integration](core/seismic_nodsim/src/nodsim_integration) |
| 数据与测试 | [数据服务](datahub) · [平台测试](tests) · [核心合成算例](core/seismic_nodsim/examples/small) |
| 安装与启动 | [锁定依赖](requirements.lock.txt) · [Windows 启动脚本](启动平台.cmd) · [工作区准备工具](scripts/prepare_v3_local.py) |

公开版保留前端、后端和计算核心。归档的现场数据、运行数据库、现场验收报告、含现场值的专用工具以及私有提交历史留在主工程。源码里的少量现场井名使用占位名。完整的现场工作区需要单独配置获准使用的依赖和项目资料。

网页端逐文件审查时，可从以上入口打开文件，再使用该文件的 **Raw** 链接。先核对版本，再按模块展开审查。
