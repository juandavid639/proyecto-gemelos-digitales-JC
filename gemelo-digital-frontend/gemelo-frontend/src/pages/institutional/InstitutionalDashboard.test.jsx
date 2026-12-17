// @vitest-environment jsdom
// Tablero institucional: períodos guardados → agregados (KPIs, distribución,
// tablas ordenables por área y categoría) y exportación CSV del agregado.
import { describe, it, expect, vi, beforeEach } from "vitest";
import React from "react";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../utils/api", async (importOriginal) => ({
  ...(await importOriginal()),
  apiGet: vi.fn(),
}));
vi.mock("../../utils/export", async (importOriginal) => ({
  ...(await importOriginal()),
  downloadCsv: vi.fn(),
}));

import { apiGet } from "../../utils/api";
import { downloadCsv } from "../../utils/export";
import { AuthContext } from "../../context/useAuth";
import InstitutionalDashboard from "../InstitutionalDashboard";
import { sortGroups, aggregateCsvRows, distributionShares, fmtPct, CSV_HEADERS } from "./institutionalUtils";

function grupo(key, extra = {}) {
  return {
    key, courses: 2, coursesWithData: 2, pending: 0, students: 40, studentsWithGrade: 30,
    avgFinalPct: 70, distribution: { critico: 5, observacion: 10, solido: 15 },
    atRisk: 8, atRiskPct: 20, cortes: { total: 4, published: 3, overdue: 1, publishedPct: 75, overduePct: 25 },
    gradingBacklog: { pending: 6, stale: 2, coursesWithPending: 1 }, withoutFinalGrade: 0,
    freshness: { oldest: "2026-12-01T10:00:00Z", newest: "2026-12-05T10:00:00Z" },
    ...extra,
  };
}

const OVERVIEW = {
  semester: { id: 45558, code: "202620", name: "202620 2DO PREGRADO / POSGRADO" },
  scope: null,
  note: "Datos guardados; se actualizan cuando coordinación consulta el período.",
  total: grupo(null, { courses: 5, coursesWithData: 4, pending: 1, students: 100, atRisk: 21, atRiskPct: 21 }),
  byArea: [
    grupo("FIN", { courses: 3, atRiskPct: 10 }),
    grupo("MAT", { courses: 2, atRiskPct: 35, avgFinalPct: null }),
  ],
  byCategory: [grupo("PREGRADO", { courses: 5 })],
};

function renderPage(auth = {}) {
  return render(
    <AuthContext.Provider value={{ isSuperAdmin: false, isProgramDirector: false, ...auth }}>
      <MemoryRouter>
        <InstitutionalDashboard />
      </MemoryRouter>
    </AuthContext.Provider>,
  );
}

// Integración con varias interacciones: más lenta con toda la suite en paralelo.
describe("institutionalUtils", { timeout: 30_000 }, () => {
  it("ordena por columna y deja los vacíos al final", () => {
    const rows = [grupo("A", { avgFinalPct: 50 }), grupo("B", { avgFinalPct: null }), grupo("C", { avgFinalPct: 90 })];
    expect(sortGroups(rows, "avgFinalPct", "desc").map((g) => g.key)).toEqual(["C", "A", "B"]);
    expect(sortGroups(rows, "avgFinalPct", "asc").map((g) => g.key)).toEqual(["A", "C", "B"]);
    expect(sortGroups(rows, "key", "desc").map((g) => g.key)).toEqual(["C", "B", "A"]);
  });

  it("calcula los tramos de la distribución y formatea porcentajes", () => {
    expect(distributionShares({ critico: 1, observacion: 1, solido: 2 })).toMatchObject({ critico: 25, solido: 50, total: 4 });
    expect(distributionShares({})).toBeNull();
    expect(fmtPct(null)).toBe("—");
    expect(fmtPct(20)).toBe("20%");
    expect(fmtPct(12.34)).toBe("12.3%");
  });

  it("arma las filas del CSV: total, áreas y categorías", () => {
    const rows = aggregateCsvRows(OVERVIEW);
    expect(rows).toHaveLength(4);
    expect(rows[0].slice(0, 3)).toEqual(["Total", "Total", 5]);
    expect(rows[1].slice(0, 2)).toEqual(["Área", "FIN"]);
    expect(rows[3].slice(0, 2)).toEqual(["Categoría", "PREGRADO"]);
    expect(rows.every((r) => r.length === CSV_HEADERS.length)).toBe(true);
    expect(aggregateCsvRows(null)).toEqual([]);
  });
});

