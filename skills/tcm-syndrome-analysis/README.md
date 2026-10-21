# TCM Syndrome Analysis Skill

证候分析 Skill：证型分布统计（区分 `is_stage` 分期标签）、证-症-药共现网络
（networkx Louvain 社区发现，缺依赖时退化为共现度数表并显式声明）、
基于 `visit_seq` 自连接的证候时序转移。产出分布表、社区/共现表、转移表三
类 Artifact。

## Install

A Skill is a directory of files, so installing one is copying that directory
somewhere an agent looks. With Node 18+ and `git` on `PATH` (npm resolves a
`github:` spec through it), and nothing cloned:

```bash
npx github:PKU-YuanGroup/OpenAI4S install tcm-syndrome-analysis --target claude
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
  | tar -xz --strip-components=2 OpenAI4S-main/skills/tcm-syndrome-analysis
python3 -m zipfile -c tcm-syndrome-analysis.zip tcm-syndrome-analysis
```

The click-through form of that same download is the
[repository zip](https://github.com/PKU-YuanGroup/OpenAI4S/archive/main.zip),
which is also the route to take on Windows: extract it and copy
`skills/tcm-syndrome-analysis/` out
(`unzip main.zip 'OpenAI4S-main/skills/tcm-syndrome-analysis/*'` unpacks only
that directory). If you already run OpenAI4S there is nothing to install — the
wheel ships every bundled Skill, and a bundled Skill takes precedence over a
same-named copy in `<data_dir>/user-skills`. Targets, provenance, and what the
installer refuses to do:
[`tools/skills-installer/`](../../tools/skills-installer/README.md).

## Files

| Path | Responsibility |
| --- | --- |
| [`SKILL.md`](SKILL.md) | Agent 入口：分布/共现网络/时序三段 sidecar 调用模板、退化路径说明、Artifact 约定。 |
| [`kernel.py`](kernel.py) | `cooccurrence_edges` / `network_communities` / `syndrome_transitions` 的惰性 pandas（+可选 networkx）实现。 |
