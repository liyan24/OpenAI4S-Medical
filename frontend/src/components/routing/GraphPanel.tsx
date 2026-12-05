import { useEffect, useRef, useState } from "preact/hooks";
import { t } from "../../i18n";
import { Icon } from "../customize/icons";
import { apiErrorText } from "../../features/customize/api";
import {
  getRoutingExamples,
  getRoutingGraph,
  ROUTING_NODE_KINDS,
  ROUTING_NODE_STATUSES,
  routingArtifactHref,
  runRouting,
  type RoutingExample,
  type RoutingExecutionPolicy,
  type RoutingGraph,
  type RoutingGraphNode,
  type RoutingNodeKind,
  type RoutingNodeStatus,
} from "../../features/routing";
import "./routing.css";

const NODE_WIDTH = 180;
const NODE_HEIGHT = 74;
const X_GAP = 34;
const Y_GAP = 44;
const PADDING = 24;

type Point = { x: number; y: number };
type GraphViewport = { x: number; y: number; scale: number };

export function zoomedViewport(current: GraphViewport, factor: number, px: number, py: number): GraphViewport {
  const scale = Math.max(0.35, Math.min(4, current.scale * factor));
  return {
    scale,
    x: px - (px - current.x) * scale / current.scale,
    y: py - (py - current.y) * scale / current.scale,
  };
}

export function graphNodeClass(kind: RoutingNodeKind, status: RoutingNodeStatus): string {
  return `routing-node kind-${kind} status-${status}`;
}

export function graphLayout(graph: RoutingGraph): {
  positions: Map<string, Point>;
  width: number;
  height: number;
} {
  const depths = new Map(graph.nodes.map((node) => [node.id, 0]));
  for (let pass = 0; pass < graph.nodes.length; pass += 1) {
    let changed = false;
    for (const edge of graph.edges) {
      const next = Math.min(graph.nodes.length - 1, (depths.get(edge.source) || 0) + 1);
      if (next > (depths.get(edge.target) || 0)) {
        depths.set(edge.target, next);
        changed = true;
      }
    }
    if (!changed) break;
  }
  const layers = new Map<number, RoutingGraphNode[]>();
  for (const node of graph.nodes) {
    const depth = depths.get(node.id) || 0;
    layers.set(depth, [...(layers.get(depth) || []), node]);
  }
  const maxColumns = Math.max(1, ...[...layers.values()].map((layer) => layer.length));
  const positions = new Map<string, Point>();
  for (const [depth, layer] of layers) {
    const layerWidth = layer.length * NODE_WIDTH + (layer.length - 1) * X_GAP;
    const offset = (maxColumns * NODE_WIDTH + (maxColumns - 1) * X_GAP - layerWidth) / 2;
    layer.forEach((node, index) => positions.set(node.id, {
      x: PADDING + offset + index * (NODE_WIDTH + X_GAP),
      y: PADDING + depth * (NODE_HEIGHT + Y_GAP),
    }));
  }
  return {
    positions,
    width: PADDING * 2 + maxColumns * NODE_WIDTH + (maxColumns - 1) * X_GAP,
    height: PADDING * 2 + layers.size * NODE_HEIGHT + Math.max(0, layers.size - 1) * Y_GAP,
  };
}

function clipped(value: string, length = 25): string {
  return Array.from(value).length > length ? `${Array.from(value).slice(0, length - 1).join("")}…` : value;
}

function nodeLabel(node: RoutingGraphNode): string {
  const skills = Array.isArray(node.skill_name) ? node.skill_name.join(", ") : node.skill_name;
  return node.label || node.model_id || node.expert_id || skills || node.id;
}

function nodeDetails(node: RoutingGraphNode): string {
  const skills = Array.isArray(node.skill_name) ? node.skill_name.join(", ") : node.skill_name;
  return [node.model_id, node.expert_id, skills].filter(Boolean).join(" · ");
}