describe("InstitutionalDashboard", () => {
  beforeEach(() => {
    apiGet.mockReset();
    downloadCsv.mockReset();
    apiGet.mockImplementation(async (path) => {
      if (path.startsWith("/gemelo/institutional/semesters")) {
        return { items: [{ id: 45558, code: "202620", name: "202620 2DO PREGRADO / POSGRADO" }] };
      }
      if (path.startsWith("/gemelo/institutional/overview")) return OVERVIEW;
      throw new Error(`ruta inesperada ${path}`);
    });
  });

  it("muestra KPIs, nota de frescura y tablas por área y categoría", async () => {
    renderPage();
    expect(await screen.findByText("Por área")).toBeTruthy();
    expect(apiGet).toHaveBeenCalledWith("/gemelo/institutional/overview?semesterId=45558");
    expect(screen.getByText(/Datos guardados; se actualizan cuando coordinación consulta el período/)).toBeTruthy();
    expect(screen.getByText("4 con datos · 1 sin datos guardados")).toBeTruthy();
    expect(screen.getByText("21 estudiantes")).toBeTruthy();
    expect(screen.getByText("Por categoría")).toBeTruthy();
    expect(screen.getByRole("rowheader", { name: "PREGRADO" })).toBeTruthy();
  });

  it("ordena la tabla por área al hacer clic en el encabezado", async () => {
    const user = userEvent.setup();
    renderPage();
    const titulo = await screen.findByText("Por área");
    const tabla = within(titulo.closest("section")).getByRole("table");
    const claves = () => within(tabla).getAllByRole("rowheader").map((th) => th.textContent);
    expect(claves()).toEqual(["FIN", "MAT"]); // por cursos, desc
    await user.click(within(tabla).getByRole("button", { name: /En riesgo/ }));
    expect(claves()).toEqual(["MAT", "FIN"]);
    await user.click(within(tabla).getByRole("button", { name: /En riesgo/ }));
    expect(claves()).toEqual(["FIN", "MAT"]);
    const th = within(tabla).getByRole("button", { name: /En riesgo/ }).closest("th");
    expect(th.getAttribute("aria-sort")).toBe("ascending");
  });

  it("exporta el agregado a CSV", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("Por área");
    await user.click(screen.getByRole("button", { name: /Exportar CSV/ }));
    expect(downloadCsv).toHaveBeenCalledTimes(1);
    const [nombre, headers, rows] = downloadCsv.mock.calls[0];
    expect(nombre).toBe("tablero_institucional_202620.csv");
    expect(headers).toBe(CSV_HEADERS);
    expect(rows).toHaveLength(4);
  });

  it("muestra el alcance del director", async () => {
    apiGet.mockImplementation(async (path) => (path.includes("semesters")
      ? { items: [{ id: 1, code: "202620", name: "x" }] }
      : { ...OVERVIEW, scope: { areas: ["FIN"], categories: ["PREGRADO"] } }));
    renderPage({ isProgramDirector: true });
    expect(await screen.findByText(/Tu alcance: Áreas: FIN · Categorías: PREGRADO/)).toBeTruthy();
  });

  it("sin períodos guardados explica de dónde salen los datos", async () => {
    apiGet.mockResolvedValue({ items: [] });
    renderPage();
    expect(await screen.findByText(/Aún no hay períodos con datos guardados/)).toBeTruthy();
  });

  it("muestra el error del backend", async () => {
    apiGet.mockImplementation(async (path) => {
      if (path.includes("semesters")) return { items: [{ id: 1, code: "202620", name: "x" }] };
      const err = new Error("HTTP 403");
      err.body = { detail: "No tienes acceso al tablero institucional." };
      throw err;
    });
    renderPage();
    expect(await screen.findByRole("alert")).toHaveProperty("textContent", "No tienes acceso al tablero institucional.");
  });
});
