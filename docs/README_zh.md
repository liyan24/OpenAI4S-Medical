# 与代码同行的文档

[English](README.md)

随 OpenAI4S 源码一起分发的文档放在这里，历史遗留的兼容链接也保留在这里。公开的双语网站由
[`Nobody-Zhang/openai4s-docs`](https://github.com/Nobody-Zhang/openai4s-docs)
单独维护；本目录里的内部计划不会发布到那个网站。

## 文件

| 文件 | 职责与状态 |
| --- | --- |
| `windows-wsl-parity-audit.md` | bca1183f 基线的 WSL2/macOS 对齐调查：已复现缺口、脚本/进程盘点、用户流程验收及修复顺序，不代表发版认证。 |
| `windows-wsl-parity-audit_zh.md` | WSL2/macOS 对齐调查的中文正文。 |
| `windows-wsl-parity-evidence.json` | 真实 WSL 下使用合成数据的探针回执，包含 Windows 互操作边界与安全密钥存储观察。 |
| `windows-wsl-shell-inventory.json` | 基线逐文件脚本清单、Ubuntu Bash 语法结果、生成模板及可识别的 Python 进程调用。 |
| `skill-development.md` / `skill-development_zh.md` | 实证分析 Skill 开发记录、已实现 API 与验证边界。 |
| `architecture.md` | 当前的双循环架构与 Host API 概览，也是贡献者使用的兼容入口。 |
| `ark-agent-plan-9.9.png` | 源码仓库根 README 展示的火山方舟 Agent 套餐价格截图。 |
| `auto-mode.md` | 冻结的 Stage 0 Auto Mode 产品契约与当前 Stage 1–12 实现契约：无矛盾预设与优先级、有限预算上限、候选/终态真值、持久证据、恢复、投影规则，以及各阶段互相独立且默认关闭的渐进开启边界。 |
| `auto-mode-stage12-evidence.md` | Stage 12 证据表：Stage 0–12 对应的集成实现、定向验证、回滚条件与可复现的完整门禁。 |
| `backend-extension-guide.md` | 当前的扩展接缝：新增一个 Tool、Host 服务、存储仓储、provider、Skill 或 Web 会话服务时，各自该接在哪里。 |
| `compute.md` | 远程计算、BYOC provider 与 `host.fold` 的行为和限制。 |
| `configuration.md` | provider、环境、daemon、内核与数据目录分别怎么配置。 |
| `docker.md` | 双语容器指南：镜像、`compose.yaml`、Kubernetes 清单，以及通配绑定究竟改变了什么。它把容器与内核沙箱之间的取舍说清楚，而不是暗示容器能替代沙箱；写明镜像期望的 `OPENAI4S_SECRET_<SCOPE>_<NAME>` 推导变量名；也列出了今天真实存在的限制——没有 R、不支持 IPv6、没有访问日志。启动日志不含访问令牌；`docker exec … openai4s url` 会打印登录链接。 |
| `model-backend-bringup.md` | 模型 backend bring-up 与准入指南的英文版。 |
| `model-backend-bringup_zh.md` | 框架级加速器路由、checkpoint staging、真实推理 canary 准入、connector 可移植性，以及依赖 checkpoint 的模型工具扩展契约。 |
| `multilayer-routing-evaluation.md` / `multilayer-routing-evaluation_zh.md` | 预注册四组路由消融、在线配对协议、盲评量表、统计规则、运行命令、当前负结果与离线试点解读。 |
| `multilayer-routing-offline-dev.json` | 路由评测器生成的 8 案例、32 计划离线开发集原始报告；仅属于机制证据，不是在线模型质量证据。 |
| `ai4s-routing-scheduling-report_zh.md` | 多层门控路由与 DAG 任务分解调度的统一中文研究报告：背景、实现、实验、结果、局限与结论。 |
| `task-scheduling-offline.json` | 5 次重复的受控调度原始报告，包含墙钟时延、独立会话并行和结构性故障结果。 |
| `platforms.md` | 代码实际强制执行的平台支持矩阵：macOS 稳定、Linux beta、Windows **拒绝启动**而不是仅仅警告。它点名尚未满足的门槛（Developer ID 签名与公证，这也是 v0.3.0 不发布 DMG 的原因）而不是暗示已经满足，并解释各层级差异的来源——不是代码不同，而是被证明的程度不同。此外还回答了另一个问题：每个平台真正发出去的是什么，以及为什么「有 Windows 下载」和「Windows 平台被拒绝」并不矛盾。 |
| `release-validation.md` | 发布要过的几道关卡：本地关卡、证据包、被强制的契约、macOS app image、Linux app bundle、Windows 包、可信发布、draft-first 流水线，以及有意留在 CI 之外的外部关卡。它还把 macOS 的签名状态收敛成一个具名取值，由证据而不是由配置算出，并且直说本版本里 `verified` 不可达——不需要任何读者从「没有声明」里去推断一条限制。 |
| `science-connectors.md` | `science_search` 背后默认的七个公开科学数据库，以及三个由 Stage 10 开关管控的数据源：各自的接口、学科范围，以及归一化后返回的记录字段。另有并列记述的两个火山引擎托管面 —— 豆包搜索 Custom（首选的托管网页搜索，其产品检查刻意不设兜底）和固定的 `volcengine-datapro` MCP Streamable HTTP 专业数据集连接器 —— 二者共用的 Agent Plan Key 都经 SecretBroker 保管，仅在拼装每个出站请求的那一刻才解析出来。 |
| `security.md` | 威胁模型、信任边界、各层防护与已知的覆盖缺口。 |
| `skills.md` | 内置与用户 Skill 的格式、加载方式、sidecar 与生命周期。 |
| `startup-guide.md` | 双语 macOS 上手全流程：安装 v0.3.0 预览镜像（Apple Silicon，ad-hoc 签名）及其 Gatekeeper 步骤，或从 PyPI 安装、配置模型，以及在 UI 里用一个 Agent Plan Key 授权豆包搜索；Tavily/免密钥搜索保留为备用。 |
| `upgrading.md` | 升级指南，新的在前。下一版本（schema 32 到 35）：先停 daemon 并复制数据目录，因为 judge 审计改写成功后会删除自己的升级前副本，且不支持降级；然后是出口 allowlist 关卡、令牌不再进日志、后台 Cell 收据，以及 `GET /frames/{fid}/delegations` 的形状变化。0.2.x 到 0.3.0：首次启动前备份 `openai4s.db`（schema 从 27 升到 32）、为什么不支持退回 0.2.x、现在总是必需的访问令牌，以及升级用户会遇到的其他变化。 |
| `upgrading_zh.md` | 升级指南的中文版。 |
| `TODO.md` / `TODO_zh.md` | 双语遗留事项与已知缺口台账。 |
| `team-server.md` / `team-server_zh.md` | 多用户模式的运维页：开什么、按什么顺序开、每个开关到底暴露了什么。里面所有东西默认都是关的，所以默认安装仍是它一直以来的那个单用户工作台（INV-1）。它对两件最容易搞错的事说得很直白——团队模式加的是账号而不是"可以暴露"；relay 也不是访问实验室服务器的第三条路（它发布的是单个会话的脱敏投影，不是工作台）。 |
| `webapp-api.md` | REST/WebSocket 功能面的详细契约与兼容行为。 |
| `windows-wsl.md` | 双语 Windows/WSL2 安装与运维指南：Ubuntu 24.04、bubblewrap 安装前自检、校验后离线安装、安全浏览器 URL、后台生命周期、国内镜像，以及 localhost:7897 在 NAT/镜像网络下的区别。 |
| `response-schemas.json` | 离线套件触达的每条 HTTP 响应的形状，从真实响应里抓取固化，不是手写的。由 [`scripts/capture_response_schemas.py`](../scripts/capture_response_schemas.py) 生成；这里出现 diff 就意味着某条 route 改变了它的返回。覆盖率是部分的，而且刻意可见：文件里没有的 route，就是没有任何离线测试触达的 route。描述宿主机而非 API 的子树——内核的 `sandbox` 块，它的字段**类型**在能强制 sandbox 的机器和不能的机器上本就不同；以及 `default_host`，compute registry 把它定义为 `"<alias>" \| null`，于是配了 ssh alias 的机器与没配的机器对它的类型看法不同——记为 `machine_state`，不予固化。把这类字段钉住并不能抓到漂移，只会把抓取这份文件的那台机器冻结下来，然后把其他每一台机器都报成 API 的破坏性变更。带 `stubbed_backend` 标记的测试不贡献任何形状：把服务换成桩之后，路由返回的是编造出来的东西，把它作为契约发布比让这条路由没有形状更糟，因为读的人会当真。这些路由改由单元测试看守。 |
| `response-contract.json` | 有哪些 route，以及每条 route 给出的是**哪一类**答案——调用方据以分支的状态码与 content type。它和上面那份一样是抓取出来的、不是手写的，只是方法不同：[`scripts/capture_response_contract.py`](../scripts/capture_response_contract.py) 不带任何参数地把每条已知 route 打到真实 handler 上，所以大多数条目记录的是调用方写错时拿到的那个 4xx，而不是成功响应体。这也是它无需重跑整个套件、因而足够便宜的原因。当某条可路由的 route 在这里根本没有条目时，`--check` 判定失败——一条驱动不到的 route 是测试的缺口，不是可以容忍的缺席。两份文件里它更粗：这份说的是「route 会应答，以及以什么形式」，`response-schemas.json` 说的是「里面那个 JSON 长什么样」。 |
| `v020-linux-release-prep.md` | v0.2.0 Linux 半边的维护者材料：发布说明草稿，以及产出桌面 tarball、wheel、sdist 所需的系统软件包与完整命令。它不发布。中文对应文件是 `v020-linux-release-prep_zh.md`。 |
| `v020-linux-release-prep_zh.md` | v0.2.0 Linux 桌面发布准备材料的中文对应文件。 |
| `inbound-connection-design.md` / `inbound-connection-design_zh.md` | P2-02 准备：HTTP／请求头／上传／WS 分阶段预算、有界准入与状态余量、真实连接释放和本地故障验收；不启用新配额或期限。 |
| `webapp.md` | Web workbench 的概念、投影、状态与面向运维的行为。 |
| `webshare.md` | Web 分享：只读快照 + 出站 relay 隧道、部署方式与信任模型。 |
| `experimental-judgment.md` | 默认关闭的实验性语义判断层（TypeSafe Jev）操作说明：它是什么、每项能力会发送什么、如何开关、doctor/审计状态、已知限制、毕业标准、FAQ。 |
| `experimental-judgment_zh.md` | 实验性判断层操作说明的中文正文。 |
| `release-notes-judgment.md` | 下一份 GitHub Release 可粘贴的 **Experimental** 条目。面向用户的变更记录仍是根 README 的 News；本树没有未发布的 `v0x-*.md` 槽位。 |

## 在架构中的位置

可执行行为与测试优先于文字描述。历史计划若与 `openai4s/` 或 `tests/` 冲突，以实现和契约测试为
当前事实，并去更新独立的文档仓库。
