# frontend/src/components/routing

[English](README.md)

工作台右侧 dock 的任务网络面板。读取路由 REST API，用 SVG 布局节点与边，并提供样例运行和三个样例图切换。生产代码不包含 fixture 图。

## 文件

| 文件 | 职责 |
| --- | --- |
| [`GraphPanel.tsx`](GraphPanel.tsx) | 会话执行图读取、Planner 默认/兼容/自适应策略、样例运行、计划 JSON 与修订统计。`GraphView` 支持鼠标中心滚轮缩放、拖拽、放大/缩小/复位；同图轮询保留视口，节点显示执行通道，Artifact 链接保持可点。 |
| [`GraphPanel.test.tsx`](GraphPanel.test.tsx) | 用 fixture 覆盖全部节点类型/状态 CSS 映射、类型化标签、Artifact 链接和下游布局。 |
| [`GraphPanel.interaction.test.tsx`](GraphPanel.interaction.test.tsx) | 用 mock HTTP 响应覆盖会话图加载、三个样例切换、运行按钮，以及自适应策略提交与展示。 |
| [`routing.css`](routing.css) | 节点类型颜色、五种执行状态样式、图控件和减少动画适配。 |