export function GraphView({ graph }: { graph: RoutingGraph }) {
  const layout = graphLayout(graph);
  const svgRef = useRef<SVGSVGElement | null>(null);
  const [viewport, setViewport] = useState({ x: 0, y: 0, scale: 1 });
  const drag = useRef<{ x: number; y: number; viewport: typeof viewport } | null>(null);
  const zoomAt = (factor: number, clientX?: number, clientY?: number) => {
    const svg = svgRef.current;
    if (!svg) return;
    const rect = svg.getBoundingClientRect();
    const px = clientX === undefined ? layout.width / 2 : (clientX - rect.left) * layout.width / rect.width;
    const py = clientY === undefined ? layout.height / 2 : (clientY - rect.top) * layout.height / rect.height;
    setViewport((current) => zoomedViewport(current, factor, px, py));
  };
  useEffect(() => setViewport({ x: 0, y: 0, scale: 1 }), [graph.frame_id, layout.width, layout.height]);
  useEffect(() => {
    const svg = svgRef.current;
    if (!svg) return;
    const wheel = (event: WheelEvent) => {
      event.preventDefault();
      zoomAt(event.deltaY < 0 ? 1.15 : 1 / 1.15, event.clientX, event.clientY);
    };
    svg.addEventListener("wheel", wheel, { passive: false });
    return () => svg.removeEventListener("wheel", wheel);
  }, [layout.width, layout.height]);

  return (
    <div class="routing-graph-viewport">
      <div class="routing-graph-tools" aria-label={t("routing.graph.zoomControls")}>
        <button type="button" class="icon-ghost" title={t("routing.graph.zoomIn")} onClick={() => zoomAt(1.2)}><Icon name="plus" size={15} /></button>
        <button type="button" class="icon-ghost" title={t("routing.graph.zoomOut")} onClick={() => zoomAt(1 / 1.2)}><span aria-hidden="true">−</span></button>
        <button type="button" class="outline-btn small" onClick={() => setViewport({ x: 0, y: 0, scale: 1 })}>{t("routing.graph.fit")}</button>
        <span>{Math.round(viewport.scale * 100)}%</span>
      </div>
      <svg
        ref={svgRef}
        class="routing-graph"
        viewBox={`0 0 ${layout.width} ${layout.height}`}
        width="100%"
        height="520"
        role="img"
        aria-label={t("routing.graph.title")}
        onPointerDown={(event) => {
          if (event.button !== 0 || (event.target as Element).closest("a")) return;
          drag.current = { x: event.clientX, y: event.clientY, viewport };
          event.currentTarget.setPointerCapture(event.pointerId);
        }}
        onPointerMove={(event) => {
          const start = drag.current;
          if (!start || !svgRef.current) return;
          const rect = svgRef.current.getBoundingClientRect();
          setViewport({
            ...start.viewport,
            x: start.viewport.x + (event.clientX - start.x) * layout.width / rect.width,
            y: start.viewport.y + (event.clientY - start.y) * layout.height / rect.height,
          });
        }}
        onPointerUp={(event) => {
          drag.current = null;
          if (event.currentTarget.hasPointerCapture(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId);
        }}
        onPointerCancel={() => { drag.current = null; }}
      >
        <defs>
          <marker id="routing-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
            <path d="M 0 0 L 10 5 L 0 10 z" class="routing-arrow" />
          </marker>
        </defs>
        <g class="routing-graph-content" transform={`translate(${viewport.x} ${viewport.y}) scale(${viewport.scale})`}>
          {graph.edges.map((edge) => {
            const source = layout.positions.get(edge.source);
            const target = layout.positions.get(edge.target);
            if (!source || !target) return null;
            const x1 = source.x + NODE_WIDTH / 2;
            const y1 = source.y + NODE_HEIGHT;
            const x2 = target.x + NODE_WIDTH / 2;
            const y2 = target.y;
            return (
              <g class="routing-edge" key={`${edge.source}-${edge.target}-${edge.label}`}>
                <path d={`M ${x1} ${y1} C ${x1} ${y1 + 18}, ${x2} ${y2 - 18}, ${x2} ${y2 - 3}`} marker-end="url(#routing-arrow)" />
                {edge.label ? <text x={(x1 + x2) / 2} y={(y1 + y2) / 2}>{clipped(edge.label, 18)}</text> : null}
              </g>
            );
          })}
          {graph.nodes.map((node) => {
            const point = layout.positions.get(node.id);
            if (!point) return null;
            const details = nodeDetails(node);
            const href = routingArtifactHref(node.artifact_url);
            return (
              <g
                class={graphNodeClass(node.kind, node.status)}
                data-node-id={node.id}
                data-kind={node.kind}
                data-status={node.status}
                data-action-type={node.action_type || undefined}
                data-execution-channel={node.execution_channel || undefined}
                transform={`translate(${point.x} ${point.y})`}
                key={node.id}
              >
                <title>{[nodeLabel(node), details, node.detail, node.artifact_url].filter(Boolean).join("\n")}</title>
                <rect width={NODE_WIDTH} height={NODE_HEIGHT} rx="10" />
                <text class="routing-node-label" x="12" y="22">{clipped(nodeLabel(node))}</text>
                <text class="routing-node-detail" x="12" y="42">{clipped(details || t(`routing.kind.${node.kind}`))}</text>
                <text class="routing-node-status" x="12" y="61">{t(`routing.status.${node.status}`)}</text>
                {node.kind === "artifact" && href ? (
                  <a href={href} target="_blank" rel="noreferrer noopener" aria-label={t("routing.graph.openArtifact", nodeLabel(node))}>
                    <text class="routing-artifact-link" x={NODE_WIDTH - 12} y="61" text-anchor="end">↗</text>
                  </a>
                ) : null}
              </g>
            );
          })}
        </g>
      </svg>
    </div>
  );
}

export function GraphPanel({ frameId }: { frameId: string | null }) {
  const [graph, setGraph] = useState<RoutingGraph | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [request, setRequest] = useState(() => t("routing.graph.defaultRequest"));
  const [running, setRunning] = useState(false);
  const [policy, setPolicy] = useState<RoutingExecutionPolicy>("planner");
  const [examples, setExamples] = useState<RoutingExample[]>([]);
  const [examplesOpen, setExamplesOpen] = useState(false);
  const [examplesLoading, setExamplesLoading] = useState(false);
  const [selectedExample, setSelectedExample] = useState("");
  const sequence = useRef(0);

  const loadFrame = async (id: string) => {
    const mine = ++sequence.current;
    setLoading(true);
    setError("");
    try {
      const next = await getRoutingGraph(id);
      if (sequence.current === mine) setGraph(next);
    } catch (cause) {
      if (sequence.current === mine) {
        setGraph(null);
        if ((cause as { status?: unknown })?.status !== 404) setError(apiErrorText(cause));
      }
    } finally {
      if (sequence.current === mine) setLoading(false);
    }
  };

  useEffect(() => {
    setSelectedExample("");
    setGraph(null);
    if (frameId) void loadFrame(frameId);
    else {
      sequence.current += 1;
      setError("");
      setLoading(false);
    }
  }, [frameId]);

  useEffect(() => {
    if (selectedExample || !frameId || (graph && graph.status !== "pending" && graph.status !== "running")) return;
    const timer = setInterval(() => void loadFrame(frameId), 2000);
    return () => clearInterval(timer);
  }, [frameId, graph === null, graph?.status, selectedExample]);

  const showExamples = async () => {
    if (examplesOpen) {
      setExamplesOpen(false);
      return;
    }
    setExamplesOpen(true);
    if (examples.length) return;
    setExamplesLoading(true);
    setError("");
    try {
      setExamples(await getRoutingExamples());
    } catch (cause) {
      setError(apiErrorText(cause));
    } finally {
      setExamplesLoading(false);
    }
  };

  const run = async () => {
    const trimmed = request.trim();
    if (!trimmed || running) return;
    const mine = ++sequence.current;
    setRunning(true);
    setLoading(false);
    setError("");
    try {
      const answer = await runRouting(trimmed, policy);
      const next = answer.graph || (answer.frameId ? await getRoutingGraph(answer.frameId) : null);
      if (sequence.current !== mine) return;
      if (!next) throw new Error(t("routing.graph.emptyRunResponse"));
      setGraph(next);
      setSelectedExample("");
    } catch (cause) {
      if (sequence.current === mine) setError(apiErrorText(cause));
    } finally {
      if (sequence.current === mine) setRunning(false);
    }
  };

  return (
    <section class="routing-panel" aria-labelledby="routing-panel-title">
      <div class="routing-panel-head">
        <div>
          <h2 id="routing-panel-title">{t("routing.graph.title")}</h2>
          <p>{t("routing.graph.desc")}</p>
        </div>
        <div class="routing-panel-actions">
          <button type="button" class="outline-btn small" disabled={!frameId || loading} onClick={() => frameId && void loadFrame(frameId)}>
            {t("routing.graph.refresh")}
          </button>
          <button type="button" class="outline-btn small" disabled={examplesLoading} onClick={() => void showExamples()}>
            {examplesLoading ? t("common.loading") : t("routing.graph.examples")}
          </button>
        </div>
      </div>
      <div class="routing-policy">
        <label for="routing-policy">{t("routing.graph.policy")}</label>
        <select
          id="routing-policy"
          value={policy}
          onChange={(event) => setPolicy((event.target as HTMLSelectElement).value as RoutingExecutionPolicy)}
        >
          <option value="planner">{t("routing.graph.policy.planner")}</option>
          <option value="production">{t("routing.graph.policy.production")}</option>
          <option value="adaptive">{t("routing.graph.policy.adaptive")}</option>
        </select>
      </div>
      <div class="routing-run">
        <label for="routing-request">{t("routing.graph.request")}</label>
        <textarea id="routing-request" rows={2} value={request} onInput={(event) => setRequest((event.target as HTMLTextAreaElement).value)} />
        <button type="button" class="solid-btn small" disabled={running || !request.trim()} onClick={() => void run()}>
          {running ? t("routing.graph.running") : t("routing.graph.run")}
        </button>
      </div>
      {examplesOpen ? (
        <div class="routing-examples">
          <label for="routing-example-select">{t("routing.graph.exampleLabel")}</label>
          <select
            id="routing-example-select"
            value={selectedExample}
            onChange={(event) => {
              const id = (event.target as HTMLSelectElement).value;
              setSelectedExample(id);
              const example = examples.find((item) => item.id === id);
              if (example) {
                sequence.current += 1;
                setGraph(example.graph);
                setRequest(example.request || request);
                setError("");
                setLoading(false);
              }
            }}
          >
            <option value="">{t("routing.graph.chooseExample")}</option>
            {examples.map((example) => <option value={example.id} key={example.id}>{example.label}</option>)}
          </select>
          {!examplesLoading && !examples.length ? <span>{t("routing.graph.noExamples")}</span> : null}
        </div>
      ) : null}
      <div class="routing-legend" aria-label={t("routing.graph.legend")}>
        {graph?.execution_policy ? (
          <span class="routing-execution-policy">{t(`routing.graph.policy.${graph.execution_policy}`)}</span>
        ) : null}
        {ROUTING_NODE_KINDS.map((kind) => <span class={`routing-kind-swatch kind-${kind}`} key={kind}>{t(`routing.kind.${kind}`)}</span>)}
      </div>
      {error ? <div class="timeline-error" role="alert">{error}</div> : null}
      {loading ? <div class="dock-empty" role="status">{t("common.loading")}</div> : null}
      {!loading && graph?.nodes.length ? <GraphView graph={graph} /> : null}
      {graph && Object.keys(graph.route).length ? (
        <details class="routing-plan-json">
          <summary>{t("routing.graph.planJson", graph.planRevision)} · {t("routing.graph.revisionCount", graph.revisionCount)} · {t("routing.graph.recoveryAttempts", graph.recoveryAttempts)}</summary>
          <button type="button" class="outline-btn small" onClick={() => void navigator.clipboard.writeText(JSON.stringify(graph.route, null, 2))}>{t("msgAction.copy")}</button>
          <pre>{JSON.stringify(graph.route, null, 2)}</pre>
        </details>
      ) : null}
      {!loading && !graph?.nodes.length ? <div class="dock-empty">{t("routing.graph.empty")}</div> : null}
      <div class="routing-status-legend">
        {ROUTING_NODE_STATUSES.map((status) => <span class={`status-${status}`} key={status}>{t(`routing.status.${status}`)}</span>)}
      </div>
    </section>
  );
}
