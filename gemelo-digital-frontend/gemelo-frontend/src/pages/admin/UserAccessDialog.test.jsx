// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach } from "vitest";
import React from "react";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../utils/api", async (importOriginal) => ({
  ...(await importOriginal()),
  apiPut: vi.fn(),
  apiDelete: vi.fn(),
}));

import { apiDelete, apiPut } from "../../utils/api";
import UserAccessDialog from "./UserAccessDialog";
import { accessLabel } from "./userAccessUtils";

const USER = { user_id: "8325", name: "JUAN DAVID" };

// Integración con varias interacciones: más lenta con toda la suite en paralelo.
describe("UserAccessDialog", { timeout: 30_000 }, () => {
  beforeEach(() => { apiPut.mockReset(); apiDelete.mockReset(); });

  it("bloquea al usuario", async () => {
    apiPut.mockResolvedValue({ item: { user_id: "8325", status: "blocked" } });
    const onDone = vi.fn();
    render(<UserAccessDialog user={USER} current={null} onClose={() => {}} onDone={onDone} />);
    await userEvent.click(screen.getByRole("button", { name: "Bloquear" }));
    expect(apiPut).toHaveBeenCalledWith("/gemelo/admin/user-access/8325", expect.objectContaining({ status: "blocked" }));
    expect(onDone).toHaveBeenCalledWith({ user_id: "8325", status: "blocked" });
  });

  it("suspende hasta una fecha", async () => {
    apiPut.mockResolvedValue({ item: { user_id: "8325", status: "suspended" } });
    render(<UserAccessDialog user={USER} current={null} onClose={() => {}} onDone={() => {}} />);
    await userEvent.click(screen.getByLabelText(/Suspender hasta una fecha/));
    await userEvent.click(screen.getByRole("button", { name: "Suspender" }));
    const body = apiPut.mock.calls[0][1];
    expect(body.status).toBe("suspended");
    expect(body.until).toMatch(/T23:59:59-05:00$/);
  });

  it("desbloquea a un usuario bloqueado", async () => {
    apiDelete.mockResolvedValue({ ok: true });
    const onDone = vi.fn();
    render(<UserAccessDialog user={USER} current={{ status: "blocked" }} onClose={() => {}} onDone={onDone} />);
    await userEvent.click(screen.getByRole("button", { name: "Desbloquear" }));
    expect(apiDelete).toHaveBeenCalledWith("/gemelo/admin/user-access/8325");
    expect(onDone).toHaveBeenCalledWith(null);
  });

  it("etiquetas de estado", () => {
    expect(accessLabel(null).text).toBe("Activo");
    expect(accessLabel({ status: "blocked" }).text).toBe("Bloqueado");
    expect(accessLabel({ status: "suspended", until: "2027-01-10T23:59:59Z" }).text).toMatch(/Suspendido hasta/);
  });
});
