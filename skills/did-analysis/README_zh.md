# DiD 分析

[English](README.md)

针对科研人员明确界定的面板干预，按固定顺序执行传统 DiD、动态事件研究、
伪时点／伪处理组安慰剂检验，再根据设计使用分批处理 group-time ATT 或共同
处理时点的三重差分。保留事件来源声明、原始观测、处理分配聚类和全部请求结果。


## 使用与范围

通过 Skill loader 加载 `did-analysis`，按 `SKILL.md` 导入其 `kernel` sidecar。
估计只依赖标准库；可选绘图需要科学环境中的 matplotlib。输入为明确整数时期的
长格式面板和实际处理状态；分批处理使用固定采用 cohort。缺省处理方式拒绝
不完整样本；显式选择完整案例分析时记录被排除的实体。填补的结果值不计为观测。

传统 DiD 使用逐实体的前后期均值，按分配聚类计算 CR1 协方差和 Student-t 推断。
事件研究保留联合协方差。伪时点不能混入真实处理，伪处理组只从真正从未处理的
对照中选择完整聚类。随机伪组分布属于描述性诊断。分批估计是无条件 group-time
对比，明确记录比较组和聚合权重。DDD 限于无条件、共同处理时点的 2×2×2 设计。
条件／双重稳健估计、同时置信带和一般分批 DDD 需要另选有依据的估计器；sidecar
不宣称具备这些能力。

## 文件

| 文件 | 职责 |
| --- | --- |
| [`SKILL.md`](SKILL.md) | 科研设计信息收集、按顺序执行的分析配方、安慰剂规则、衍生方法选择和解释边界。 |
| [`kernel.py`](kernel.py) | 经审计的标准库估计、聚类推断、动态／安慰剂／衍生结果、来源记录与确定性导出，以及可选诊断图。 |
| [`method-notes.md`](method-notes.md) | 公式、估计目标、推断约定、比较组／权重规则及主要方法来源。 |

开发过程见 [`docs/skill-development_zh.md`](https://github.com/PKU-YuanGroup/OpenAI4S/blob/main/docs/skill-development_zh.md)。
独立实验见 [`experiments/did-skill-validation/`](https://github.com/PKU-YuanGroup/OpenAI4S/blob/main/experiments/did-skill-validation/README_zh.md)。
这些检查验证行为和数值计算，不能验证具体实证研究的识别假设。
