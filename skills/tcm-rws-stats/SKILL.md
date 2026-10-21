---
name: tcm-rws-stats
description: >
  真实世界研究（RWS）统计：队列描述统计、组间比较（sidecar group_compare
  两组构成对比：去重就诊数/组内占比/率差；卡方/t 检验/Mann-Whitney，
  scipy 缺失时用 pandas 近似并声明局限）、缺失与检验异常报告
  （lab_report.abnormal_flag、数据质量视角）。只做观察性描述与组间差异
  检验，不做疗效或因果结论。
origin: openai4s
category: workflow
capabilities:
  network:
    mode: none
    domains: []

---

# 真实世界研究统计（RWS Stats）

论文"结果"章节的统计底座：Table 1（基线特征）、组间比较、缺失与数据质量
报告。**合规边界：本库是观察性真实世界数据，只产出描述与组间差异检验，
不写疗效结论，不把相关说成因果。**

## 何时使用

- "描述一下这组患者""两组有没有差异""数据质量怎么样"类问题；
- 接在 tcm-cohort-builder 之后，产出供 tcm-paper-writer 引用。

## 输入

队列 visit_key 清单（cohort_visits.csv 或等价 SQL 过滤）与分组变量
（如证型、年龄段、首诊/复诊）。

## 1) 描述统计（一个 cell）

```python
import pandas as pd

cohort = host.his.query(
    "SELECT v.visit_key, v.patient_key, v.visit_time, v.visit_seq, "
    "       p.gender, p.birth_year "
    "FROM visit v JOIN patient p ON p.patient_key = v.patient_key "
    "WHERE v.dept_id = '013'",
    limit=10000,
)
cohort["age"] = (
    cohort["visit_time"].astype(str).str[:4].astype(int) - cohort["birth_year"]
)
desc = {
    "就诊数": int(len(cohort)),
    "患者数": int(cohort["patient_key"].nunique()),
    "女性占比": round(float((cohort["gender"] == "女").mean()), 4),
    "年龄均值±标准差": f"{cohort['age'].mean():.1f}±{cohort['age'].std():.1f}",
    "年龄中位数(IQR)": (
        f"{cohort['age'].median():.0f}"
        f"({cohort['age'].quantile(0.25):.0f}-{cohort['age'].quantile(0.75):.0f})"
    ),
    "人均就诊次数": round(float(len(cohort) / cohort["patient_key"].nunique()), 2),
}
pd.Series(desc).to_frame("value").to_csv("table1_baseline.csv")
host.save_artifact("table1_baseline.csv")
```

## 2) 组间比较

两科室（或任意两组）的构成对比用 sidecar `group_compare`：去重就诊数、
组内占比、率差，一个 cell 完成。目录名带连字符，用 `importlib` 导入：

```python
import importlib

rws = importlib.import_module("tcm-rws-stats.kernel")

diag = host.his.query(
    "SELECT v.dept_id, d.visit_key, d.name_std "
    "FROM diagnosis d JOIN visit v ON v.visit_key = d.visit_key "
    "WHERE d.diag_type = 'tcm'",
    limit=10000,
)
compare = rws.group_compare(diag, group_col="dept_id", item_col="name_std",
                            groups=("013", "014"))
print("组总量:", compare.attrs["group_totals"])
compare.to_csv("group_comparison.csv", index=False)
host.save_artifact("group_comparison.csv")
```

`share_diff` 是组 A 减组 B 的占比差，仅为描述性对比，不是显著性检验。

连续变量用 t 检验（近似正态）或 Mann-Whitney（偏态）；分类变量用卡方。
**scipy 在当前内核可用时优先**；不可用时用 pandas 给出描述性差异（均值差、
比例差）并在结果里显式声明"未做显著性检验，scipy 不在当前环境"——不要
静默省略检验类型说明。

```python
group_a = cohort[cohort["visit_seq"] == 1]["age"]
group_b = cohort[cohort["visit_seq"] > 1]["age"]
try:
    from scipy import stats as scipy_stats

    stat, p_value = scipy_stats.mannwhitneyu(group_a, group_b)
    test_note = f"Mann-Whitney U={stat:.0f}, p={p_value:.4f}"
except ImportError:
    test_note = (
        "scipy 不可用，仅描述性比较："
        f"首诊组中位年龄 {group_a.median():.0f} vs 复诊组 {group_b.median():.0f}"
    )
print(test_note)

# 分类变量：卡方（scipy）；退化路径只给比例表
crosstab = pd.crosstab(cohort["gender"], cohort["visit_seq"] == 1)
try:
    chi2, p_chi, dof, _ = scipy_stats.chi2_contingency(crosstab)
    print(f"卡方={chi2:.2f}, df={dof}, p={p_chi:.4f}")
except (ImportError, NameError):
    print(crosstab)
```

## 3) 缺失与异常报告（数据质量视角）

```python
quality = host.his.query(
    "SELECT "
    "  COUNT(*) AS rows_total, "
    "  SUM(CASE WHEN chief_complaint IS NULL OR chief_complaint = '' THEN 1 ELSE 0 END) AS chief_missing, "
    "  SUM(CASE WHEN tongue_raw IS NULL OR tongue_raw = '' THEN 1 ELSE 0 END) AS tongue_missing, "
    "  SUM(CASE WHEN pulse_raw IS NULL OR pulse_raw = '' THEN 1 ELSE 0 END) AS pulse_missing "
    "FROM visit WHERE dept_id = '013'"
)
lab_abnormal = host.his.query(
    "SELECT item_name, COUNT(*) AS n, "
    "  SUM(CASE WHEN abnormal_flag IS NOT NULL AND abnormal_flag <> '' "
    "           AND abnormal_flag NOT IN ('N', '正常', '0') THEN 1 ELSE 0 END) AS abnormal_n "
    "FROM lab_report GROUP BY item_name ORDER BY n DESC",
    limit=100,
)
lab_abnormal.to_csv("lab_abnormal_report.csv", index=False)
host.save_artifact("lab_abnormal_report.csv")
```

`abnormal_flag` 的具体取值先 `SELECT DISTINCT abnormal_flag ...` 探明再定
异常口径；缺失率高的字段在论文方法学局限里点名。

## 输出 Artifact 约定

- `table1_baseline.csv`：基线特征表（n、占比、均值±SD、中位数 IQR）。
- `group_comparison.csv`：每个变量一行——检验方法、统计量、p 值，以及
  "scipy 不可用"时的退化声明列。
- `lab_abnormal_report.csv`：检验项目异常率表。

## 合规边界（必须守住）

- 只写"组间存在/不存在统计学差异"，不写"某治疗有效/无效"。
- p 值必须带检验方法名与样本量；多指标比较时提醒多重检验问题。
- 分组后单元格 n<5 的计数不逐一列出（可识别风险），合并分组或标注"<5"。
