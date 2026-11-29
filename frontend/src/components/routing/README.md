# frontend/src/components/routing

[中文说明](README_zh.md)

Task-network panel in the workbench dock. It reads the routing REST API, lays out nodes and edges in SVG, and provides sample-run and three-example controls. Production code contains no fixture graphs.

## Files

| File | Responsibility |
| --- | --- |
| [`GraphPanel.tsx`](GraphPanel.tsx) | `GraphPanel`: frame graph loading, sample runs and example selection; `GraphView`: typed/status-styled SVG nodes, edges and artifact links. |
| [`GraphPanel.test.tsx`](GraphPanel.test.tsx) | Fixture coverage for every node kind/status CSS mapping, typed labels, artifact links and downstream layout. |
| [`GraphPanel.interaction.test.tsx`](GraphPanel.interaction.test.tsx) | Frame loading, three-example switching and sample-run button behavior against mocked HTTP responses. |
| [`routing.css`](routing.css) | Node-kind colors, five execution-state styles, graph controls and reduced-motion behavior. |
