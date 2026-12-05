# frontend/src/components/customize

[English](README.md)

F-19 Customize 模态。十个 tab 组件和嵌套编辑层。类名（`#cust`、`.cust-tab`、`.prof-row`、`.cust-row`、`.toggle`）与 E2E 契约一致。Tab unmount 会 dispose 定时器租约。UI 已移除火山、DataPro 和豆包卡片。

## 文件

| 文件 | 职责 |
| --- | --- |
| [`ComputeTab.tsx`](ComputeTab.tsx) | Compute、远程 GPU、jobs；单轮询链和环境就绪卡片。 |
| [`ComputeTab.test.tsx`](ComputeTab.test.tsx) | 提交/取消后的列表重读与迟到响应处理。 |
| [`ConnectorsTab.tsx`](ConnectorsTab.tsx) | Connector 列表与目录；隐藏火山/DataPro 条目，不修改后端服务。 |
| [`Customize.tsx`](Customize.tsx) | `#cust` 外壳、按产品顺序排列的 tablist、Esc / 背景关闭。 |
| [`Customize.test.tsx`](Customize.test.tsx) | 遮罩与拖选行为、稳定渲染和项目作用域更新。 |
| [`GeneralTab.tsx`](GeneralTab.tsx) | 主题、布局、语言、API key 快捷入口。 |
| [`GeneralTab.test.tsx`](GeneralTab.test.tsx) | 主题/布局/语言控件原地更新。 |
| [`DiagnosticsTab.tsx`](DiagnosticsTab.tsx) | 被动安全姿态、显式检查、脱敏支持包下载。 |
| [`DiagnosticsTab.test.tsx`](DiagnosticsTab.test.tsx) | 读取、显式操作、请求 ID 复制和配置失效契约。 |
| [`MemoryTab.tsx`](MemoryTab.tsx) | Memory 开关 / 添加 / 编辑 / 删除，显式发送作用域。 |
| [`MemoryTab.test.tsx`](MemoryTab.test.tsx) | 首次并发读取和写入中去重。 |
| [`ModelsTab.tsx`](ModelsTab.tsx) | 可编辑说明的路由模型目录、配置档、本机扫描、probe 和能力标记；无火山面板或 Ark/Volcengine 选项。 |
| [`ModelsTab.test.tsx`](ModelsTab.test.tsx) | 在用模型、配置档、密钥来源、本机添加和 composer 列表刷新。 |
| [`NestedEditor.tsx`](NestedEditor.tsx) | Skill / specialist / connector / job 输出覆盖层；首次读取成功前禁止保存。 |
| [`NestedEditor.test.tsx`](NestedEditor.test.tsx) | 失败读取阻止空白保存并提供重试。 |
| [`SkillImport.test.tsx`](SkillImport.test.tsx) | 导入审阅与导入后的列表刷新。 |
| [`NetworkTab.tsx`](NetworkTab.tsx) | allowlist、Tavily 搜索配置和 telemetry drain；无豆包卡片或配置请求。 |
| [`PermissionsTab.tsx`](PermissionsTab.tsx) | 按作用域的审批规则与拒绝回滚。 |
| [`PermissionsTab.test.tsx`](PermissionsTab.test.tsx) | 接受和拒绝后的决定显示。 |
| [`RoutingCatalog.tsx`](RoutingCatalog.tsx) | 来自 `GET /routing/catalog` 的模型说明显示/编辑和只读专家目录。 |
| [`RoutingPlannerTab.tsx`](RoutingPlannerTab.tsx) | 路由编排页：图标化模型能力、专家默认模型下拉、可搜索 Skill 多选、组合校验保存与恢复默认；不复制密钥或 Skill 正文。 |
| [`RoutingCatalog.test.tsx`](RoutingCatalog.test.tsx) | 用 HTTP fixture 覆盖专家字段渲染和模型说明 PATCH。 |
| [`refresh.test.tsx`](refresh.test.tsx) | 写入只刷新仍在显示的 tab，不把用户拉回其他页面。 |
| [`SkillsTab.tsx`](SkillsTab.tsx) | 个人 / 项目 / collection Skills。 |
| [`SpecialistsTab.tsx`](SpecialistsTab.tsx) | 路由专家目录，以及原有自定义 specialist 与内置角色。 |
| [`switches.test.tsx`](switches.test.tsx) | 网络、Memory、Skill、specialist 与 connector 开关行为。 |
| [`customize.css`](customize.css) | 模态样式和目录表单样式。 |
| [`icons.tsx`](icons.tsx) | 从共享图标表绘图的 `Icon`。 |
| [`icons.test.tsx`](icons.test.tsx) | 共享图标名覆盖。 |
| [`hooks.ts`](hooks.ts) | `useTabRead` 和乐观服务端设置控件。 |
| [`index.ts`](index.ts) | 再导出 `Customize`。 |
| [`ui.tsx`](ui.tsx) | 共用的 `Hdr` / `CustRow` / `Seg` / `Toggle` / `Pill`。 |
| [`use-timer-lease.ts`](use-timer-lease.ts) | 绑 unmount 的 `useTimerLease` / `useAlive`。 |
| [`ExperimentsTab.tsx`](ExperimentsTab.tsx) | General 上的实验性语义判断区块。 |
| [`ExperimentsTab.test.tsx`](ExperimentsTab.test.tsx) | 披露、环境锁、密钥处理和连接测试状态。 |
