import { describe, expect, it } from "vitest";
import { simpleMarkdownToHtml } from "./markdown";

describe("simpleMarkdownToHtml", () => {
  it("convierte negritas, cursivas y código", () => {
    expect(simpleMarkdownToHtml("**Ana** va *bien* con `7.2`")).toBe(
      "<strong>Ana</strong> va <em>bien</em> con <code>7.2</code>",
    );
  });

  it("arma listas con y sin numeración", () => {
    expect(simpleMarkdownToHtml("Riesgo:\n- Ana\n- Luis\n1. Uno\n2. Dos")).toBe(
      "Riesgo:<br><ul><li>Ana</li><li>Luis</li></ul><ol><li>Uno</li><li>Dos</li></ol>",
    );
  });

  it("escapa el HTML de entrada", () => {
    expect(simpleMarkdownToHtml("<img src=x onerror=alert(1)>")).toBe(
      "&lt;img src=x onerror=alert(1)&gt;",
    );
  });

  it("tolera texto parcial durante el streaming", () => {
    expect(simpleMarkdownToHtml("**Ana")).toBe("**Ana");
    expect(simpleMarkdownToHtml("")).toBe("");
  });
});
