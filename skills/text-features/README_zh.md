# Text Features Skill

从自由文本得到校准过的数值特征，对着有监督目标来建模，测试集在方案冻结之后只用一次。主模型提出问题，TypeSafe Jev 逐行作答，本 sidecar 负责拟合和评估。每个特征都保留来源问题和测量误差，**不是**人工金标准。实验能力开启时，用户选中的行文本会发往托管在美国的服务。加载时可以把 [`kernel.py`](kernel.py) 挂进常驻的 Python 内核。


## 文件

| 文件 | 职责 |
| --- | --- |
| [`SKILL.md`](SKILL.md) | 什么时候适合用（大量自由文本、有监督目标）、什么时候不适合（小样本、没有标签、敏感数据）；如何打开 `text_features`；行文本会外发；Jev 特征不是人工金标准；以及 `propose_questions`、`featurize`、`run_feature_study` 怎么调用。 |
| [`kernel.py`](kernel.py) | 可选 sidecar。`propose_questions` 用 `host.llm` 提出 Noul/Score 问题并校验去重。`featurize` 对每一行调用 `host.judge("features.custom")`：每个 Noul 一列 P(yes)，每个 Score 两列（归一化期望档位和分布标准差），`unavailable` 填 NaN 并计数。`run_feature_study` 复用 `audit-dataset`、`plan-ml-experiment` 和 `evaluate-model`，只在开发集上改问题，测试集冻结后评一次。numpy/pandas/sklearn 都是可选的延迟导入。 |
