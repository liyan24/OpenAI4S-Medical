# 动态路由

[English](README.md)

本包按任务选择模型、专家和 Skill 白名单，并把执行过程投影为可持久化的节点/边图。全部实现只使用 Python 标准库。复合请求可拆成有序或带依赖的专家步骤，每步独立选择模型、目标和 Skill 白名单。代码任务以及 L1 模型分类无效或不可用时的回退仍由主 Agent 承担。

## 默认 Planner 顺序路径

普通新任务默认使用 `policy=planner`。`planner.py` 先调用当前激活的默认模型，要求返回有序 JSON `{steps:[{step_id,title,objective,action_type,required,expected_artifacts}]}`，然后由 Host 为每一步选择真实模型配置档、内置/自定义专家和已启用 Skill。非法 JSON 可做一次小预算修复；规划失败会生成明确标记的确定性保守计划。plan/explore、审批、手动 Notebook Cell 和已有图的后续追问不自动开启新计划。

`action_type` 与执行通道由 Host 强约束：`data_analysis` 使用分析专家及 Python/R；`statistical_chart` 必须选择 text/code 模型并通过 Python/R Cell 生成真实图表；`diagram` 只能选择用户显式配置 `image_generation` 能力的模型，走 `llm/images.py` 的 OpenAI-compatible `/images/generations`，不能拿 image/vision 名称冒充生成能力；`explanation` 走文生文模型；`decompose` 只调用默认 Planner 展开当前节点。没有匹配专家时使用 `main-agent`，没有启用 Skill 时使用空白名单，且不会因 main-agent 旁路而开放其他 Skill。自定义专家的 system prompt 只在对应执行步骤内部使用，不进入公开目录响应。

`planner_runtime.py` 顺序执行步骤并保留精确 Artifact 版本。每一步使用独立的内部 `routing_step` 会话，既有 Skill 网络约束不会污染后续步骤；下一环节通过带权限审计的物化接口获得已有精确版本。内部会话仅供审计，不进入普通浏览和项目计数。Document 步骤必须实际捕获至少一个 `.docx`，只有构建脚本不算完成；写作使用直接 Python/R Cell，不要求定义动态工具。文档任务自动补充 evidence-steward 和最终校验；manifest 中每个来源版本都必须属于本任务已确认的 Artifact，拒绝 `v-local-*` 等自造占位符。普通失败/no_progress 在既有局部降级仍失败后，由默认 Planner 返回 `retry/replace_route/replace_step/decompose/skip_optional/abort`；默认每步最多 2 次恢复、全任务 6 次，子分解最多 2 层、40 步。权限、隐私和安全拒绝不自动重试。`graph.revisions` 保存每个旧图快照，当前图展示修订后的步骤，`scheduling.plan_revision` 和 `recovery_attempts` 记录过程；已成功步骤（包括无 Artifact 的解释步骤）不会因后续修订重跑。文生图只生成抽象示意图，不作为统计或临床证据。

## 三层门控与执行（production/adaptive 兼容与研究路径）

1. **L1 类别门**：确定性关键词选择 `data_analysis`、`visualization`、`writing`、`literature`、`vision` 或 `coding`。无法判定的请求通过 `openai4s.llm.chat` 调用一次 `k3`，进行小预算、无 Tool 的 JSON 分类。
2. **L2 专家门**：类别选择主专家和辅助专家。`coding` 选择使用 `k3` 的 `main-agent`。复合任务先调用一次小预算、无 Tool 的 `k3`，规划 `{steps:[{expert,model,skill_names,role,objective,step_id,depends_on}]}`。模型必须存在于 registry，Skill 必须属于所选专家或通用库。非法项被丢弃，未知专家步骤被省略，非法模型回退到该专家的目录模型。有效步骤不足、JSON 无效、超时或规划失败时，按识别到的意图确定性分解，不中断任务。`gates_json.l2.planning` 记录规划方法和被拒绝项。
3. **L3 Skill 门**：每一步只获得校验后的 Skill 白名单。`RoutingExecutor` 在步骤执行期间把白名单应用到 Host Skill 服务，结束后恢复原作用域。已完成或失败步骤中实际确认的 Artifact versions 仍然保留。

直接调用 `RoutingClassifier.classify()` 的兼容默认值是顺序模式；显式 `production/adaptive` 使用 `schedule="auto"`：存在独立分支时走 DAG，没有并行宽度时保留融合/校验节点但走顺序执行，不再创建内部会话。普通 `/frames/{id}/message` 新任务默认进入上述 Planner 路径；plan/explore、带引用和已有图的后续消息仍走原 Agent 循环。主会话保存请求，流式显示计划/步骤进度而不暴露内部路由提示，持久化每个完成步骤的目标、实际模型和 Artifact，并把允许的内部 Notebook/文本/Artifact 事件（含图片）投影到同一会话。决策模型连续两次 no_progress 后只允许一次 k3 最小校验收尾；原模型与实际产出模型均明确记录。内部 `routing_step` 会话仍可供审计，但不出现在普通浏览、搜索和项目会话计数中。DAG 计划分配稳定的 `step_id/depends_on`，使独立分析/文献根节点可并行，将写作或 `result-synthesizer` 标为 `fusion`，并追加使用 `azure/decision-1.1` 的 `logic-validator`。

