# frontend/src/components/routing

[English](README.md)

工作台右侧 dock 的任务网络面板。读取路由 REST API，用 SVG 布局节点与边，并提供样例运行和三个样例图切换。生产代码不包含 fixture 图。

## 文件

| 文件 | 职责 |
| --- | --- |
| [`GraphPanel.tsx`](GraphPanel.tsx) | `GraphPanel`：会话执行图读取、样例运行和样例选择；`GraphView`：按类型和状态显示 SVG 节点、边与 Artifact 链接。 |
| [`GraphPanel.test.tsx`](GraphPanel.test.tsx) | 用 fixture 覆盖全部节点类型/状态 CSS 映射、类型化标签、Artifact 链接和下游布局。 |
| [`GraphPanel.interaction.test.tsx`](GraphPanel.interaction.test.tsx) | 用 mock HTTP 响应覆盖会话图加载、三个样例切换和「运行样例」按钮行为。 |
| [`routing.css`](routing.css) | 节点类型颜色、五种执行状态样式、图控件和减少动画适配。 |
