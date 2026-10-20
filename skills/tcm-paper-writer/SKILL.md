---
name: tcm-paper-writer
description: >
  中医真实世界研究论文写作：IMRaD 结构（前言/资料与方法/结果/讨论）章节
  草稿、图表 Artifact 生成（matplotlib，容器可能无中文字体——图题用英文
  或显式提示字体限制）、文献综述调用既有 science_search 连接器
  （PubMed/arXiv/OpenAlex）。引用必须逐条来自真实检索结果。
origin: openai4s
category: workflow
capabilities:
  network:
    mode: none
    domains: []

---

# 论文写作（Paper Writer）

把前面几步的队列、挖掘与统计结果组织成可投稿的中文论文草稿。**草稿是
起点不是终点：所有数字必须能回溯到本会话产出的 Artifact，所有文献必须
来自真实检索，结论措辞守住观察性研究边界。**

## 何时使用

- "把刚才的分析写成论文/写个初稿"类请求；
- 前置产物：cohort_flow.json、table1_baseline.csv、association_rules.csv、
  syndrome_distribution.csv 等（缺哪个就先回去跑对应 Skill）。

## 输入

研究题目与目标期刊（可选）；本会话已产出的 Artifact 清单（用
`host.artifacts()` 或直接引用工作区文件）。

## 1) IMRaD 章节草稿

按节生成 Markdown，每节一节文件，数字一律从 Artifact 读入再写入文稿，
不凭记忆填写：

- `01_introduction.md`（前言）：疾病负担、中医证候研究现状、本研究问题。
- `02_methods.md`（资料与方法）：数据来源（本院 HIS，约 12.9 万就诊/5 万
  患者，脱敏）、纳排标准（引用 cohort_flow.json 的每一步数字）、统计方法
  （与 tcm-rws-stats 实际用的检验一致，含退化声明）。
- `03_results.md`（结果）：基线表、证型分布、用药规律，按 Artifact 表格
  复述并引用图号。
- `04_discussion.md`（讨论）：与文献对照、机制探讨、**局限性**（单中心、
  回顾性、术语归一误差、多重比较、关联≠因果）。

## 2) 图表 Artifact（matplotlib）

容器内**可能没有中文字体**：图题、轴标签默认用英文（如 "Syndrome
distribution"），或在图上用拼音/英文缩写、图注用中文写在正文里。若强行
用中文标题，先确认字体，否则输出豆腐块。

```python
import matplotlib.pyplot as plt
import pandas as pd

dist = pd.read_csv("syndrome_distribution.csv").head(10)
fig, ax = plt.subplots(figsize=(7, 4))
ax.barh(dist["name_std"][::-1], dist["visits"][::-1])
ax.set_xlabel("Visits")
ax.set_title("Top syndrome patterns (cohort n = ...)")
fig.tight_layout()
fig.savefig("fig_syndrome_distribution.png", dpi=200)
plt.close(fig)
host.save_artifact("fig_syndrome_distribution.png")
```

（若中文标签显示为方块：运行环境里注册一个 CJK 字体，或把标签翻译成
英文——不要当作渲染成功交付。）

## 3) 文献综述（science_search 连接器）

用既有科学连接器检索 PubMed/arXiv/OpenAlex，**每条引用都必须是检索返回的
真实记录**（`{id, title, url, ...}`），不凭记忆编文献：

```python
hits = host.science.search(
    "pubmed", "traditional Chinese medicine breast hyperplasia syndrome", limit=10
)
for record in hits.get("results", []):
    print(record.get("title"), record.get("url"))
```

先 `host.science.list_databases()` 看当前可用的库；网络未开启时连接器会
报错，此时提示用户在 Settings → Network 开启，不要伪造参考文献。

## 输出 Artifact 约定

- `manuscript/01..04_*.md`：四个章节文件，逐个 `host.save_artifact(...)`。
- `fig_*.png` + 对应数据 CSV 已经在前文步骤落盘；图号与正文引用一致。
- `references.md`：检索到的文献清单（标题 + 来源库 + URL/DOI），正文中
  用 [1] 编号引用。
- 交付时向医生说明：草稿需医生审阅确认后方可用于投稿；数据口径以
  Artifact 为准。

## 注意

- 讨论部分的疗效性措辞一律改为"提示……相关/共现"，观察性数据不支持
  疗效断言。
- 所有 n 值与百分比必须能从 Artifact 数字复核；任何改口先改数据再改文。
