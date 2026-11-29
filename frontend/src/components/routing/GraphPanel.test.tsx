import { describe, expect, it, vi } from "vitest";

vi.mock("preact/hooks", () => ({
  useEffect: () => undefined,
  useRef: (current: unknown) => ({ current }),
  useState: (initial: unknown) => [initial, () => undefined],
}));
vi.mock("../../i18n", () => ({
  t: (key: string, ...args: unknown[]) => [key, ...args].join(" "),
}));

import { GraphView, graphLayout, graphNodeClass } from "./GraphPanel";
import { readRoutingGraph, ROUTING_NODE_KINDS, ROUTING_NODE_STATUSES } from "../../features/routing";

type Node = { type?: unknown; props?: Record<string, unknown> & { children?: unknown } };

function nodes(node: unknown, predicate: (node: Node) => boolean): Node[] {
  if (Array.isArray(node)) return node.flatMap((child) => nodes(child, predicate));
  if (!node || typeof node !== "object") return [];
  const current = node as Node;
  return [
    ...(predicate(current) ? [current] : []),
    ...nodes(current.props?.children, predicate),
  ];
}

const fixture = readRoutingGraph({
  frame_id: "frame-fixture",
  nodes: [
    { id: "task", kind: "task", status: "done", label: "Build cohort" },
    { id: "gate", kind: "gate", status: "skipped", label: "Approval" },
    { id: "expert", kind: "expert", status: "running", expert_id: "rws-expert" },
    { id: "model", kind: "model", status: "pending", model_id: "gpt-research" },
    { id: "skill", kind: "skill", status: "failed", skill_name: "tcm-rws-stats" },
    { id: "artifact", kind: "artifact", status: "done", label: "Report", artifact_url: "/artifacts/report" },
  ],
  edges: [
    { source: "task", target: "gate" },
    { source: "gate", target: "expert" },
    { source: "expert", target: "model" },
    { source: "model", target: "skill" },
    { source: "skill", target: "artifact" },
  ],
});

describe("graph node presentation", () => {
  it("maps every kind and status to a distinct CSS hook", () => {
    for (const kind of ROUTING_NODE_KINDS) {
      for (const status of ROUTING_NODE_STATUSES) {
        expect(graphNodeClass(kind, status)).toBe(`routing-node kind-${kind} status-${status}`);
      }
    }
  });

  it("renders fixture nodes with their kind, status and typed labels", () => {
    const tree = GraphView({ graph: fixture });
    const rendered = nodes(tree, (node) => typeof node.props?.["data-node-id"] === "string");
    expect(rendered).toHaveLength(6);
    expect(rendered.map((node) => node.props?.["data-kind"])).toEqual([...ROUTING_NODE_KINDS]);
    const byId = new Map(rendered.map((node) => [node.props?.["data-node-id"], node]));
    expect(byId.get("expert")?.props?.["data-status"]).toBe("running");
    expect(byId.get("skill")?.props?.["data-status"]).toBe("failed");
    expect(byId.get("gate")?.props?.class).toContain("status-skipped");
    expect(nodes(byId.get("expert"), (node) => node.type === "text")
      .some((node) => JSON.stringify(node.props?.children).includes("rws-expert"))).toBe(true);
    expect(nodes(byId.get("model"), (node) => node.type === "text")
      .some((node) => JSON.stringify(node.props?.children).includes("gpt-research"))).toBe(true);
    expect(nodes(byId.get("skill"), (node) => node.type === "text")
      .some((node) => JSON.stringify(node.props?.children).includes("tcm-rws-stats"))).toBe(true);
    const artifactLink = nodes(byId.get("artifact"), (node) => node.type === "a")[0];
    expect(artifactLink?.props?.href).toBe("/artifacts/report");
  });

  it("lays out downstream nodes in later layers", () => {
    const layout = graphLayout(fixture);
    expect(layout.positions.get("task")!.y).toBeLessThan(layout.positions.get("expert")!.y);
    expect(layout.positions.get("expert")!.y).toBeLessThan(layout.positions.get("artifact")!.y);
  });
});
