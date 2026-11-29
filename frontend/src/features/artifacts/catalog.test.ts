import { afterEach, describe, expect, it } from "vitest";
import { compatibilityRendererDescriptor, scientificRenderers } from "./catalog";

describe("scientificRenderers empty-value defense (app.js:8578)", () => {
  afterEach(() => {
    delete (globalThis as { OpenAI4SScientificRenderers?: unknown }).OpenAI4SScientificRenderers;
  });

  it("returns null when the UMD global is missing", () => {
    delete (globalThis as { OpenAI4SScientificRenderers?: unknown }).OpenAI4SScientificRenderers;
    expect(scientificRenderers()).toBeNull();
  });

  it("returns the runtime object when present, including a non-function placeholder", () => {
    const api = { rendererIdFromDescriptor: () => "sequence" };
    (globalThis as { OpenAI4SScientificRenderers?: unknown }).OpenAI4SScientificRenderers = api;
    expect(scientificRenderers()).toBe(api);
  });
});

describe("compatibilityRendererDescriptor (app.js:8593-8609)", () => {
  it("maps supported extensions onto renderer ids", () => {
    const cases: Array<[string, string]> = [
      ["plot.png", "image"],
      ["paper.pdf", "pdf"],
      ["report.html", "html-preview"],
      ["struct.pdb", "download"],
      ["mol.sdf", "download"],
      ["peaks.bed", "genome-track"],
      ["aln.sto", "msa"],
      ["reads.fasta", "sequence"],
      ["notes.md", "markdown"],
      ["paper.tex", "latex"],
      ["table.csv", "table"],
      ["log.txt", "text"],
      ["blob.bin", "download"],
    ];
    for (const [filename, id] of cases) {
      const desc = compatibilityRendererDescriptor({ id: "a", filename });
      expect(desc.renderer?.renderer_id, filename).toBe(id);
      expect(desc.matched_by).toBe("compatibility");
    }
  });
});
