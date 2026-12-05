import { api } from "./customize/api";

export type RoutingModel = {
  id: string;
  provider: string;
  description: string;
  strengths: string[];
  category: string;
  available: boolean;
  capabilities: string[];
};

export type RoutingSkill = {
  name: string;
  description: string;
  enabled: boolean;
  ready: boolean;
};

export type PlannerConfig = {
  models: Record<string, { capabilities: string[] }>;
  experts: Record<string, { model_id: string; skill_names: string[]; capabilities: string[] }>;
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
  skills: RoutingSkill[];
  planner_config: PlannerConfig;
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
  skill_name: string | string[];
  artifact_url: string;
  step_id: string;
  action_type: string;
  execution_channel: string;
  attempt: number;
  detail: string;
};

export type RoutingGraphEdge = {
  source: string;
  target: string;
  label: string;
};

export type RoutingExecutionPolicy = "planner" | "production" | "adaptive";

export type RoutingGraph = {
  frame_id: string;
  status?: RoutingNodeStatus;
  execution_policy?: RoutingExecutionPolicy;
  nodes: RoutingGraphNode[];
  edges: RoutingGraphEdge[];
  route: Record<string, unknown>;
  planRevision: number;
  revisionCount: number;
  recoveryAttempts: number;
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
  const rawConfig = record(body.planner_config);
  const models: PlannerConfig["models"] = {};
  for (const [id, value] of Object.entries(record(rawConfig.models))) {
    models[id] = { capabilities: textList(record(value).capabilities) };
  }
  const experts: PlannerConfig["experts"] = {};
  for (const [id, value] of Object.entries(record(rawConfig.experts))) {
    const row = record(value);
    experts[id] = {
      model_id: text(row.model_id, 512),
      skill_names: textList(row.skill_names),
      capabilities: textList(row.capabilities),
    };
  }
  return {
    models: rows(body.models)
      .map((row) => ({
        id: text(row.id, 512),
        provider: text(row.provider, 64),
        description: text(row.description),
        strengths: textList(row.strengths),
        category: text(row.category, 64) || "text",
        available: row.available !== false,
        capabilities: textList(row.capabilities),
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
    skills: rows(body.skills).map((row) => ({
      name: text(row.name, 300),
      description: text(row.description),
      enabled: row.enabled !== false,
      ready: row.ready === true,
    })).filter((skill) => skill.name),
    planner_config: { models, experts },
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
        skill_name: Array.isArray(row.skill_name) ? textList(row.skill_name) : text(row.skill_name, 512),
        artifact_url: text(row.artifact_url ?? row.url, 2000),
        step_id: text(row.step_id, 512),
        action_type: text(row.action_type, 64),
        execution_channel: text(row.execution_channel, 64),
        attempt: typeof row.attempt === "number" ? row.attempt : 0,
        detail: text(row.detail, 1000),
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
  const scheduling = record(source.scheduling);
  const rawPolicy = text(scheduling.execution_policy, 32);
  return {
    frame_id: text(source.frame_id ?? body.frame_id, 512),
    status: oneOf(source.status, ROUTING_NODE_STATUSES) || undefined,
    execution_policy: rawPolicy === "planner" || rawPolicy === "adaptive" || rawPolicy === "production"
      ? rawPolicy
      : undefined,
    nodes,
    edges,
    route: record(source.route),
    planRevision: typeof scheduling.plan_revision === "number" ? scheduling.plan_revision : 1,
    revisionCount: rows(source.revisions).length,
    recoveryAttempts: typeof scheduling.recovery_attempts === "number" ? scheduling.recovery_attempts : 0,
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

export async function savePlannerConfig(config: PlannerConfig): Promise<RoutingCatalog> {
  return readRoutingCatalog(await api("/routing/config", {
    method: "PUT",
    body: JSON.stringify(config),
  }));
}

export async function getRoutingGraph(frameId: string): Promise<RoutingGraph> {
  return readRoutingGraph(await api(`/routing/graph/${encodeURIComponent(frameId)}`));
}

export async function getRoutingExamples(): Promise<RoutingExample[]> {
  return readRoutingExamples(await api("/routing/examples"));
}

export async function runRouting(
  request: string,
  policy: RoutingExecutionPolicy = "planner",
): Promise<{ frameId: string; graph: RoutingGraph | null }> {
  const body = record(await api("/routing/run", {
    method: "POST",
    body: JSON.stringify(policy === "planner" ? { request } : { request, policy }),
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
