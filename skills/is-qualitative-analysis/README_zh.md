# IS 质性研究分析

基于 AlterLab 质性分析技能的 MIT 许可适配版，面向信息系统研究中的访谈与案例分析。保留证据定位、负面案例和研究者反思，区分编码信度与反思式主题分析，并提供小型标准库名义分类一致性助手。无需额外依赖或联网。

助手返回 Krippendorff alpha、双编码者 Cohen kappa、观察到的两两一致比例及缺失审计。它不计算置信区间、不自动确定主题，也不证明研究有效。未支持的设计和不可估计的系数会明确报告。


## 文件

| 文件 | 职责 |
| --- | --- |
| [`SKILL.md`](SKILL.md) | 技能发现、方法选择、基于 Artifact 的可运行编码示例及报告要求。 |
| [`kernel.py`](kernel.py) | 校验输入后计算名义分类点估计和缺失审计，不进行 I/O。 |
| [`analysis-guide.md`](analysis-guide.md) | 方法区分、来源定位、案例比较和负面案例。 |
| [`agreement-guide.md`](agreement-guide.md) | 系数定义、适用边界、不确定性及人机比较。 |
| [`UPSTREAM.json`](UPSTREAM.json) | 精确上游提交、源文件 SHA-256 及适配映射。 |
| [`LICENSE`](LICENSE) | AlterLab 原始 MIT 许可证。 |
| [`NOTICE.md`](NOTICE.md) | 署名、本地修改和继承的 MIT 声明。 |

## 来源与边界

源仓库为 `AlterLab-IEU/AlterLab-Academic-Skills`，固定提交为 `e4836c08a20da195a11f30f203a8cf23ec30aa95`，仅适配 MIT 许可的 `skills/social-science-workflow/alterlab-qualitative-analysis` 模块。

这是经过适配的内置技能；`origin: openai4s` 表示分发渠道，不表示原创作者。适配移除了依赖原技能套件的调用，修正了单类别 kappa 和输入校验，并未引入上游带非商业限制的研究流水线模块。详见 [`NOTICE.md`](NOTICE.md)。
