import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const hookState: unknown[] = [];
const effects: Array<() => void> = [];
let hookCursor = 0;

vi.mock("preact/hooks", () => ({
  useState: (initial: unknown) => {
    const index = hookCursor++;
    if (hookState.length === index) hookState.push(typeof initial === "function" ? (initial as () => unknown)() : initial);
    return [hookState[index], (value: unknown) => {
      hookState[index] = typeof value === "function"
        ? (value as (previous: unknown) => unknown)(hookState[index])
        : value;
    }];
  },
  useRef: (initial: unknown) => {
    const index = hookCursor++;
    if (hookState.length === index) hookState.push({ current: initial });
    return hookState[index];
  },
  useEffect: (fn: () => void, deps: unknown[]) => {
    const index = hookCursor++;
    const previous = hookState[index] as unknown[] | undefined;
    if (previous && deps.every((value, i) => value === previous[i])) return;
    hookState[index] = deps;
    effects.push(() => void fn());
  },
}));
vi.mock("../../i18n", () => ({
  t: (key: string, ...args: unknown[]) => [key, ...args].join(" "),
}));

import { GraphPanel, zoomedViewport } from "./GraphPanel";

type Node = {
  type?: unknown;
  props?: Record<string, unknown> & {
    children?: unknown;
    onClick?: () => void;
    onChange?: (event: unknown) => void;
  };
};

const response = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const fetchMock = vi.fn();
const graph = (id: string) => ({
  frame_id: id,
  nodes: [{ id: `${id}-task`, kind: "task", status: "done", label: `${id}-task` }],
  edges: [],
});
const examples = { examples: [
  { id: "one", name: "Example one", request: "request one", graph: graph("one") },
  { id: "two", name: "Example two", request: "request two", graph: graph("two") },
  { id: "three", name: "Example three", request: "request three", graph: graph("three") },
] };

function find(node: unknown, match: (node: Node) => boolean): Node | null {
  if (Array.isArray(node)) {
    for (const child of node) {
      const found = find(child, match);
      if (found) return found;
    }
    return null;
  }
  if (!node || typeof node !== "object") return null;
  const current = node as Node;
  return match(current) ? current : find(current.props?.children, match);
}

function content(node: unknown): string {
  if (Array.isArray(node)) return node.map(content).join(" ");
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (!node || typeof node !== "object") return "";
  const current = node as Node;
  if (typeof current.type === "function" && current.props?.graph) {
    return content((current.type as (props: unknown) => unknown)(current.props));
  }
  return content(current.props?.children);
}

function render(): Node {
  hookCursor = 0;
  return GraphPanel({ frameId: "frame-live" }) as Node;
}

async function settle(): Promise<void> {
  effects.splice(0).forEach((effect) => effect());
  for (let i = 0; i < 12; i += 1) await Promise.resolve();
  await new Promise((resolve) => setTimeout(resolve, 0));
}

