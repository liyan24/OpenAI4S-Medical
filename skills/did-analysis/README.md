# DiD Analysis

[中文说明](README_zh.md)

Analyze researcher-defined panel interventions in a fixed order: traditional
DiD, dynamic event study, fake-time/fake-group placebo checks, then applicable
staggered group-time ATT or common-time triple differences. Keep treatment-source
declarations, original observations, assignment clusters and all requested results.


## Usage and scope

Load `did-analysis` through the Skill loader and import its `kernel` sidecar as
shown in `SKILL.md`. Estimation is pure standard library; optional figures require
matplotlib in the scientific environment. Input is a long panel with explicit
integer periods and observed exposure (or a fixed adoption cohort for staggered
analysis). Default incomplete-sample handling refuses estimation; an explicit
complete-case choice records excluded entities. Filled outcomes are excluded.

Traditional DiD uses per-entity pre/post means with cluster CR1 Student-t inference.
Event study retains joint covariance. Fake dates cannot include genuine treatment,
and fake groups are whole clusters selected only from never-treated controls.
Random fake-group distributions are descriptive diagnostics. Staggered estimates
are unconditional group-time contrasts with explicit comparison membership and
aggregation weights. DDD is restricted to unconditional common-time 2×2×2 designs.
Conditional/DR estimation, simultaneous bands and general staggered DDD require
additional justified estimators; the sidecar does not claim those capabilities.

## Files

| File | Responsibility |
| --- | --- |
| [`SKILL.md`](SKILL.md) | Researcher intake, ordered executable analysis recipes, placebo rules, derivative selection and interpretation boundaries. |
| [`kernel.py`](kernel.py) | Audited stdlib estimation, cluster inference, dynamic/placebo/derivative results, provenance and deterministic exports; optional diagnostic figures. |
| [`method-notes.md`](method-notes.md) | Formulas, estimands, uncertainty conventions, comparison/weight rules and primary methodological sources. |

Development is recorded in [`docs/skill-development.md`](https://github.com/PKU-YuanGroup/OpenAI4S/blob/main/docs/skill-development.md).
The independent experiment is [`experiments/did-skill-validation/`](https://github.com/PKU-YuanGroup/OpenAI4S/blob/main/experiments/did-skill-validation/README.md).
These checks validate behavior and numerical calculations, not a real study's
identifying assumptions.
