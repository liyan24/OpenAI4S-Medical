# frontend/src/islands

[English](README.md)

F-18 命令式孤岛：图片标注器、dock Viewer / 版本、惰性 PDF / 初始 HTML iframe。HTML 获得 scoped grant 后可在已验证的另一回环源运行脚本。不改 `stores/`，也不改 `compat/window-exports.ts` 标记区以上的内容。

## 文件

| 文件 | 职责 |
| --- | --- |
| [`annot.ts`](annot.ts) | 图片标注器、pin 状态、作曲框 chip（app.js:8965-8993, 9149-9429）。 |
| [`annot.test.ts`](annot.test.ts) | `annotationStatus` 映射；held pin；`openAnnotations`；删除一条后评论列表在重绘的 chip 上重新打开。 |
| [`dom.ts`](dom.ts) | `el`（再导出 artifacts 的同名函数）/ `$` / lucide 子集 / `ghostIconBtn`。 |
| [`frames.ts`](frames.ts) | 惰性 iframe 策略、回环源与 grant 路径检查。 |
| [`frames.test.ts`](frames.test.ts) | iframe sandbox 属性、派生的回环源及 grant 路径检查。 |
| [`host.ts`](host.ts) | 用 `isReady` 调 window；`t()` 回退。 |
| [`index.ts`](index.ts) | `bootIslands` / `installIslands`。覆盖 F-05 占位。 |
| [`install.test.ts`](install.test.ts) | 安装后契约名字通过 `isReady`。 |
| [`locator.ts`](locator.ts) | PDF / HTML locator 评论（app.js:10835-10897）。 |
| [`viewer.ts`](viewer.ts) | Dock Viewer 铬、编辑器、版本（app.js:9430-9609）。 |
| [`viewer.test.ts`](viewer.test.ts) | `isTextEditable` 扩展名 / content-type 门。 |