beforeEach(() => {
  hookState.length = 0;
  hookCursor = 0;
  effects.length = 0;
  fetchMock.mockReset();
  fetchMock.mockImplementation((url: string, init?: RequestInit) => {
    if (url.endsWith("/routing/examples")) return Promise.resolve(response(examples));
    if (url.endsWith("/routing/run") && init?.method === "POST") {
      return Promise.resolve(response({ frame_id: "run-frame", graph: graph("run-frame") }));
    }
    if (url.endsWith("/routing/graph/frame-live")) return Promise.resolve(response(graph("frame-live")));
    return Promise.resolve(response({ error: "not found" }, 404));
  });
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => vi.unstubAllGlobals());

describe("GraphPanel sample controls", () => {
  it("loads the frame, switches among three examples, then runs the selected request", async () => {
    let tree = render();
    await settle();
    tree = render();
    expect(tree.props?.children).toBeTruthy();
    expect(content(tree)).toContain("frame-live");

    const examplesButton = find(tree, (node) => node.type === "button" && content(node) === "routing.graph.examples")!;
    examplesButton.props!.onClick!();
    await settle();
    tree = render();
    const optionLabels = [] as string[];
    const collectOptions = (node: unknown): void => {
      if (Array.isArray(node)) return node.forEach(collectOptions);
      if (!node || typeof node !== "object") return;
      const current = node as Node;
      if (current.type === "option" && current.props?.value) optionLabels.push(String(current.props.value));
      collectOptions(current.props?.children);
    };
    const select = find(tree, (node) => node.props?.id === "routing-example-select")!;
    collectOptions(select);
    expect(optionLabels).toEqual(["one", "two", "three"]);

    select.props!.onChange!({ target: { value: "two" } });
    tree = render();
    expect(content(tree)).toContain("two-task");

    const run = find(tree, (node) => node.type === "button" && content(node) === "routing.graph.run")!;
    run.props!.onClick!();
    await settle();
    tree = render();
    expect(content(tree)).toContain("run-frame-task");
    const post = fetchMock.mock.calls.find(([url, init]) => url === "/api/v1/routing/run" && (init as RequestInit)?.method === "POST");
    expect(post?.[1]).toEqual(expect.objectContaining({ body: JSON.stringify({ request: "request two" }) }));
  });

  it("does not let an older frame read hide a completed sample run", async () => {
    let finishFrame!: (value: Response) => void;
    const slowFrame = new Promise<Response>((resolve) => { finishFrame = resolve; });
    fetchMock.mockImplementation((url: string, init?: RequestInit) => {
      if (url.endsWith("/routing/graph/frame-live")) return slowFrame;
      if (url.endsWith("/routing/run") && init?.method === "POST") {
        return Promise.resolve(response({ frame_id: "run-frame", graph: graph("run-frame") }));
      }
      return Promise.resolve(response({ error: "not found" }, 404));
    });
    let tree = render();
    await settle();
    tree = render();
    find(tree, (node) => node.type === "button" && content(node) === "routing.graph.run")!.props!.onClick!();
    await settle();
    tree = render();
    expect(content(tree)).toContain("run-frame-task");
    expect(content(tree)).not.toContain("common.loading");

    finishFrame(response(graph("frame-live")));
    await settle();
    expect(content(render())).toContain("run-frame-task");
  });
});


describe("GraphPanel without a routing graph", () => {
  it("shows the empty state instead of a not-found alert", async () => {
    fetchMock.mockImplementation(() => Promise.resolve(response({ error: "not found" }, 404)));
    vi.stubGlobal("setInterval", vi.fn());
    render();
    await settle();
    const tree = render();
    expect(content(tree)).toContain("routing.graph.empty");
    expect(content(tree)).not.toContain("routing graph or project not found");
    expect(content(tree)).not.toContain("timeline-error");
  });
});


describe("GraphPanel adaptive execution", () => {
  it("submits the selected adaptive policy and displays it", async () => {
    fetchMock.mockImplementation((url: string, init?: RequestInit) => {
      if (url.endsWith("/routing/graph/frame-live")) return Promise.resolve(response(graph("frame-live")));
      if (url.endsWith("/routing/run") && init?.method === "POST") {
        return Promise.resolve(response({
          frame_id: "run-frame",
          graph: { ...graph("run-frame"), scheduling: { execution_policy: "adaptive" } },
        }));
      }
      return Promise.resolve(response({ error: "not found" }, 404));
    });
    let tree = render();
    await settle();
    const policy = find(tree, (node) => node.props?.id === "routing-policy")!;
    policy.props!.onChange!({ target: { value: "adaptive" } });
    tree = render();
    find(tree, (node) => node.type === "button" && content(node) === "routing.graph.run")!.props!.onClick!();
    await settle();
    tree = render();

    const post = fetchMock.mock.calls.find(([url, init]) => url === "/api/v1/routing/run" && (init as RequestInit)?.method === "POST");
    expect(post?.[1]).toEqual(expect.objectContaining({
      body: JSON.stringify({ request: "routing.graph.defaultRequest", policy: "adaptive" }),
    }));
    expect(content(tree)).toContain("routing.graph.policy.adaptive");
  });
});


describe("GraphView zoom", () => {
  it("zooms around the mouse position and enforces bounds", () => {
    expect(zoomedViewport({ x: 0, y: 0, scale: 1 }, 2, 100, 50)).toEqual({ x: -100, y: -50, scale: 2 });
    expect(zoomedViewport({ x: -100, y: -50, scale: 2 }, 0.5, 100, 50)).toEqual({ x: 0, y: 0, scale: 1 });
    expect(zoomedViewport({ x: 0, y: 0, scale: 3 }, 2, 0, 0).scale).toBe(4);
    expect(zoomedViewport({ x: 0, y: 0, scale: 0.4 }, 0.5, 0, 0).scale).toBe(0.35);
  });
});
