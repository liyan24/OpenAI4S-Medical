import { api } from "./customize/api";

export type RoutingModel = {
  id: string;
  provider: string;
  description: string;
  strengths: string[];
};

export type RoutingSpecialist = {
  id: string;
  model_id: string;
  skill_names: string[];
  description: string;
  capabilities: string[];
};

export type RoutingCatalog = {
  models: RoutingModel[];
  specialists: RoutingSpecialist[];
};

export const ROUTING_NODE_KINDS = ["task", "gate", "expert", "model", "skill", "artifact"] as const;
export const ROUTING_NODE_STATUSES = ["pending", "running", "done", "failed", "skipped"] as const;
export type RoutingNodeKind = (typeof ROUTING_NODE_KINDS)[number];
export type RoutingNodeStatus = (typeof ROUTING_NODE_STATUSES)[number];

export type RoutingGraphNode = {
  id: string;
  kind: RoutingNodeKind;
  status: RoutingNodeStatus;
  label: string;
  model_id: string;
  expert_id: string;
  skill_name: string;
  artifact_url: string;
};

export type RoutingGraphEdge = {
  source: string;
  target: string;
  label: string;
};

export type RoutingGraph = {
  frame_id: string;
  nodes: RoutingGraphNode[];
  edges: RoutingGraphEdge[];
};

export type RoutingExample = {
  id: string;
  label: string;
  request: string;
  graph: RoutingGraph;
};

function record(value: unknown): Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function text(value: unknown, max = 2000): string {
  return typeof value === "string" ? value.trim().slice(0, max) : "";
}

function textList(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value
    .map((item) => text(item, 300))
    .filter(Boolean)
    .slice(0, 100);
}

function rows(value: unknown): Record<string, unknown>[] {
  return Array.isArray(value) ? value.map(record) : [];
}

export function readRoutingCatalog(payload: unknown): RoutingCatalog {
  const body = record(payload);
  return {
    models: rows(body.models)
      .map((row) => ({
        id: text(row.id, 512),
        provider: text(row.provider, 64),
        description: text(row.description),
        strengths: textList(row.strengths),
      }))
      .filter((model) => model.id),
    specialists: rows(body.specialists)
      .map((row) => ({
        id: text(row.id, 512),
        model_id: text(row.model_id, 512),
        skill_names: textList(row.skill_names),
        description: text(row.description),
        capabilities: textList(row.capabilities),
      }))
      .filter((specialist) => specialist.id),
  };
}

function oneOf<T extends readonly string[]>(value: unknown, choices: T): T[number] | null {
  const candidate = text(value, 64);
  return (choices as readonly string[]).includes(candidate) ? (candidate as T[number]) : null;
}

export function readRoutingGraph(payload: unknown): RoutingGraph {
  const body = record(payload);
  const source = Object.keys(record(body.graph)).length ? record(body.graph) : body;
  const nodes = rows(source.nodes)
    .map((row): RoutingGraphNode | null => {
      const id = text(row.id, 512);
      const kind = oneOf(row.kind ?? row.type, ROUTING_NODE_KINDS);
      if (!id || !kind) return null;
      return {
        id,
        kind,
        status: oneOf(row.status, ROUTING_NODE_STATUSES) || "pending",
        label: text(row.label, 1000),
        model_id: text(row.model_id, 512),
        expert_id: text(row.expert_id, 512),
        skill_name: text(row.skill_name, 512),
        artifact_url: text(row.artifact_url ?? row.url, 2000),
      };
    })
    .filter((node): node is RoutingGraphNode => node !== null);
  const ids = new Set(nodes.map((node) => node.id));
  const edges = rows(source.edges)
    .map((row) => ({
      source: text(row.source ?? row.from, 512),
      target: text(row.target ?? row.to, 512),
      label: text(row.label, 300),
    }))
    .filter((edge) => ids.has(edge.source) && ids.has(edge.target));
  return {
    frame_id: text(source.frame_id ?? body.frame_id, 512),
    nodes,
    edges,
  };
}

export function readRoutingExamples(payload: unknown): RoutingExample[] {
  return rows(record(payload).examples)
    .map((row) => ({
      id: text(row.id, 512),
      label: text(row.label ?? row.name ?? row.title, 300),
      request: text(row.request),
      graph: readRoutingGraph(row.graph),
    }))
    .filter((example) => example.id)
    .map((example) => ({ ...example, label: example.label || example.id }));
}

export async function getRoutingCatalog(): Promise<RoutingCatalog> {
  return readRoutingCatalog(await api("/routing/catalog"));
}

export async function saveRoutingModelDescription(id: string, description: string): Promise<void> {
  await api(`/routing/catalog/models/${encodeURIComponent(id)}`, {
    method: "PATCH",
    body: JSON.stringify({ description }),
  });
}

export async function getRoutingGraph(frameId: string): Promise<RoutingGraph> {
  return readRoutingGraph(await api(`/routing/graph/${encodeURIComponent(frameId)}`));
}

export async function getRoutingExamples(): Promise<RoutingExample[]> {
  return readRoutingExamples(await api("/routing/examples"));
}

export async function runRouting(request: string): Promise<{ frameId: string; graph: RoutingGraph | null }> {
  const body = record(await api("/routing/run", {
    method: "POST",
    body: JSON.stringify({ request }),
  }));
  const frameId = text(body.frame_id ?? body.id, 512);
  return {
    frameId,
    graph: body.graph ? readRoutingGraph(body) : null,
  };
}

export function routingArtifactHref(value: string): string {
  if (value.startsWith("/") && !value.startsWith("//")) return value;
  try {
    const url = new URL(value);
    return url.protocol === "http:" || url.protocol === "https:" ? url.toString() : "";
  } catch {
    return "";
  }
}
