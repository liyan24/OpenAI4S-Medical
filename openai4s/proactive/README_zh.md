# 主动科研工单

[English](README.md)

本目录承载主动科研工单的 provider-neutral 领域层与执行层。功能默认关闭，导入时不会创建 Engine、Source、模型客户端或服务单例。只有 `Config.proactive.enabled=true` 时，服务端组合根才安装执行能力。

## 文件

| 文件 | 职责 |
| --- | --- |
| [`__init__.py`](__init__.py) | 重新导出稳定领域类型与工具，不实例化服务。 |
| [`models.py`](models.py) | 仅使用标准库实现封闭枚举、frozen 值对象、canonical JSON 与 SHA-256、scope 检查、失败关闭的 Assessment，以及不可变 Mandate 约束。 |
| [`policy.py`](policy.py) | active Policy 的初始化、draft 激活与确定性十步 Gate；只有 Gate 能计算 strength 和安全 Mandate 模板。 |
| [`assessor.py`](assessor.py) | 无 Tool 的“输入不是命令”提示词、可注入 `AssessmentModelPort`、schema/证据校验、unavailable 映射及 provider/model/prompt/hash 审计。 |
| [`intake.py`](intake.py) | 有界 SourceEvent 校验、控制字符规范化、证据完整性检查、幂等入库与游标安全错误。 |
| [`scheduler.py`](scheduler.py) | 到期 Source 选择、Store 锁外外部轮询、确定性 jitter、独立指数退避、基于持久健康行的 source_error Attention 投影，以及 Intake 后 Eval。 |
| [`evals.py`](evals.py) | 带租约的 Eval 执行，坚持先 Gate 后模型，支持 shadow 建议、auto rule 校验与 unavailable Decision。 |
| [`tickets.py`](tickets.py) | Policy/hash/actor 重验、幂等 accept/stop、仅订阅者 resume/followup 状态检查，以及原子写入 Input 与人工 Assignment。 |
| [`assignments.py`](assignments.py) | 单 live Assignment 辅助、调用方提供的终态 Report，以及带超时的独立 auto/human/eval/effect 容量。 |
| [`effects.py`](effects.py) | 封闭 Effect handler 注册表、due claim、receipt、精确指数退避与确定性 jitter、租约不确定性和 supersede。 |
| [`engine.py`](engine.py) | 单写者命令队列、有界关闭屏障，以及 Eval/Assignment/Effect/Source 轮询的启动恢复。 |
| [`service.py`](service.py) | 面向 Host/REST 的窄应用服务，按 caller scope 投影、按 Ticket 状态分流续作、对 scope 变化重新评估，并在每次调用重新解析当前 Store。 |
| [`execution_context.py`](execution_context.py) | frozen Mandate 执行上下文与 scoped `ContextVar` 绑定，供 SessionRunner 和 Host 硬边界读取。 |
| [`executor.py`](executor.py) | 可信工单提示、plan/resume seed、`run_message` 状态映射、原子终态 Assignment/Report，以及 `run_assignment` Effect handler。 |
| [`delivery.py`](delivery.py) | 基于 `CompletionDeliveryService` 的精确 Artifact 版本增量检查、path-free manifest、格式/隐私/小样本检查及绑定 manifest 的疗效确认。 |
| [`sources/`](sources/) | 无副作用 Source 协议、医生明确请求 push，以及仅 shadow 的 HIS 增量、PubMed digest 和聚合数据质量 Source。 |

## 执行与对外适配

`ProactiveExecutor` 注入现有 `SessionRunner.run_message`，绝不自行构造 `AgentEngine`。普通 completed turn 只有具备 structured completion 证据和精确、已验证的 Artifact manifest 才能 ready。plan turn 以 waiting 和 plan Attention 结束；max_turns/no_progress 是 failed，cancelled 与 Guardian 阻断分别保持 stopped/blocked。

`openai4s.server.proactive_runtime.ProactiveRuntime` 是 opt-in 组合根。`build_app_server` 在 `SessionRunner` 后创建它，注册真实 Assignment handler 与仅写 receipt 的轻量 Effect，daemon 启动时调用 `recover()`，runner 停止时调用 `close()`。配置关闭时不创建 Engine 或 EffectExecutor，原 turn 路径不变。

Host 适配位于 `openai4s/host_dispatch.py`；三个模型可见控制位于 `openai4s/tools/proactive.py`；REST 位于 `openai4s/server/proactive_routes.py`，统一前缀 `/api/v1/proactive`。写请求必须携带幂等键及对应 policy/revision/manifest 预期值；调用身份来自 execution principal，绝不信任模型 JSON。`_m_proactive_resume` 与 REST resume 端点都会按 open waiting/blocked 追问或 ended resume 分流，不新增 followup 模型 Tool。

`ProactiveService` 公开 `status(actor, ticket_id=None, root_frame_id=None, status=None, limit=20, cursor=None)`、`accept(decision_id, expected_policy_version, expected_trigger_sha256, mandate_ack, actor, idempotency_key)`、`stop(ticket_id, expected_revision, reason, actor, idempotency_key)`、`resume(ticket_id, expected_revision, request, actor, idempotency_key)`、`followup(ticket_id, request, actor, idempotency_key)` 和 `resolve_attention(report_id, expected_manifest_sha256, resolution, comment, actor, idempotency_key)`。

followup/resume 均持久化 `proactive_inputs`，同一 actor/client_request 重放返回原路由。只有 open 的 `waiting`/`blocked` Ticket 接受追问，ended Ticket 走 resume。project 或 department scope 有任何变化时，经 Intake 创建新的 explicit 医生请求 Trigger 并调用 `EvalService.run_once`，绝不在旧 Mandate 下直接执行；返回 `scope_expansion_requires_eval`，人工接受新 Decision 后才创建独立 Ticket 与 Mandate。
