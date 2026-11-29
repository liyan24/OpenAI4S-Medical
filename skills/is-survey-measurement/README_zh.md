# IS 问卷测量

[English](README.md)

面向信息系统研究的问卷分析：明确构念与题项定义、反向计分、缺失数据决策、有序 CFA，以及信度和群体比较的解释边界。复用现有数据审计与文献技能。这是测量分析配方，不是已验证的问卷或因果模型。


## 运行条件与范围

计分使用 Python 标准库。分析示例使用 OpenAI4S 独立 R 内核及可选 `lavaan` 包；有序观测量表的信度可选用 `semTools`。缺少 R 或分析包时会明确报告，不自动安装，也不编造结果。分析无需网络，不增加核心依赖。不需要 `kernel.py` sidecar 或外部 MCP。

## 归属与适配

改编自 AlterLab-IEU/AlterLab-Academic-Skills，精确提交记录在 `UPSTREAM.json`。该仓库的 SEM/心理测量单技能声明为 MIT。保留的 `LICENSE` 是上游声明；`origin: openai4s` 表示随项目分发，不表示原创归属。适配版明确拟合阈值及仅用载荷计算 omega 的模型假设，使用 OpenAI4S 资源读取、本地文件和现有技能替代 Claude 专用工具及不可用的兄弟技能。

## 文件

| 文件 | 职责 |
| --- | --- |
| [`SKILL.md`](SKILL.md) | 范围、题项审计与计分配方、可选有序 CFA、产物和解释要求。 |
| [`method-notes.md`](method-notes.md) | 拟合、基于模型的信度、有序与连续测量不变性及不受支持的比较。 |
| [`UPSTREAM.json`](UPSTREAM.json) | 固定仓库版本、源文件 SHA-256、许可依据与适配映射。 |
| [`LICENSE`](LICENSE) | 上游仓库的原样 MIT 声明。 |
| [`NOTICE.md`](NOTICE.md) | 上游归属、适配范围与继承的 MIT 声明。 |