每一步可以携带 `ModelDeploymentRef`，固定模型 profile id/revision、provider、model 和 endpoint。执行通过现有 frozen model-binding 传递这一身份，避免无关 active profile 覆盖路由部署；空绑定 `("", 0)` 显式保留全局配置。若请求的模型没有可执行的已保存 profile，则回退到当前全局模型，并分别保留 `requested_model` 与实际部署，避免执行中断或虚报供应商。`RoutingPolicy` 以多标签任务置信度、成本/时延权重、真实执行历史和多步 DAG 的有界并行宽度收益评估保守、生产和自适应候选；评估始终写入 shadow 审计且不额外调用模型。显式 `production` 保留原计划；显式 `policy=adaptive` 则通过真实 `run_message`/Cell/Artifact 路径执行选中的自适应计划，并在图中持久化 `scheduling.execution_policy`。决策和结果追加到 `routing_observations`，原始任务文本只保留 SHA-256。

## DAG 调度与校验

`scheduler.py` 用有界工作池提交依赖已完成的节点，按关键路径排序，并在有历史记录时使用真实模型耗时。`routing.resource_limits` 是 JSON 对象，支持 `default`、`profile:<id>`、`model:<id>`、`provider:<id>` 并发限额。每个 DAG 步骤使用独立会话，避免模型绑定、内核和临时 Skill/工具组作用域竞争；只有调度主线程修改图状态。一个分支失败不会误杀独立分支，但其下游会跳过。未知依赖和循环依赖在模型执行前拒绝。只有显式 `cache=True` 的步骤才能在完整任务/模型/Skill/依赖版本身份一致时复用结果；失败带闭集 `failure_kind`，`fallback_model` 在重复 no_progress 后允许一次有界局部降级。

下游步骤运行前，调度器通过现有带权限和审计的 `materialise_artifact` 路径，把精确输入版本复制到目标会话。`dependency_capability.py` 提供单次能力，绑定源版本、目标会话和项目，避免 DAG 重复要求用户点击；它不能绕过 Guardian 复核，并在该次调用结束后立即失效。专家节点记录源版本→本地版本映射；模型只接收本地版本 ID，并被明确要求读取当前会话文件，不得再次调用 `restore_artifact_version` 或等待历史恢复审批；物化完成后才记录 Artifact 捕获游标，因此借来的输入不会被误报为新输出。缺少输入或物化失败会阻断融合/校验。

融合节点只接收声明的依赖版本。写作前插入 `evidence-steward`，从真实分析产物生成 `analysis_manifest.json` 和 `claims.json`；`paper-writer` 只能使用证据绑定声明，程序生成表格并嵌入真实图片。每次校验前，`evidence.py` 重算源 CSV 声明、检查声明是否进入 DOCX，并真实统计 `word/media/`；机器报告连同原始分析、证据包和最新论文交给最终校验节点。失败时最多执行两轮定点修复，只有最新机器报告通过才允许 DAG 成功。

最终校验模型只检查跨产物逻辑、因果过度推断、时间和引用支持，不重复猜测宿主已经完成的数值、声明、DOCX 或媒体检查。模型先写原始报告，宿主再通过 `canonical_validation_report` 合并：确定性结果直接保留，重复的模型检查明确列入 `suppressed_deterministic_duplicates`，模型 conclusion 不能覆盖宿主结论。原始报告留在内部会话供审计，图中和最终交付的 `validation_report.json` 是宿主权威版本；语义失败通过 `requires_human_review` 标记。

`graph.validation` 记录依赖错误、缺失输入、物化失败、融合确认、机器报告和校验 Artifact ID；`graph.scheduling` 记录关键路径宽度、独立会话、实际并发和耗时。图为 `done` 证明执行、确定性证据检查和校验均完成，不代表临床有效性、因果性或所有语义内容均已证明。

`evidence-retriever` 使用胜算云向量占位模型，并声明重排辅助模型。胜算云发现只读取环境变量**名称**，绝不读取值。以 `Shengsuanyun_` 或 `SHENGSUANYUN_` 开头的名称可推断 `text`、`image`、`embedding`、`rerank` 类别。目录中的 ID 仍是类别占位 ID，直到通过 `register_model()` 精确登记部署 ID；之后对应专家会选择该类别最新登记的胜算云 profile。settings 中的 `routing.model_profiles` 可填以模型 ID 为键的 JSON 对象（或 profile 对象列表），覆盖 `provider`、`description`、`strengths`、`category`、`cost_weight`、`latency_weight` 和 `quality_prior`。

