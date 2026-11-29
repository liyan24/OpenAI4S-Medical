# 工具

[English](README.md)

不属于 Python 包的开发者与用户侧工具。

`openai4s/` 下的一切都会打进 wheel 并在运行时被导入；这里的内容刻意不写进
`[tool.setuptools.packages.find]`，因此 `pip install openai4s` 不会带上任何
JavaScript。

本目录当前没有独立工具。
