import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { setLang } from "../../i18n/runtime";
import {
  RESEARCH_EXAMPLES,
  RESEARCH_GROUP_ORDER,
  renderResearchExamples,
  researchExampleCopy,
} from "./research-examples";

class FakeEl {
  tagName: string;
  id = "";
  type = "";
  children: FakeEl[] = [];
  parentNode: FakeEl | null = null;
  onclick: (() => unknown) | null = null;
  private text = "";
  private classes = new Set<string>();
  constructor(tag: string) {
    this.tagName = tag.toUpperCase();
  }
  get className(): string {
    return [...this.classes].join(" ");
  }
  set className(value: string) {
    this.classes = new Set(String(value).split(/\s+/).filter(Boolean));
  }
  get textContent(): string {
    return this.children.length
      ? this.children.map((c) => c.textContent).join("")
      : this.text;
  }
  set textContent(value: string) {
    this.children = [];
    this.text = value == null ? "" : String(value);
  }
  appendChild<T extends FakeEl>(child: T): T {
    child.parentNode = this;
    this.children.push(child);
    return child;
  }
  querySelectorAll(sel: string): FakeEl[] {
    const want = sel.startsWith(".") ? sel.slice(1).split(".") : null;
    const out: FakeEl[] = [];
    const walk = (node: FakeEl): void => {
      for (const child of node.children) {
        if (want && want.every((c) => child.classes.has(c))) out.push(child);
        walk(child);
      }
    };
    walk(this);
    return out;
  }
  querySelector(sel: string): FakeEl | null {
    return this.querySelectorAll(sel)[0] ?? null;
  }
}

function renderSection(): FakeEl {
  const host = new FakeEl("div");
  renderResearchExamples(host as unknown as ParentNode);
  return host.querySelector(".es-research")!;
}

beforeEach(async () => {
  await setLang("zh");
  vi.stubGlobal("document", {
    createElement: (tag: string) => new FakeEl(tag),
    querySelectorAll: () => [],
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("research-scenario example data", () => {
  it("covers five groups with two examples each", () => {
    expect(RESEARCH_GROUP_ORDER).toHaveLength(5);
    expect(RESEARCH_EXAMPLES).toHaveLength(10);
    for (const group of RESEARCH_GROUP_ORDER) {
      expect(RESEARCH_EXAMPLES.filter((e) => e.group === group)).toHaveLength(2);
    }
  });

  it("every example has a zh and en title, description and prompt", async () => {
    for (const lang of ["zh", "en"]) {
      await setLang(lang);
      for (const e of RESEARCH_EXAMPLES) {
        for (const part of ["title", "desc", "prompt"]) {
          const value = researchExampleCopy(`research.ex.${e.id}.${part}`);
          expect(value, `${lang}:${e.id}.${part}`).toBeTruthy();
          expect(value).not.toBe(`research.ex.${e.id}.${part}`);
        }
      }
    }
  });

  it("zh prompts keep the verbatim scenario wording", () => {
    const fragments: Record<string, string[]> = {
      drugPair: ["dept_id='013'", "陈皮→茯苓", "茯苓→陈皮", "支持度≥5%", "support/confidence/lift/count"],
      syndromeHerb: ["name_std LIKE '%脾虚%'", "置信度≥30%", "支持度'和'置信度"],
      community: ["50 味药", "保留权重≥50 的边", "Louvain", "固定随机种子", "社区只代表共现密度，不等于经典方"],
      coreHerbs: ["加权度 TOP10", "药对/角药", "三角形motif", "共现次数"],
      prescription: ["≥1000 次就诊", "Jaccard", "k-medoids", "k=4", "前 8 味", "临床证型"],
      symptom: ["category='症状'", "k=3", "自动诊断"],
      transitions: ["多次就诊", "前证→后证", "证A→证B→证C", "visit_seq", "下一次就诊"],
      firstVisit: ["visit_seq=1", "肝郁脾虚证", "visit_seq=2", "疾病传变或治疗有效"],
      herbUse: ["dept_id='013'", "去重就诊数/本科总就诊数", "率差", "医疗水平或疗效差异"],
      syndromes: ["TOP10 证型", "横向条形图", "疾病谱"],
    };
    for (const e of RESEARCH_EXAMPLES) {
      const prompt = researchExampleCopy(`research.ex.${e.id}.prompt`);
      for (const fragment of fragments[e.id] || []) {
        expect(prompt, `${e.id} missing ${fragment}`).toContain(fragment);
      }
    }
  });
});

describe("renderResearchExamples", () => {
  it("renders the section with five groups and ten cards", () => {
    const section = renderSection();
    expect(section.querySelector(".es-research-title")!.textContent).toBe("科研场景示例");
    const groups = section.querySelectorAll(".es-research-group");
    expect(groups).toHaveLength(5);
    expect(groups[0]!.querySelector(".es-research-group-t")!.textContent).toBe("关联规则挖掘");
    expect(section.querySelectorAll(".es-research-card")).toHaveLength(10);
  });

  it("each card carries the scenario tag, title, one-line description and full prompt", () => {
    const card = renderSection().querySelector(".es-research-card")!;
    expect(card.tagName).toBe("BUTTON");
    expect(card.type).toBe("button");
    expect(card.querySelector(".es-research-scene")!.textContent).toBe("关联规则挖掘");
    expect(card.querySelector(".es-chip-t")!.textContent).toBe("药-药关联规则");
    expect(card.querySelector(".es-research-desc")!.textContent).toBeTruthy();
    const prompt = card.querySelector(".es-research-prompt")!.textContent;
    expect(prompt).toBe(researchExampleCopy("research.ex.drugPair.prompt"));
  });

  it("a card click dispatches the question through the lane send", () => {
    const send = vi.fn();
    vi.stubGlobal("send", send);
    const cards = renderSection().querySelectorAll(".es-research-card");
    cards[0]!.onclick!();
    expect(send).toHaveBeenCalledTimes(1);
    expect(send).toHaveBeenCalledWith(researchExampleCopy("research.ex.drugPair.prompt"));
    cards[9]!.onclick!();
    expect(send).toHaveBeenLastCalledWith(researchExampleCopy("research.ex.syndromes.prompt"));
  });

  it("follows the active language", async () => {
    await setLang("en");
    const section = renderSection();
    expect(section.querySelector(".es-research-title")!.textContent).toBe(
      "Research scenario examples",
    );
    expect(section.querySelector(".es-research-group-t")!.textContent).toBe(
      "Association rule mining",
    );
  });
});
