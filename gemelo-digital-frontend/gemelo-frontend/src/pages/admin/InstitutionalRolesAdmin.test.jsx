// @vitest-environment jsdom
// Sección "Roles institucionales" del Panel de Administración: listar,
// agregar (buscar usuario + rol + alcance), editar y quitar con confirmación.
import { describe, it, expect, vi, beforeEach } from "vitest";
import React from "react";
import { render, screen, within, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../utils/api", async (importOriginal) => ({
  ...(await importOriginal()),
  apiGet: vi.fn(),
  apiPut: vi.fn(),
  apiDelete: vi.fn(),
}));

import { apiGet, apiPut, apiDelete } from "../../utils/api";
import InstitutionalRolesAdmin from "./InstitutionalRolesAdmin";

let filas;

beforeEach(() => {
  filas = [
    { user_id: "600", role: "vicerrectoria", scope: null, display_name: "Víctor Vice", updated_at: "2026-12-01T10:00:00Z" },
    { user_id: "500", role: "director_programa", scope: { areas: ["FIN"], categories: ["PREGRADO"] }, display_name: "Dora Directora", updated_at: "2026-12-01T10:00:00Z" },
  ];
  apiGet.mockReset();
  apiPut.mockReset();
  apiDelete.mockReset();
  apiGet.mockImplementation(async (path) => {
    if (path === "/gemelo/roles") return { items: filas };
    if (path === "/gemelo/roles/areas") {
      return { areas: [{ key: "FIN", courses: 4 }, { key: "MAT", courses: 2 }], categories: [{ key: "PREGRADO", courses: 5 }, { key: "POSGRADO", courses: 1 }] };
    }
    if (path.startsWith("/gemelo/roles/users")) {
      return { items: [{ user_id: "321", name: "Marta Mercadeo", email: "marta@cesa.edu.co" }] };
    }
    throw new Error(`ruta inesperada ${path}`);
  });
  apiPut.mockResolvedValue({ ok: true });
  apiDelete.mockResolvedValue({ ok: true });
});

// Integración con varias interacciones: más lenta con toda la suite en paralelo.
describe("InstitutionalRolesAdmin", { timeout: 30_000 }, () => {
  it("lista las asignaciones con su alcance", async () => {
    render(<InstitutionalRolesAdmin />);
    expect(await screen.findByText("Dora Directora")).toBeTruthy();
    expect(screen.getByText("Áreas: FIN · Categorías: PREGRADO")).toBeTruthy();
    expect(screen.getByText("Solo agregados")).toBeTruthy();
  });

  it("agrega un director buscando al usuario y eligiendo áreas", async () => {
    const user = userEvent.setup();
    render(<InstitutionalRolesAdmin />);
    await screen.findByText("Dora Directora");
    await user.click(screen.getByRole("button", { name: "Agregar rol" }));
    await user.type(screen.getByLabelText(/Buscar usuario/), "mar");
    await user.click(await screen.findByRole("button", { name: /Marta Mercadeo/ }));
    expect(screen.getByLabelText("Id de Brightspace").value).toBe("321");
    // Sin alcance no se guarda.
    await user.click(screen.getByRole("button", { name: "Guardar rol" }));
    expect(screen.getByRole("alert").textContent).toMatch(/al menos un área/);
    expect(apiPut).not.toHaveBeenCalled();
    await user.click(screen.getByRole("checkbox", { name: /MAT/ }));
    await user.click(screen.getByRole("checkbox", { name: /POSGRADO/ }));
    await user.click(screen.getByRole("button", { name: "Guardar rol" }));
    await waitFor(() => expect(apiPut).toHaveBeenCalledTimes(1));
    expect(apiPut).toHaveBeenCalledWith("/gemelo/roles", {
      user_id: "321", role: "director_programa", display_name: "Marta Mercadeo",
      scope: { areas: ["MAT"], categories: ["POSGRADO"] },
    });
  });

  it("vicerrectoría no envía alcance", async () => {
    const user = userEvent.setup();
    render(<InstitutionalRolesAdmin />);
    await screen.findByText("Dora Directora");
    await user.click(screen.getByRole("button", { name: "Agregar rol" }));
    await user.type(screen.getByLabelText("Id de Brightspace"), "77");
    await user.selectOptions(screen.getByLabelText("Rol"), "vicerrectoria");
    expect(screen.queryByRole("checkbox")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Guardar rol" }));
    await waitFor(() => expect(apiPut).toHaveBeenCalledWith("/gemelo/roles", {
      user_id: "77", role: "vicerrectoria", display_name: null, scope: null,
    }));
  });

  it("edita el alcance de un director existente", async () => {
    const user = userEvent.setup();
    render(<InstitutionalRolesAdmin />);
    await user.click(await screen.findByRole("button", { name: "Editar rol de Dora Directora" }));
    expect(screen.getByRole("checkbox", { name: /FIN/ }).checked).toBe(true);
    await user.click(screen.getByRole("checkbox", { name: /FIN/ }));
    await user.click(screen.getByRole("checkbox", { name: /MAT/ }));
    await user.click(screen.getByRole("button", { name: "Guardar rol" }));
    await waitFor(() => expect(apiPut).toHaveBeenCalledWith("/gemelo/roles", {
      user_id: "500", role: "director_programa", display_name: "Dora Directora",
      scope: { areas: ["MAT"], categories: ["PREGRADO"] },
    }));
  });

  it("quitar pide confirmación y solo borra al confirmar", async () => {
    const user = userEvent.setup();
    render(<InstitutionalRolesAdmin />);
    await user.click(await screen.findByRole("button", { name: "Quitar rol de Víctor Vice" }));
    let dialog = screen.getByRole("dialog");
    expect(within(dialog).getByText(/dejará de tener el rol/)).toBeTruthy();
    await user.click(within(dialog).getByRole("button", { name: "Cancelar" }));
    expect(apiDelete).not.toHaveBeenCalled();
    expect(screen.queryByRole("dialog")).toBeNull();

    await user.click(screen.getByRole("button", { name: "Quitar rol de Víctor Vice" }));
    dialog = screen.getByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Sí, quitar rol" }));
    await waitFor(() => expect(apiDelete).toHaveBeenCalledWith("/gemelo/roles/600/vicerrectoria"));
  });
});
