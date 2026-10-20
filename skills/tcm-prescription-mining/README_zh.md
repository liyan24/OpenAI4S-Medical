# TCM Prescription Mining Skill

处方用药规律挖掘 Skill：用药频次（按就诊覆盖去重计数）、药-药与证-药关联
规则（support/confidence/lift）、经典方匹配（`matched_formula`/`match_score`）
概况。关联规则为纯 pandas 实现，大表在 SQL 侧聚合、规则在内核计算，只把
摘要表写成 Artifact。

## 安装

一个 Skill 就是一个文件目录，所谓安装，就是把这个目录复制到 Agent 会去读的地方。有 Node 18+、且 `PATH` 上有 `git`（npm 靠它解析 `github:` 形式的包名）即可，无需先克隆仓库：

```bash
npx github:PKU-YuanGroup/OpenAI4S install tcm-prescription-mining --target claude
```

`--target claude` 写入 `~/.claude/skills`，`claude-project` 写入 `./.claude/skills`，`openai4s` 写入 `<data_dir>/user-skills`，`--dir <path>` 则写到你指定的任意位置。往目标写任何东西之前，都会先打印解析出的绝对路径；`--dry-run` 到此为止，不再写入。重装时，若目标副本被你改过、或者不是它自己装的，就拒绝覆盖；`uninstall` 也只删除它自己写过的文件。npm 0.2.0 不包含本配方，请使用上面的 GitHub 安装命令。

没有 Node 时，直接取这个目录——需要 `.zip` 上传时再打包。tarball 是整个仓库（超过 100 MB），下面这条管道是 POSIX shell（macOS、Linux、WSL）写法，只解出这一个目录：

```bash
curl -L https://codeload.github.com/PKU-YuanGroup/OpenAI4S/tar.gz/refs/heads/main \
  | tar -xz --strip-components=2 OpenAI4S-main/skills/tcm-prescription-mining
python3 -m zipfile -c tcm-prescription-mining.zip tcm-prescription-mining
```

同一份内容的图形界面版本是点击下载整个[仓库 zip 包](https://github.com/PKU-YuanGroup/OpenAI4S/archive/main.zip)，Windows 上也走这条路：解压后把 `skills/tcm-prescription-mining/` 拷出来即可（`unzip main.zip 'OpenAI4S-main/skills/tcm-prescription-mining/*'` 只解这一个目录）。如果你本来就在跑 OpenAI4S，那这里没有任何东西需要安装——wheel 自带全部内置 Skill，且内置 Skill 优先于 `<data_dir>/user-skills` 里的同名副本。目标目录、来源记录，以及安装器拒绝去做的那些事：[`tools/skills-installer/`](../../tools/skills-installer/README_zh.md)。

## 文件

| 路径 | 职责 |
| --- | --- |
| [`SKILL.md`](SKILL.md) | Agent 入口：何时用、输入、一个 cell 的计算流程、Artifact 约定与合规边界。 |
| [`kernel.py`](kernel.py) | `herb_frequencies` / `association_rules` / `cross_association_rules` / `formula_match_summary` 的惰性 pandas 实现。 |
