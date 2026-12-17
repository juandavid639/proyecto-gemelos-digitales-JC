// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach } from "vitest";
import React from "react";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("../../utils/api", async (importOriginal) => ({
  ...(await importOriginal()),
  apiGet: vi.fn(),
}));

import { apiGet } from "../../utils/api";
import PassPlanCard from "./PassPlanCard";

const PLAN = {
  status: "alcanzable",
  confiabilidad: "aproximada",
  confiabilidadMotivo: "Tu curso calcula la nota con fórmulas o cortes en Brightspace.",
  passPct: 60,
  watchPct: 70,
  currentAvgPct: 55,
  coveragePct: 65,
  pendingWeightPct: 35,
  neededForPassPct: 72,
  neededForWatchPct: 90.6,
  completo: false,
  grade: { pct: 55, source: "promedio" },
  bonusItemsCount: 1,
  pendingItems: [
    { gradeObjectId: 1, name: "Parcial final", weightPct: 20, dueDate: "2026-10-05T00:00:00Z", isOverdue: false },
    { gradeObjectId: 2, name: "Taller 3", weightPct: 15, dueDate: "2026-09-20T00:00:00Z", isOverdue: true },
  ],
};

describe("PassPlanCard", () => {
  beforeEach(() => apiGet.mockReset());

  it("muestra el titular, lo que falta y la nota de aproximación", async () => {
    apiGet.mockResolvedValue(PLAN);
    render(<PassPlanCard orgUnitId={77} />);
    expect(screen.getByRole("status")).toHaveTextContent("Calculando");
    expect(await screen.findByTestId("plan-headline")).toHaveTextContent(
      "Para aprobar necesitas en promedio 7,2 en lo que falta (35 % del curso)."
    );
    expect(apiGet).toHaveBeenCalledWith("/gemelo/student/course/77/plan", expect.anything());
    expect(screen.getByRole("heading", { name: /Qué necesito para aprobar/ })).toBeInTheDocument();
    expect(screen.getByText("Parcial final")).toBeInTheDocument();
    expect(screen.getByText(/Fecha vencida .* aún sin nota/)).toBeInTheDocument();
    expect(screen.getByTestId("plan-approx")).toHaveTextContent("Cálculo aproximado");
    expect(screen.getByText(/bonos pueden subir/)).toBeInTheDocument();
    expect(screen.getByText("Para llegar a 7,0")).toBeInTheDocument();
  });

  it("curso exacto y completo: sin lista ni nota de aproximación", async () => {
    apiGet.mockResolvedValue({
      ...PLAN, status: "aprobado_asegurado", confiabilidad: "exacta", confiabilidadMotivo: null,
      completo: true, pendingItems: [], neededForPassPct: null, bonusItemsCount: 0,
      grade: { pct: 82, source: "final" },
    });
    render(<PassPlanCard orgUnitId={77} />);
    expect(await screen.findByTestId("plan-headline")).toHaveTextContent("¡Aprobaste!");
    expect(screen.getByText("Tu nota final")).toBeInTheDocument();
    expect(screen.queryByTestId("plan-approx")).toBeNull();
    expect(screen.queryByText(/Lo que falta/)).toBeNull();
  });

  it("error con botón de reintento", async () => {
    apiGet.mockRejectedValueOnce(new Error("500")).mockResolvedValueOnce(PLAN);
    render(<PassPlanCard orgUnitId={77} />);
    const retry = await screen.findByRole("button", { name: "Reintentar" });
    await userEvent.click(retry);
    await waitFor(() => expect(screen.getByTestId("plan-headline")).toBeInTheDocument());
    expect(apiGet).toHaveBeenCalledTimes(2);
  });
});
