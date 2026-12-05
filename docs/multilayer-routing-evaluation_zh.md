# 多层门控路由实验设计与实施

[English](multilayer-routing-evaluation.md)

## 1. 实验要回答的问题

本实验不把“用了多个模型”当作收益，而检验四个可证伪假设：

- **H1：L2 的任务分解有价值。** 复合科研任务所需专家和模型的召回率高于固定模型与仅 L1 路由。
- **H2：L3 的最小权限约束有价值。** 在相同 L1+L2 计划下，完整三层路由减少每一步可调用的 Skill 数量及任务无关 Skill 暴露。
- **H3：端到端产物更好。** 在真实模型执行中，完整路由提高“执行完成且必需 Artifact 齐全”的比例，并提高独立盲评质量。
- **H4：收益需要扣除开销。** 多步骤可能增加专家调用、token、费用和时延；这些指标必须与收益一起报告，不能预设多层路由更便宜。

离线实验只检验 H1/H2 和调用步骤数。只有在线真实执行才能检验 H3，不能用离线标签或 fake model 分数替代。

## 2. 对照组与唯一变量

| 组别 | L1 类别 | L2 专家/多步规划 | L3 Skill 白名单 | 用途 |
| --- | --- | --- | --- | --- |
| `fixed_default` | 关闭 | 固定 `main-agent + k3`，单步 | 关闭 | 单模型基线 |
| `l1_only` | 开启 | 只保留主专家，单步 | 关闭 | 测量只做类别路由的收益 |
| `l1_l2` | 开启 | 开启，与完整组使用同一计划 | 关闭，提示中也不给 Skill 清单 | 隔离 L3 的增量作用 |
| `multi_layer` | 开启 | 开启 | 开启，并逐步骤强制作用域 | 完整方案 |

所有组使用相同任务、数据连接、模型目录、执行器和 Artifact 判定。每次运行使用新会话；完整生产执行路径不被修改，消融开关只存在于 `harness/evals/multilayer_routing.py`。

## 3. 数据集与防泄漏

`harness/evals/multilayer_routing_cases.json` 含 16 个带人工预期标签的案例：8 个开发集、8 个测试集，覆盖简单/复合任务，以及队列、聚类、共现网络、症候转移、关联规则、文献、图像、写作和编码。`multilayer_routing_cases.lock` 固定全部案例的 SHA-256。

- 开发集用于检查实现和估计实验方差。
- 测试集只能在方案、阈值和代码冻结后，用 `--split test --confirm-test` 做最终确认；不能根据测试结果继续调案例或路由。
- 当前 8+8 是试点集，不足以代表全部中医科研任务。正式实验应扩到至少 30 个案例，并由领域专家复核标签。
- `expected_experts/models` 衡量架构是否符合预先声明的设计，不证明临床结论正确。

## 4. 指标与判定规则

### 4.1 离线路由指标

- `category_accuracy`：主类别与人工标签一致的比例。
- `expert_exact_match`：有序专家序列完全一致的比例，可发现漏步骤和多步骤。
- `expert_recall` / `model_recall`：预期专家/模型被覆盖的比例，支持模型包括 embedding 的 rerank 辅助模型。
- `skill_exposure`：每一步理论上可访问的 Skill 数的平均值；无 L3 或主 Agent 不受限时为整个目录，而非声称这些 Skill 都被实际加载。
- `irrelevant_skill_exposure`：暴露集合中不属于本案例相关 Skill 的数量。
- `expert_steps`：计划或实际执行的专家步骤数，是开销而非质量指标。

### 4.2 在线主要与次要终点

**主要终点 `task_success`**：路由图最终为 `done`，并且每种 `required_artifacts` 都至少有一个状态为 `done`、带精确 `version_id` 的 Artifact。论文/调查报告只接受 `.docx`，图只接受常见图片或 PDF，分析表只接受结构化数据文件。Markdown 不会被冒充为 Word 产物。

次要终点：

- `graph_completed`：只看执行是否完成，用于区分执行失败与产物缺失。
- `artifact_coverage`：必需 Artifact 类型的覆盖比例。
- 盲评 `overall/correctness/completeness/faithfulness/reproducibility`：各 1–5 分，分别评价总体适用性、方法与数值正确性、完整性、证据忠实性和可复现性。
- `latency_ms`、真实 `input_tokens/output_tokens/cost_usd`、实际专家步骤数。规划器返回的 token 会计入；没有供应商价格时不估算规划器美元费用，`cost_usd=null` 不等于免费。

预先声明的成功判据：完整组相对 `fixed_default` 和 `l1_only` 的 `task_success` 配对差值 95% CI 下限大于 0；盲评质量作为支持性证据。与 `l1_l2` 的比较主要检验 L3 是否减少暴露并改善执行约束，不要求它再次提高专家召回。若时延/token 明显上升，应明确写成收益—开销权衡。

## 5. 在线配对、随机化与统计

