// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach } from "vitest";
import React from "react";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../utils/api", async (importOriginal) => ({
  ...(await importOriginal()),
  apiGet: vi.fn(),
}));

import { apiGet } from "../../utils/api";
import MySemesterPanel from "./MySemesterPanel";

const SEMESTER = {
  count: 3,
  courses: [
    {
      orgUnitId: 1, name: "Finanzas", risk: "bajo", overdueCount: 0, coveragePct: 50,
      grade: { pct: 85, source: "promedio" }, thresholds: { critical: 50, watch: 70 },
      upcoming: [{ gradeObjectId: 11, name: "Quiz 2", dueDate: "2026-10-06T00:00:00Z", weightPct: 10 }],
      plan: { status: "aprobado_asegurado", confiabilidad: "exacta" },
    },
    { orgUnitId: 2, name: "Estadística", error: true, risk: "pending", overdueCount: 0, upcoming: [] },
    {
      orgUnitId: 3, name: "Mercadeo", risk: "alto", overdueCount: 2, coveragePct: 60,
      grade: { pct: 42, source: "promedio" }, thresholds: { critical: 50, watch: 70 },
      upcoming: [{ gradeObjectId: 31, name: "Ensayo", dueDate: "2026-10-03T00:00:00Z", weightPct: 25 }],
      plan: { status: "dificil", neededForPassPct: 92, confiabilidad: "aproximada" },
    },
  ],
};

// Integración con varias interacciones: más lenta con toda la suite en paralelo.
describe("MySemesterPanel", { timeout: 30_000 }, () => {
  beforeEach(() => apiGet.mockReset());

  it("ordena por urgencia, combina entregas y abre el detalle", async () => {
    apiGet.mockResolvedValue(SEMESTER);
    const onSelect = vi.fn();
    render(<MySemesterPanel onClose={vi.fn()} onSelectCourse={onSelect} />);
    expect(screen.getByRole("dialog", { name: /Mi semestre/ })).toBeInTheDocument();

    const cursos = await screen.findByRole("heading", { name: /Mis cursos/ });
    const items = within(cursos.closest("section")).getAllByRole("heading", { level: 3 });
    expect(items.map((h) => h.textContent)).toEqual(["Mercadeo", "Finanzas", "Estadística"]);

    const timeline = screen.getByRole("heading", { name: /Próximas entregas/ }).closest("section");
    const entregas = within(timeline).getAllByRole("listitem").map((li) => li.textContent);
    expect(entregas[0]).toMatch(/Ensayo.*Mercadeo/);
    expect(entregas[1]).toMatch(/Quiz 2.*Finanzas/);

    expect(screen.getByText("2 vencidas sin nota")).toBeInTheDocument();
    expect(screen.getByText(/Necesitas 9,2 en lo que falta/)).toBeInTheDocument();
    expect(screen.getByText(/No pudimos leer este curso/)).toBeInTheDocument();
    expect(screen.getByText(/1 con entregas vencidas sin nota/)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Ver detalle de Mercadeo" }));
    expect(onSelect).toHaveBeenCalledWith(3);
  });

  it("actualizar pide refresh y cerrar llama onClose", async () => {
    apiGet.mockResolvedValue({ courses: [] });
    const onClose = vi.fn();
    render(<MySemesterPanel onClose={onClose} onSelectCourse={vi.fn()} />);
    expect(await screen.findByText(/No encontramos cursos activos/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Actualizar" }));
    expect(apiGet).toHaveBeenLastCalledWith("/gemelo/student/semester?refresh=true", expect.anything());
    await userEvent.click(screen.getByRole("button", { name: /Cerrar/ }));
    expect(onClose).toHaveBeenCalled();
  });

  it("muestra error con reintento", async () => {
    apiGet.mockRejectedValueOnce(new Error("boom"));
    render(<MySemesterPanel onClose={vi.fn()} onSelectCourse={vi.fn()} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("No pudimos cargar tu semestre");
  });
});
