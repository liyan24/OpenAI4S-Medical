import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const hookState: unknown[] = [];
let hookCursor = 0;
vi.mock("preact/hooks", () => ({
  useState: (initial: unknown) => {
    const index = hookCursor++;
    if (hookState.length === index) hookState.push(initial);
    return [hookState[index], (value: unknown) => {
      hookState[index] = typeof value === "function"
        ? (value as (previous: unknown) => unknown)(hookState[index])
        : value;
    }];
  },
}));
vi.mock("../../i18n", () => ({
  t: (key: string, ...args: unknown[]) => [key, ...args].join(" "),
}));

import { ModelDescriptionRow, SpecialistCatalog } from "./RoutingCatalog";

type Node = { type?: unknown; props?: Record<string, unknown> & { children?: unknown; onClick?: () => void } };
const response = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const fetchMock = vi.fn();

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
  return node && typeof node === "object" ? content((node as Node).props?.children) : "";
}

beforeEach(() => {
  hookState.length = 0;
  hookCursor = 0;
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => vi.unstubAllGlobals());

describe("routing catalog rendering", () => {
  it("renders specialist model, skills, description and capabilities", () => {
    const tree = SpecialistCatalog({ specialists: [{
      id: "rws-expert",
      model_id: "gpt-research",
      skill_names: ["tcm-rws-stats", "tcm-paper-writer"],
      description: "Real-world study analysis",
      capabilities: ["cohort comparison", "IMRaD writing"],
    }] });
    const text = content(tree);
    for (const value of [
      "rws-expert", "gpt-research", "tcm-rws-stats", "tcm-paper-writer",
      "Real-world study analysis", "cohort comparison", "IMRaD writing",
    ]) expect(text).toContain(value);
  });

  it("edits and saves a model description through the catalog contract", async () => {
    fetchMock.mockResolvedValue(response({ ok: true }));
    const onSaved = vi.fn();
    const model = {
      id: "gpt-research",
      provider: "openai_responses",
      description: "Research synthesis",
      strengths: ["reasoning"],
      category: "text",
      available: true,
      capabilities: ["text_generation"],
    };
    const render = () => {
      hookCursor = 0;
      return ModelDescriptionRow({ model, onSaved }) as Node;
    };
    let tree = render();
    expect(content(tree)).toContain("Research synthesis");
    expect(content(tree)).toContain("reasoning");
    find(tree, (node) => node.type === "button")!.props!.onClick!();
    tree = render();
    const textarea = find(tree, (node) => node.type === "textarea")!;
    (textarea.props!.onInput as (event: unknown) => void)({ target: { value: "Cohort statistics" } });
    tree = render();
    const save = find(tree, (node) => node.type === "button" && content(node) === "common.save")!;
    await (save.props!.onClick as () => Promise<void>)();
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/routing/catalog/models/gpt-research",
      expect.objectContaining({ method: "PATCH", body: JSON.stringify({ description: "Cohort statistics" }) }),
    );
    await vi.waitFor(() => expect(onSaved).toHaveBeenCalledWith("gpt-research", "Cohort statistics"));
  });
});
