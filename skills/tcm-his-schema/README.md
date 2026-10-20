# TCM HIS Schema Skill

本院中医 HIS 科研数据的数据字典 Skill：12 张临床表白名单的字段语义、行数
规模、关键编码（`diag_type`、`symptom.category`、`is_stage`、`match_score`
等）与 `his_query` 的 PostgreSQL/SQLite 双方言注意事项。任何要写 HIS SQL
的任务先加载它。

## Install

A Skill is a directory of files, so installing one is copying that directory
somewhere an agent looks. With Node 18+ and `git` on `PATH` (npm resolves a
`github:` spec through it), and nothing cloned:

```bash
npx github:PKU-YuanGroup/OpenAI4S install tcm-his-schema --target claude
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
  | tar -xz --strip-components=2 OpenAI4S-main/skills/tcm-his-schema
python3 -m zipfile -c tcm-his-schema.zip tcm-his-schema
```

The click-through form of that same download is the
[repository zip](https://github.com/PKU-YuanGroup/OpenAI4S/archive/main.zip),
which is also the route to take on Windows: extract it and copy
`skills/tcm-his-schema/` out
(`unzip main.zip 'OpenAI4S-main/skills/tcm-his-schema/*'` unpacks only that
directory). If you already run OpenAI4S there is nothing to install — the wheel
ships every bundled Skill, and a bundled Skill takes precedence over a
same-named copy in `<data_dir>/user-skills`. Targets, provenance, and what the
installer refuses to do:
[`tools/skills-installer/`](../../tools/skills-installer/README.md).

## Files

| Path | Responsibility |
| --- | --- |
| [`SKILL.md`](SKILL.md) | Agent 入口：表概览、编码速查、方言与隐私红线、访问示例。 |
| [`references/`](references/) | 逐表字段详解（`tables.md`），按需加载。 |
