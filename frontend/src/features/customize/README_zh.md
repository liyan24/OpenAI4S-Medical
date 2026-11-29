# frontend/src/features/customize

[English](README.md)

F-19 Customize 领域逻辑。Tab 状态机、定时器租约（unmount 清掉每一轮询）和同源 API 客户端。Window 导出 `openCust` / `custTab` / `telemetryRow` 由本模块赋值，不写进 `compat/window-exports.ts`。能力判定走 `compat/stub.ts` 的 `isReady`。即使旧守护进程仍下发 Ark / Volcengine，模型表单也会隐藏它们。

## 文件

| 文件 | 职责 |
| --- | --- |
| [`actions.ts`](actions.ts) | `openCust` / `custTab` / `closeCust`。`custTab` 递增 generation 让面板重新挂载；`refreshCustTab` 在写入后让仍在显示的 tab 原地重读，用户已离开的 tab 不受影响。 |
| [`load.ts`](load.ts) | 每个 tab generation 的有界首次加载：`beginCustomizeLoad` / `markCustomizeLoaded` / `markCustomizeFailed` / `markCustomizeTimedOut`，`CUST_LOAD_TIMEOUT_MS`（30 秒，与 app.js 一致）。 |
| [`load.test.ts`](load.test.ts) | `custTab()` 开始一次待定加载；标记只结算一次；超时只对仍在等待的 generation 生效。 |
| [`dismiss.ts`](dismiss.ts) | Customize 的关闭规则：嵌套编辑器优先处理 Esc，其他路径隐藏 `#cust` 时同步关闭；只有按下不在对话框内开始的遮罩点击才关闭。 |
| [`dismiss.test.ts`](dismiss.test.ts) | 覆盖嵌套编辑器 Esc、上层模态、输入法 Esc、外部隐藏和拖选后松开等行为。 |
| [`api.ts`](api.ts) | `api` / `ApiError` / `apiErrorText`。路径必须是单个前导斜杠。 |
| [`environment.ts`](environment.ts) | Skill readiness 文案；`sanitizeStandardProfileReadiness`。 |
| [`host.ts`](host.ts) | 经 `isReady` 调用 `hint` / `openViewer`；直接 re-export 真正的 `loadModels`；提供项目作用域信号。 |
| [`index.ts`](index.ts) | `installCustomize` / `bootCustomize` 与对外 re-export；设置 UI 首次打开时懒加载，失败后允许重试。 |
| [`layout.ts`](layout.ts) | `os-layout` 密度。`setLayout` / `applyLayout`。 |
| [`memory.ts`](memory.ts) | Memory 作用域 id 与名称。绝不发送字面 `"default"`。 |
| [`models.ts`](models.ts) | 本机端点清洗、协议目录（隐藏 Ark/Volcengine）、capability-receipt 读取；composer 模型列表、会话固定模型与顺序写入仍由本模块负责。 |
| [`models.protocol.test.ts`](models.protocol.test.ts) | Ark 与 Volcengine 不出现在协议选项中，chatgpt、claude、gemini、openai_responses 保留。 |
| [`mount.ts`](mount.ts) | `mountCustomize()` 把设置弹窗挂到 `#cust-root`，首次打开时才加载组件树。 |
| [`models.test.ts`](models.test.ts) | 模型列表、会话固定读取/写入、迟到响应处理与 boot 接线。 |
| [`state.ts`](state.ts) | `customizeOpen` / `customizeTab` / `customizeGeneration` / `customizeRefresh` / `nestedEditor`。 |
| [`tabs.ts`](tabs.ts) | 九个 tab 按产品顺序排列：models、specialists、skills、connectors、compute、permissions、network、memory、general；`agents` → `specialists`；无参数仍打开 general。 |
| [`tabs.test.ts`](tabs.test.ts) | 精确 tab 顺序、general 默认值、别名和原地刷新行为。 |
| [`telemetry.ts`](telemetry.ts) | 同意开关 drain 循环；契约 `telemetryRow(host)`。 |
| [`timers.ts`](timers.ts) | 按挂载的定时器租约。unmount 即 dispose。 |
| [`timers.test.ts`](timers.test.ts) | unmount 后零残留；只接受 loopback 本机模型端点；window 导出。 |
