# TCM RWS Stats Skill

真实世界研究统计 Skill：队列描述统计（Table 1）、组间比较（卡方/t 检验/
Mann-Whitney，scipy 缺失时用 pandas 近似并显式声明局限）、缺失与检验异常
报告（`lab_report.abnormal_flag` 与字段缺失率）。只产出观察性描述与差异
检验，不做疗效或因果结论。

## Install

A Skill is a directory of files, so installing one is copying that directory
somewhere an agent looks. With Node 18+ and `git` on `PATH` (npm resolves a
`github:` spec through it), and nothing cloned:

```bash
npx github:PKU-YuanGroup/OpenAI4S install tcm-rws-stats --target claude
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
  | tar -xz --strip-components=2 OpenAI4S-main/skills/tcm-rws-stats
python3 -m zipfile -c tcm-rws-stats.zip tcm-rws-stats
```

The click-through form of that same download is the
[repository zip](https://github.com/PKU-YuanGroup/OpenAI4S/archive/main.zip),
which is also the route to take on Windows: extract it and copy
`skills/tcm-rws-stats/` out
(`unzip main.zip 'OpenAI4S-main/skills/tcm-rws-stats/*'` unpacks only that
directory). If you already run OpenAI4S there is nothing to install — the wheel
ships every bundled Skill, and a bundled Skill takes precedence over a
same-named copy in `<data_dir>/user-skills`. Targets, provenance, and what the
installer refuses to do:
[`tools/skills-installer/`](../../tools/skills-installer/README.md).

## Files

| Path | Responsibility |
| --- | --- |
| [`SKILL.md`](SKILL.md) | Agent 入口：描述统计/组间比较/数据质量三段代码模板、scipy 退化声明规则、合规边界。 |
| [`kernel.py`](kernel.py) | `group_compare`（两组构成对比：去重就诊数/组内占比/率差）的惰性 pandas 实现。 |
