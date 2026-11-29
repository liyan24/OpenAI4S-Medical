# Information Systems Research Design Skill

Connect an IT-specific mechanism or design principle to a defensible study.
This adaptation combines the theory-development and methods recipes from
Bryce Wang's Awesome-Journal-Skills. It supplies a local planning workflow and
an unfilled claim–evidence worksheet; it runs no estimator and requires no
additional Python package.


## Scope and reuse

Use it for behavioral, economics-of-IS, organizational or design-science
questions. Literature retrieval, panel preparation and DiD execution stay in
the existing `literature-review`, `panel-data-preprocessing` and `did-analysis`
skills. ML evaluation uses the existing experiment and evaluation skills.
The methodology checklist is guidance, not an enforced completion gate.

## Source and license

The source revision and original file hashes are recorded in
[`UPSTREAM.json`](UPSTREAM.json); [`LICENSE`](LICENSE) retains Bryce Wang's
MIT notice unchanged. The adaptation removes upstream journal page-budget
rules and unavailable StatsPAI/Stata MCP calls, adds OpenAI4S routing and an
honest empty worksheet, and merges overlapping theory/design guidance.
`origin: openai4s` means bundled distribution, not original authorship.
This is community-maintained guidance, not an official MIS Quarterly skill.

## Files

| File | Responsibility |
| --- | --- |
| [`SKILL.md`](SKILL.md) | Discovery, study-design workflow, existing-skill routing and a runnable artifact example. |
| [`design-template.json`](design-template.json) | Unfilled design and claim–evidence worksheet with explicit missing evidence. |
| [`UPSTREAM.json`](UPSTREAM.json) | Pinned upstream revision, source hashes and adaptation record. |
| [`LICENSE`](LICENSE) | Byte-for-byte upstream MIT license. |

The recipe reads resources with `host.skills.read` and writes its draft with
`host.write_file`. Saving a worksheet does not validate a theory, preregister
a study or establish a causal effect.
