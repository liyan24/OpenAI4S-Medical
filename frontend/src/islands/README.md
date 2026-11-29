# frontend/src/islands

[中文说明](README_zh.md)

F-18 imperative islands: image annotator, dock Viewer / versions, and inert PDF / initial HTML preview iframes. HTML can run scripts after a scoped grant on the verified alternate loopback origin. Does not edit `stores/` or `compat/window-exports.ts` above the lane-additions marker.

## Files

| File | Responsibility |
| --- | --- |
| [`annot.ts`](annot.ts) | Image annotator, pin status, composer chip (app.js:8965-8993, 9149-9429). |
| [`annot.test.ts`](annot.test.ts) | `annotationStatus` mapping; held pins; `openAnnotations`; the comment list reopens on the repainted chip after a removal. |
| [`dom.ts`](dom.ts) | `el` (the artifacts helper, re-exported) / `$` / lucide subset / `ghostIconBtn`. |
| [`frames.ts`](frames.ts) | Inert iframe policy, verified loopback origin and grant path checks. |
| [`frames.test.ts`](frames.test.ts) | iframe sandbox attributes, the derived loopback origin and grant path checks. |
| [`host.ts`](host.ts) | `isReady` window calls; `t()` fallback. |
| [`index.ts`](index.ts) | `bootIslands` / `installIslands`. Overwrites F-05 stubs. |
| [`install.test.ts`](install.test.ts) | Contract names pass `isReady` after install. |
| [`locator.ts`](locator.ts) | PDF / HTML locator comments (app.js:10835-10897). |
| [`viewer.ts`](viewer.ts) | Dock Viewer chrome, editor, versions (app.js:9430-9609). |
| [`viewer.test.ts`](viewer.test.ts) | `isTextEditable` extension / content-type gate. |
