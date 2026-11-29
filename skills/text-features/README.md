# Text Features Skill

Calibrated numeric features from free text, for a supervised target, with a
frozen test split. The main model proposes questions; TypeSafe Jev answers
every selected row; this sidecar fits and evaluates. Features keep their
source question and measurement error. They are not a human gold standard.
Selected row text is sent to a US-hosted service when the experimental
capability is on. Loading the Skill may attach [`kernel.py`](kernel.py) to
the persistent Python kernel.


## Files

| File | Responsibility |
| --- | --- |
| [`SKILL.md`](SKILL.md) | When the skill fits (lots of free text, a supervised target) and when it does not (small samples, no label, sensitive data); how to turn on `text_features`; that row text leaves the machine; that Jev features are not a human gold standard; and how to call `propose_questions`, `featurize`, and `run_feature_study`. |
| [`kernel.py`](kernel.py) | Optional sidecar. `propose_questions` asks `host.llm` for Noul/Score questions and validates them. `featurize` calls `host.judge("features.custom")` per row: one P(yes) column per Noul, expected level and spread per Score, NaN on unavailable rows. `run_feature_study` reuses `audit-dataset`, `plan-ml-experiment`, and `evaluate-model`, edits questions on the development split only, and scores the test split once. numpy/pandas/sklearn are optional lazy imports. |
