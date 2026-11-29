import { describe, expect, it } from "vitest";
import { modelProtocolOptions } from "./models";

describe("model protocol options", () => {
  it("hides Ark and Volcengine even when the daemon still advertises them", () => {
    expect(modelProtocolOptions([
      "ark", "chatgpt", "volcengine", "claude", "gemini", "openai_responses",
    ]).map((option) => option.value)).toEqual([
      "chatgpt", "claude", "gemini", "openai_responses",
    ]);
    expect(modelProtocolOptions(["ark", "volcengine"]).map((option) => option.value)).toEqual([
      "chatgpt", "claude", "gemini", "openai_responses",
    ]);
  });
});
