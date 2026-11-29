# Tools

[中文说明](README_zh.md)

Developer- and user-facing tooling that is not part of the Python package.

Everything under `openai4s/` ships in the wheel and is imported at runtime.
What lives here is deliberately kept out of `[tool.setuptools.packages.find]`,
so a `pip install openai4s` carries no JavaScript.

This directory currently has no standalone tools.
