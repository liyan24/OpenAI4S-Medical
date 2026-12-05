# 证据约束写作 Skill

仅用标准库实现科研写作工作流：先建立分析清单和声明账本，再从精确数据源生成表格/图片，确定性核验声明和 DOCX 媒体，最后仅修复失败声明，最多两轮。不负责检索来源，也不证明临床有效性。

## 文件

| 文件 | 职责 |
| --- | --- |
| [`SKILL.md`](SKILL.md) | P0–P3 证据包、约束写作、确定性核验和有界修复流程。 |
| [`kernel.py`](kernel.py) | `evidence_templates` 与 `check_evidence_bundle`，复用生产模块 `openai4s.routing.evidence`。 |
| [`README.md`](README.md) | 英文范围与文件清单。 |
| [`README_zh.md`](README_zh.md) | 中文范围与文件清单。 |
