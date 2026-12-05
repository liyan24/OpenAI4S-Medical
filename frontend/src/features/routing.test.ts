import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  getRoutingCatalog,
  getRoutingExamples,
  getRoutingGraph,
  readRoutingCatalog,
  readRoutingExamples,
  readRoutingGraph,
  runRouting,
  savePlannerConfig,
  saveRoutingModelDescription,
} from "./routing";

const CATALOG = {
  models: [{
    id: "gpt-research",
    provider: "openai_responses",
    description: "Long-form research synthesis",
    strengths: ["literature review", "reasoning"],
    category: "text",
    available: true,
    capabilities: ["text_generation", "planner"],
  }],
  specialists: [{
    id: "rws-expert",
    model_id: "gpt-research",
    skill_names: ["tcm-rws-stats"],
    description: "Real-world study analysis",
    capabilities: ["cohort comparison", "statistics"],
  }],
  skills: [{ name: "tcm-rws-stats", description: "RWS statistics", enabled: true, ready: true }],
  planner_config: {
    models: { "gpt-research": { capabilities: ["text_generation", "planner"] } },
    experts: {},
  },
};

const GRAPH = {
  frame_id: "frame-1",
  nodes: [
    { id: "task-1", kind: "task", status: "done", label: "Analyze cohort" },
    { id: "expert-1", kind: "expert", status: "running", expert_id: "rws-expert" },
    { id: "artifact-1", kind: "artifact", status: "pending", label: "Report", artifact_url: "/artifacts/a-1" },
  ],
  edges: [{ source: "task-1", target: "expert-1" }, { source: "expert-1", target: "artifact-1" }],
};

const response = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const fetchMock = vi.fn();

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => vi.unstubAllGlobals());

describe("routing API fixtures", () => {
  it("reads model and specialist catalog fields", async () => {
    fetchMock.mockResolvedValue(response(CATALOG));
    expect(readRoutingCatalog(CATALOG)).toEqual(CATALOG);
    await expect(getRoutingCatalog()).resolves.toEqual(CATALOG);
    expect(fetchMock).toHaveBeenCalledWith("/api/v1/routing/catalog", expect.objectContaining({}));
  });

  it("saves only the editable model description", async () => {
    fetchMock.mockResolvedValue(response({ ok: true }));
    await saveRoutingModelDescription("model/with slash", "擅长统计分析");
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/routing/catalog/models/model%2Fwith%20slash",
      expect.objectContaining({ method: "PATCH", body: JSON.stringify({ description: "擅长统计分析" }) }),
    );
  });

  it("saves validated planner bindings", async () => {
    fetchMock.mockResolvedValue(response(CATALOG));
    await expect(savePlannerConfig(CATALOG.planner_config)).resolves.toEqual(CATALOG);
    expect(fetchMock).toHaveBeenCalledWith("/api/v1/routing/config", expect.objectContaining({
      method: "PUT",
      body: JSON.stringify(CATALOG.planner_config),
    }));
  });

  it("reads a frame graph and three example graphs", async () => {
    const examples = { examples: [
      { id: "one", name: "One", request: "first", graph: GRAPH },
      { id: "two", name: "Two", request: "second", graph: { ...GRAPH, frame_id: "frame-2" } },
      { id: "three", name: "Three", request: "third", graph: { ...GRAPH, frame_id: "frame-3" } },
    ] };
    fetchMock.mockImplementation((url: string) => Promise.resolve(response(
      url.endsWith("/examples") ? examples : GRAPH,
    )));
    expect((await getRoutingGraph("frame-1")).nodes).toHaveLength(3);
    expect(readRoutingExamples(examples)).toHaveLength(3);
    expect(await getRoutingExamples()).toHaveLength(3);
  });

  it("posts the sample request and accepts a returned graph", async () => {
    fetchMock.mockResolvedValue(response({ frame_id: "frame-1", graph: GRAPH }));
    await expect(runRouting("analyze this cohort")).resolves.toEqual({
      frameId: "frame-1",
      graph: readRoutingGraph(GRAPH),
    });
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/routing/run",
      expect.objectContaining({ method: "POST", body: JSON.stringify({ request: "analyze this cohort" }) }),
    );
  });
});


describe("DAG routing fields", () => {
  it("keeps graph status and per-Artifact Skill lists", () => {
    const graph = readRoutingGraph({
      frame_id: "frame-dag",
      status: "running",
      nodes: [{
        id: "artifact-paper",
        kind: "artifact",
        status: "done",
        label: "paper.docx",
        skill_name: ["paper-narrative", "figure-style"],
      }],
      edges: [],
    });
    expect(graph.status).toBe("running");
    expect(graph.nodes[0]!.skill_name).toEqual(["paper-narrative", "figure-style"]);
  });
});


describe("adaptive execution policy", () => {
  it("posts the selected policy and reads the executed policy back", async () => {
    fetchMock.mockResolvedValue(response({
      frame_id: "frame-adaptive",
      graph: { ...GRAPH, scheduling: { execution_policy: "adaptive" } },
    }));

    const result = await runRouting("analyze adaptively", "adaptive");

    expect(result.graph?.execution_policy).toBe("adaptive");
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/routing/run",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ request: "analyze adaptively", policy: "adaptive" }),
      }),
    );
  });
});
