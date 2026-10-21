---
name: tcm-cohort-builder
description: >
  真实世界研究队列构建与纳排：按科室/中医或西医诊断/证型/日期范围筛选就诊
  与患者，逐步记录 CONSORT 式纳入排除流程数字，队列清单与流程图数据存为
  Artifact。任何"某某病的患者有多少/筛一组病例"类任务用它。
origin: openai4s
category: workflow
capabilities:
  network:
    mode: none
    domains: []

---

# 中医队列构建（Cohort Builder）

把"我想研究乳腺科乳癖肝郁气滞证的患者"变成一份可复现的队列：明确的纳排
标准、每一步的剩余就诊数/患者数（CONSORT 式流程）、以及落盘的队列清单。

## 何时使用

- 用户要"筛病例/建队列/统计某类患者数量"时；
- 是几乎所有 RWS 分析的第一步：先建队列，再交给 tcm-prescription-mining /
  tcm-syndrome-analysis / tcm-rws-stats 做分析。

## 输入

与用户确认：科室（`dept_id`）、诊断（中医 `diag_type='tcm'` 或西医 `'wm'` 的
`name_std`）、证型（`syndrome.name_std`）、日期范围、是否仅首诊
（`first_visit_flag_derived`）。诊断/证型名称不确定时，先查
`SELECT name_std, COUNT(*) FROM diagnosis GROUP BY name_std` 或 `terminology`
台账让用户挑，不要猜。

## 步骤（尽量一个 cell 完成）

原则：**筛选在 SQL 里逐步做，每步记录剩余数**；只把最终的 visit_key 清单和
流程数字拉出来。visit 级筛选用 `visit_key IN (SELECT ...)` 子查询，避免把
大表拉进内核再过滤。

```python
import json

# 每步一行：(步骤说明, 剩余就诊数, 剩余患者数)
flow = []

base = host.his.query(
    "SELECT COUNT(*) AS n, COUNT(DISTINCT patient_key) AS p FROM visit"
)
flow.append(("全部就诊", int(base["n"][0]), int(base["p"][0])))

step = host.his.query(
    "SELECT COUNT(*) AS n, COUNT(DISTINCT patient_key) AS p FROM visit "
    "WHERE dept_id = '013' AND visit_time >= '2021-01-01' AND visit_time < '2024-01-01'"
)
flow.append(("限定科室与日期范围", int(step["n"][0]), int(step["p"][0])))

step = host.his.query(
    "SELECT COUNT(*) AS n, COUNT(DISTINCT v.patient_key) AS p FROM visit v "
    "WHERE v.dept_id = '013' AND v.visit_time >= '2021-01-01' AND v.visit_time < '2024-01-01' "
    "AND EXISTS (SELECT 1 FROM diagnosis d WHERE d.visit_key = v.visit_key "
    "            AND d.diag_type = 'tcm' AND d.name_std = '乳癖')"
)
flow.append(("纳入：中医诊断=乳癖", int(step["n"][0]), int(step["p"][0])))

# 最终队列清单（visit_key + 分组所需的最小字段，不含自由文本）
cohort = host.his.query(
    "SELECT v.visit_key, v.patient_key, v.visit_time, v.visit_seq "
    "FROM visit v WHERE v.dept_id = '013' "
    "AND EXISTS (SELECT 1 FROM diagnosis d WHERE d.visit_key = v.visit_key "
    "            AND d.diag_type = 'tcm' AND d.name_std = '乳癖')",
    limit=10000,
)
flow.append(("最终队列", int(len(cohort)), int(cohort["patient_key"].nunique())))

cohort.to_csv("cohort_visits.csv", index=False)
with open("cohort_flow.json", "w", encoding="utf-8") as fh:
    json.dump(
        {"steps": [{"label": s, "visits": n, "patients": p} for s, n, p in flow]},
        fh, ensure_ascii=False, indent=2,
    )
host.save_artifact("cohort_visits.csv")
host.save_artifact("cohort_flow.json")
```

排除标准（如排除妊娠、合并恶性肿瘤）按同样模式追加：每排除一条，记录一条
"排除：原因 → 剩余数"。

## 输出 Artifact 约定

- `cohort_visits.csv`：队列 visit_key 清单 + 最小分组字段（不含主诉等自由
  文本——队列清单不含自由文本，后续分析按需再查）。
- `cohort_flow.json`：CONSORT 式流程数字数组，供论文写作 Skill 直接引用。
- 回复里必须复述：每一步的纳入/排除条件与剩余例数，让医生确认口径。

## 注意

- `visit_seq` / `first_visit_flag_derived` 是 ETL 重算值，"仅首诊"用
  `first_visit_flag_derived = 1`，不要自己排序推断。
- 证型筛选默认加 `is_stage = false`（排除分期标签；布尔字面量写法 PG/SQLite
  两库兼容，PG 会拒绝 `= 0`），除非用户明确要分期证候。
- 队列例数小（如 n<30）时提醒用户统计功效问题；任何分组 n<5 时提醒可识别
  风险（见系统提示的 HIS 隐私条款）。