1. 每个案例、每次重复都运行全部对照组；组内顺序由固定种子随机打乱，降低时间、缓存和服务波动造成的偏倚。
2. 各组使用新会话，但共享同一版本化数据集和配置。串行执行，避免并发资源竞争污染时延。
3. 建议每案例至少重复 5 次，并保存模型版本、代码版本、数据快照和随机种子。
4. 重复运行不是独立样本。统计时先在每个案例内对重复取均值，再以案例为配对单位计算 `multi_layer - baseline`。
5. 对案例差值做 2000 次配对 bootstrap，报告 95% 百分位 CI、绝对差和相对变化。案例数少于 2 时 CI 返回 `null`，不制造显著性。
6. 至少两名评审只看随机排序的 `.blind.json` 和精确 Artifact，不看主报告、路由图、模型名或组名。先汇总每名评审，再对每个产物取评审均值。

## 6. 运行方法

离线开发集，不访问模型、网络或密钥：

```bash
uv run python -m harness.evals.multilayer_routing \
  --split dev --output docs/multilayer-routing-offline-dev.json
```

小规模在线连通性检查（8 个真实流程，会产生供应商调用）：

```bash
uv run python -m harness.evals.multilayer_routing \
  --live --split dev --repeat 1 \
  --policies fixed_default,multi_layer \
  --output /tmp/routing-live-pilot.json
```

正式配对实验默认 8×4×5=160 个流程，另有规划/分类调用，应先确认调用预算：

```bash
uv run python -m harness.evals.multilayer_routing \
  --live --split dev --repeat 5 --seed 20261129 \
  --data-dir /tmp/openhis-routing-eval-data \
  --output /tmp/routing-live-dev.json
```

`--data-dir` 隔离实验会话与 Artifact；HIS/Neo4j 和模型仍使用应用的环境配置，不读取或打印密钥。默认使用真实 k3 规划器；`--deterministic-planner` 仅用于额外消融。每个在线运行生成主报告和仅供评审的 `*.blind.json`。

评分文件示例：

```json
[
  {
    "review_id": "从 blind 文件复制",
    "reviewer_id": "reviewer-a",
    "scores": {
      "overall": 4,
      "correctness": 5,
      "completeness": 4,
      "faithfulness": 5,
      "reproducibility": 4
    }
  }
]
```

合并评分不会重新执行模型：

```bash
uv run python -m harness.evals.multilayer_routing \
  --report /tmp/routing-live-dev.json --scores /tmp/routing-scores.json \
  --output /tmp/routing-live-dev-scored.json
```

## 7. 当前开发集实测结果

完整原始结果在 [`multilayer-routing-offline-dev.json`](multilayer-routing-offline-dev.json)，以下为 8 个开发集案例、32 个离线路由计划的描述性结果：

| 指标 | 固定 k3 | 仅 L1 | L1+L2 | 完整三层 |
| --- | ---: | ---: | ---: | ---: |
| 主类别准确率 | 0% | 87.5% | 87.5% | 87.5% |
| 专家序列完全匹配 | 12.5% | 37.5% | 75% | 75% |
| 所需专家召回 | 12.5% | 58.33% | 100% | 100% |
| 所需模型召回 | 39.58% | 60.42% | 100% | 100% |
| 平均 Skill 暴露/步 | 10 | 10 | 10 | 2.667 |
| 平均无关 Skill 暴露/步 | 8 | 8 | 8 | 1.708 |
| 平均专家步骤 | 1 | 1 | 1.875 | 1.875 |

相对固定 k3，完整路由的专家召回绝对提高 **87.5 个百分点**，模型召回提高 **60.42 个百分点**；相对 L1+L2，Skill 暴露减少 **73.33%**，无关 Skill 暴露减少 **78.65%**。新增证据 Skill 后，本表已于 2026-11-30 从原始报告重新计算。

负结果也必须保留：

- 一个只需绘图的案例被多拆了队列分析步骤，因此完整组专家序列完全匹配只有 75%，不是 100%。
- 一个案例的主类别与人工标签不一致，说明关键词主类别仍需改进。
- 完整组与 L1+L2 的专家/模型召回相同；L3 的离线增量收益是权限收缩，不是更准的模型选择。
- 平均专家步骤相对固定组增加 87.5%，在线时延和 token 很可能增加，必须实测。

这些数字证明的是**开发集上的路由覆盖和权限收缩机制有效**，尚不能证明真实论文质量、临床正确性或统计显著性。本轮未发起付费在线实验，因此没有真实 `task_success`、盲评质量、token 或时延结论。

## 8. 代码入口

- `harness/evals/multilayer_routing.py`：案例校验、四组消融、离线/在线执行、Artifact 判定、配对 bootstrap、盲评合并和 CLI。
- `harness/evals/multilayer_routing_cases.json`：版本化开发/测试案例。
- `harness/evals/multilayer_routing_cases.lock`：案例完整性锁。
- `tests/test_multilayer_routing_eval.py`：离线计分、消融边界、真实 Store/执行图、精确 Artifact、token、盲评和统计回归测试。
