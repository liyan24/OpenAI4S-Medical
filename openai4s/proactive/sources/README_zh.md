# 主动科研 Source

[English](README.md)

本目录包含无副作用的 Source 契约与内置实现。Source 只把外部只读结果转换为 `SourceBatch`，绝不直接写 Store、创建 Ticket/Mandate/Assignment/Effect、调用 LLM、发送通知或修改外部系统；持久化与评估由 `SourceScheduler` 和 `IntakeService` 负责。

## 文件

| 文件 | 职责 |
| --- | --- |
| [`base.py`](base.py) | `Source`、`SourceContext` 与安全 `SourceError` 协议。 |
| [`doctor_request.py`](doctor_request.py) | 已认证且明确确认的医生 push 请求，不参与定时轮询。 |
| [`his_increment.py`](his_increment.py) | 固定 visit_key/科室/时间 SQL 模板，PG/SQLite 独立高水位，600 秒回看，有界批次和科室聚合事件。患者 key 仅用于游标去重和 hash，绝不进入事件正文。 |
| [`literature_watch.py`](literature_watch.py) | 复用 Stage 10 PubMed 查询，每 query 每批一个 digest；保存发表日期/PMID 游标和近期 PMID 去重集，只携带公开文献证据。 |
| [`data_quality.py`](data_quality.py) | 五条内置聚合计数规则，按 rule 独立提交游标，支持 threshold crossing 抑制，永不含患者级样本。 |
| [`README.md`](README.md) | 英文说明。 |
| [`README_zh.md`](README_zh.md) | 本中文说明。 |

## 运行时与配置

`ProactiveRuntime` 从 `Config.proactive.source_config_json`（`OPENAI4S_PROACTIVE_SOURCES_JSON`）读取以 `his_increment`、`literature_watch`、`data_quality` 为键的对象。总开关与各 `*_enabled` 开关必须同时开启，三个独立开关默认全关。这三个 Source 的运行时行始终使用 `shadow`，即使其他主动工单能力处于 manual 或 auto。

- `his_increment`：`allowed_dept_ids` 是显式白名单，空列表不会查询；`initial_position` 默认 `latest`，SQLite fallback 单独 opt-in。PG/SQLite 游标独立；双后端失败只返回安全 unavailable 错误，游标保持不动。
- `literature_watch`：管理员 `queries` 使用 `{query_id,pubmed_query,thread_key}`。Stage 10 科学连接器、网络与 egress 必须允许 PubMed。连接器拒绝映射 unavailable，绝不伪装为空 digest。
- `data_quality`：`rules` 只能引用内置模板 ID 与阈值。规则错误相互隔离；事件只含计数、阈值、规则版本、观察窗口和证据 hash。

调度器持久化 wall-clock `next_poll_at`，运行循环使用 monotonic 等待，并施加确定性 ±10% jitter；每个 Source 独立指数退避。启动恢复对逾期 Source 只补一次，不按错过周期补跑。外部调用均在读取 Source 行并释放 Store 锁之后执行。
