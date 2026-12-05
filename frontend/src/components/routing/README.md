# frontend/src/components/routing

[中文说明](README_zh.md)

Task-network panel in the workbench dock. It reads the routing REST API, lays out nodes and edges in SVG, and provides sample-run and three-example controls. Production code contains no fixture graphs.

## Files

| File | Responsibility |
| --- | --- |
| [`GraphPanel.tsx`](GraphPanel.tsx) | Frame graph loading, planner-default/compatible/adaptive policies, examples, plan JSON, and revision counters. `GraphView` supports pointer-centred wheel zoom, panning, zoom/reset controls, stable polling viewports, execution-channel metadata, and artifact links. |
| [`GraphPanel.test.tsx`](GraphPanel.test.tsx) | Fixture coverage for every node kind/status CSS mapping, typed labels, artifact links and downstream layout. |
| [`GraphPanel.interaction.test.tsx`](GraphPanel.interaction.test.tsx) | Frame loading, three-example switching, sample-run behavior, and adaptive-policy submission/display against mocked HTTP responses. |
| [`routing.css`](routing.css) | Node-kind colors, five execution-state styles, graph controls and reduced-motion behavior. |
