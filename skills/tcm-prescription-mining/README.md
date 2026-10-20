# TCM Prescription Mining Skill

处方用药规律挖掘 Skill：用药频次（按就诊覆盖去重计数）、药-药与证-药关联
规则（support/confidence/lift）、经典方匹配（`matched_formula`/`match_score`）
概况。关联规则为纯 pandas 实现，大表在 SQL 侧聚合、规则在内核计算，只把
摘要表写成 Artifact。

## Install

A Skill is a directory of files, so installing one is copying that directory
somewhere an agent looks. With Node 18+ and `git` on `PATH` (npm resolves a
`github:` spec through it), and nothing cloned:

```bash
npx github:PKU-YuanGroup/OpenAI4S install tcm-prescription-mining --target claude
```

`--target claude` writes to `~/.claude/skills`, `claude-project` to
`./.claude/skills`, `openai4s` to `<data_dir>/user-skills`, and `--dir <path>`
to anywhere you name. The resolved absolute path is printed before anything is
written there, and `--dry-run` stops at that plan. A reinstall refuses to
overwrite a copy you have edited or one it did not install, and `uninstall`
removes only the files it wrote. npm 0.2.0 does not include this recipe. Use the
GitHub installation command above.

Without Node, take the directory itself — and turn it into a `.zip` if an upload
field wants one. The tarball is the whole repository (over 100 MB), and the pipe
is a POSIX shell recipe (macOS, Linux, WSL) that extracts only this directory:

```bash
curl -L https://codeload.github.com/PKU-YuanGroup/OpenAI4S/tar.gz/refs/heads/main \
  | tar -xz --strip-components=2 OpenAI4S-main/skills/tcm-prescription-mining
python3 -m zipfile -c tcm-prescription-mining.zip tcm-prescription-mining
```

The click-through form of that same download is the
[repository zip](https://github.com/PKU-YuanGroup/OpenAI4S/archive/main.zip),
which is also the route to take on Windows: extract it and copy
`skills/tcm-prescription-mining/` out
(`unzip main.zip 'OpenAI4S-main/skills/tcm-prescription-mining/*'` unpacks only
that directory). If you already run OpenAI4S there is nothing to install — the
wheel ships every bundled Skill, and a bundled Skill takes precedence over a
same-named copy in `<data_dir>/user-skills`. Targets, provenance, and what the
installer refuses to do:
[`tools/skills-installer/`](../../tools/skills-installer/README.md).

## Files

| Path | Responsibility |
| --- | --- |
| [`SKILL.md`](SKILL.md) | Agent 入口：何时用、输入、一个 cell 的计算流程、Artifact 约定与合规边界。 |
| [`kernel.py`](kernel.py) | `herb_frequencies` / `association_rules` / `cross_association_rules` / `formula_match_summary` 的惰性 pandas 实现。 |
