// @vitest-environment jsdom
import { describe, it, expect, beforeEach } from "vitest";
import { blockMessage, clearBlocked, markBlocked, readBlocked } from "./accountBlock";

describe("aviso de cuenta bloqueada", () => {
  beforeEach(() => clearBlocked());

  it("guarda y lee un bloqueo indefinido", () => {
    markBlocked({ status: "blocked" });
    expect(readBlocked().status).toBe("blocked");
    expect(blockMessage(readBlocked())).toMatch(/bloqueado/);
  });

  it("una suspensión vencida ya no se muestra", () => {
    markBlocked({ until: "2020-01-01T00:00:00Z" });
    expect(readBlocked()).toBeNull();
  });

  it("suspensión vigente muestra la fecha", () => {
    const fin = new Date(Date.now() + 3 * 86400000).toISOString();
    markBlocked({ until: fin });
    expect(readBlocked().status).toBe("suspended");
    expect(blockMessage(readBlocked())).toMatch(/suspendido hasta/);
  });
});
