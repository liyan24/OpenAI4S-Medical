# 动态路由

[English](README.md)

本包按任务选择模型、专家和 Skill 白名单，并把执行过程投影为可持久化的节点/边图。全部实现只使用 Python 标准库。分析+可视化/写作的复合请求会拆成任意多个有序专家步骤，每步独立选择模型、目标和 Skill 白名单。代码任务以及 L1 模型分类无效或不可用时的回退仍由主 Agent 承担。

## 三层门控与执行

1. **L1 类别门**：确定性关键词选择 `data_analysis`、`visualization`、`writing`、`literature`、`vision` 或 `coding`。无法判定的请求通过 `openai4s.llm.chat` 调用一次 `k3`，进行小预算、无 Tool 的 JSON 分类。
2. **L2 专家门**：类别选择主专家；普通混合任务可再选一个辅助专家。`coding` 选择使用 `k3` 的 `main-agent`。分析+可视化/写作的复合任务先调用一次小预算、无 Tool 的 `k3`，规划 `{steps:[{expert,model,skill_names,role,objective}]}`。模型必须存在于 registry，Skill 必须属于所选专家或通用库。非法项被丢弃，未知专家步骤被省略，非法模型回退到该专家的目录模型。有效步骤少于两个、JSON 无效、超时或规划失败时，按识别到的意图确定性分解为 `data_analysis → visualization → writing`，不中断任务。`gates_json.l2.planning` 记录规划方法和被拒绝项。
3. **L3 Skill 门**：每一步只获得校验后的 Skill 白名单。`RoutingExecutor` 在步骤执行期间把白名单应用到 Host Skill 服务，结束后恢复原作用域。各步骤沿用现有 `SessionRunner.run_message` 签名，按顺序用所选模型执行。失败会把当前节点标为 failed、后续专家步骤标为 skipped，但已完成或失败步骤中实际确认的 Artifact versions 仍然保留。

`evidence-retriever` 使用胜算云向量占位模型，并声明重排辅助模型。胜算云发现只读取环境变量**名称**，绝不读取值。以 `Shengsuanyun_` 或 `SHENGSUANYUN_` 开头的名称可推断 `text`、`image`、`embedding`、`rerank` 类别。目录中的 ID 仍是类别占位 ID，直到通过 `register_model()` 精确登记部署 ID；之后对应专家会选择该类别最新登记的胜算云 profile。settings 中的 `routing.model_profiles` 可填以模型 ID 为键的 JSON 对象（或 profile 对象列表），覆盖 `provider`、`description`、`strengths` 和 `category`。

图节点通用格式为 `{id,kind,label,status,detail}`。model 和 skill 节点保留 `model_id`、`skill_name`；专家步骤及其节点带有从 1 开始的 `step_index`，重复专家/模型不会互相覆盖。每个 artifact 节点除通用字段外都包含 `filename`、`content_type`、`version_id`、`artifact_ref`、`artifact_url`、`model_id`、`expert_id`，以及产出步骤的 `skill_name` 列表；一步可对应多个 artifact 节点。`version_id`/`artifact_ref` 是同一个不可变精确版本 ID，`artifact_url` 是对应的精确版本 REST URL；元数据来自 `run_message` 返回值与 Store version 行，不从版本 ID 猜测文件名。pending/skipped 节点的产物元数据为 null；失败步骤已确认的产出仍保留具体字段。kind 为 `task`、`gate`、`expert`、`model`、`skill`、`artifact`；status 为 `pending`、`running`、`done`、`failed`、`skipped`。边保留 `{from,to,label}`。每个步骤后图快照都会经 schema 37 写入 `routing_graphs`。调用 LLM 或 `run_message` 时不持有 Store 锁。

## REST

以下路径均位于 `/api/v1`：

- `GET /routing/catalog`：模型与专家说明、可用状态和类别映射。
- `POST /routing/run`：接收 `{request, project_id?}`，同步分类并执行，返回执行图。
- `GET /routing/graph/{frame_id}`：返回最新持久化执行图。
- `GET /routing/examples`：离线返回队列、图表、论文和乳腺科用药共现网络复合任务四组 RoutePlan+Graph，不执行模型回合。复合样例使用确定性规划，因此该接口不依赖在线模型。

## 文件清单

| 文件 | 职责 |
| --- | --- |
| [`__init__.py`](__init__.py) | 路由包公开门面。 |
| [`registry.py`](registry.py) | ModelProfile/ExpertProfile 目录、通用 Skill、内置条目、settings 覆盖、仅按名称发现胜算云类别，以及精确模型登记。 |
| [`classifier.py`](classifier.py) | L1/L2/L3 门控、RoutePlan/ExpertStep、任意复合步骤、模型/Skill 校验、确定性回退和初始图投影。 |
| [`executor.py`](executor.py) | ExecutionGraph、按步骤调用 `SessionRunner.run_message`（model/plan/task_mode 可选）、临时 Skill 作用域、状态推进、具体多 Artifact 元数据、失败产物保留和持久化钩子。 |
| [`README.md`](README.md) | 英文架构、REST、配置与文件清单。 |
| [`README_zh.md`](README_zh.md) | 中文架构、REST、配置与文件清单。 |

相关文件还有 [`../server/routing_routes.py`](../server/routing_routes.py)、[`../storage/routing.py`](../storage/routing.py) 和 `tests/test_routing_{registry,classifier,executor,multistep,examples}.py`。