图节点通用格式为 `{id,kind,label,status,detail}`。model 和 skill 节点保留 `model_id`、`skill_name`；专家步骤带 `step_index`、稳定 `step_id` 和 `depends_on`。每个 artifact 节点包含 `filename`、`content_type`、`version_id`、`artifact_ref`、`artifact_url`、`model_id`、`expert_id` 和产出步骤的 `skill_name` 列表；一步可对应多个 artifact 节点。`version_id`/`artifact_ref` 是同一个不可变精确版本 ID，`artifact_url` 是对应的精确版本 REST URL；元数据来自 `run_message` 返回值与 Store version 行，不从版本 ID 猜测文件名。pending/skipped 节点的产物元数据为 null；失败步骤已确认的产出仍保留具体字段。kind 为 `task`、`gate`、`expert`、`model`、`skill`、`artifact`；status 为 `pending`、`running`、`done`、`failed`、`skipped`。边保留 `{from,to,label}`，DAG 依赖边标记为 `depends_on`。图快照经 schema 37 写入 `routing_graphs`；schema 38 将既有 DAG 子会话标记为内部 `routing_step`；schema 39 新增只追加的 `routing_observations`，保存生产/shadow 决策与结果。两张表都禁止 Agent SQL 读取。调用 LLM 或 `run_message` 时不持有 Store 锁。

## REST

以下路径均位于 `/api/v1`：

- `GET /routing/catalog`：模型能力与可用状态、内置/自定义专家、启用 Skills、类别映射和当前组合配置；不包含密钥或自定义专家 system prompt。
- `PUT /routing/config`：校验并保存 `routing.planner_config` 中的模型能力、专家默认模型和 Skill 白名单；团队模式仅限管理员，新任务使用新目录，已冻结的旧计划不变。
- `POST /routing/run`：接收 `{request, project_id?, policy?}`，`policy` 为 `planner`（默认）、`production` 或 `adaptive`，返回带实际 `scheduling.execution_policy` 的图。普通新任务消息 body 也接受 `routing_policy`；另有仅供直接 Agent 调用的 `direct`，用于显式绕过任务路由，不在 UI 策略列表展示。
- `GET /routing/graph/{frame_id}`：返回最新执行图、当前 RoutePlan 和全部历史修订。
- `GET /routing/examples`：离线返回四组 RoutePlan+Graph，不执行模型回合，仍用于旧 DAG 路径的确定性演示。

## 文件清单

| 文件 | 职责 |
| --- | --- |
| [`__init__.py`](__init__.py) | 路由包公开门面。 |
| [`planner.py`](planner.py) | 默认模型初始规划、JSON 修复、子分解、失败恢复 Prompt，以及逐步模型/专家/Skill 路由。 |
| [`planner_runtime.py`](planner_runtime.py) | Planner 顺序控制、必需 Artifact 检查、文生图分派、有界恢复和图修订历史。 |
| [`registry.py`](registry.py) | 真实模型配置档、自定义专家、启用 Skills、内置目录、settings 覆盖与组合校验。 |
| [`classifier.py`](classifier.py) | 兼容 L1/L2/L3 门控、RoutePlan/ExpertStep、确定性回退和图投影。 |
| [`deployments.py`](deployments.py) | 不可变模型 profile/revision 引用、全局配置绑定和逐步骤部署解析。 |
| [`policy.py`](policy.py) | 多标签置信度、成本/历史感知候选、最小 Skill 作用域和无额外模型调用的 shadow 评估。 |
| [`evidence.py`](evidence.py) | 分析清单/声明契约、可计算 CSV 证据操作、精确声明文本检查、真实 DOCX 媒体计数和图级确定性证据报告。 |
| [`executor.py`](executor.py) | 顺序兼容路径、Planner/DAG 分派、ExecutionGraph、严格 Skill 作用域、依赖物化、Artifact 元数据和持久化。 |
| [`scheduler.py`](scheduler.py) | 依赖推断/校验、有界独立会话并行调度、分支失败处理、融合输入检查和结构/语义校验回执。 |
| [`README.md`](README.md) | 英文架构、REST、配置与文件清单。 |
| [`README_zh.md`](README_zh.md) | 中文架构、REST、配置与文件清单。 |

相关文件还有 [`../server/routing_routes.py`](../server/routing_routes.py)、[`../storage/routing.py`](../storage/routing.py) 和 `tests/test_routing_{registry,classifier,executor,planner,multistep,examples,scheduler}.py`。
