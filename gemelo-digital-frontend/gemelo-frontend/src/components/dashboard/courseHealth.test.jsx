// @vitest-environment jsdom
// Alertas del curso y tarjeta "Salud del curso" del tablero docente.
import React from "react";
import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";

vi.mock("../../utils/api", () => ({ apiGet: vi.fn() }));

import { apiGet } from "../../utils/api";
import TeacherAlerts from "./TeacherAlerts";
import CourseHealthCard from "./CourseHealthCard";

const ALERTS = {
  alerts: [
    {
      id: "corte-vencido-1", severity: "alta", title: "Corte 1: vencido sin reporte",
      message: "Venció el 01/10/2026 y solo el 30 % de los estudiantes tiene nota.", count: 14,
      items: ["14 estudiantes sin nota"], moreItems: 0,
      action: { label: "Ir a Calificaciones", where: "Brightspace › Calificaciones", url: "https://cesa.brightspace.com/d2l/x?ou=7" },
    },
    {
      id: "estudiantes-sin-acceso", severity: "media", title: "2 estudiantes sin ingresar al curso",
      message: "Un mensaje corto ayuda.", count: 2, items: ["Ana (hace 20 días)"], moreItems: 1,
      action: { label: "Ir a Lista de clase", where: "Lista de clase", url: "javascript:alert(1)" },
    },
  ],
  counts: { alta: 1, media: 1, info: 0 },
  notes: [],
};

beforeEach(() => {
  vi.clearAllMocks();
  sessionStorage.clear();
});

describe("TeacherAlerts", () => {
  it("muestra las alertas con su severidad, detalle y enlace seguro", async () => {
    apiGet.mockResolvedValue(ALERTS);
    render(<TeacherAlerts orgUnitId={7} />);
    await screen.findByText("Corte 1: vencido sin reporte");
    expect(apiGet).toHaveBeenCalledWith("/gemelo/course/7/teacher-alerts", expect.any(Object));
    const items = screen.getAllByRole("listitem");
    expect(items[0]).toHaveAttribute("data-severity", "alta");
    expect(items[0].style.background).toBe("var(--critical-bg)");
    expect(items[1]).toHaveAttribute("data-severity", "media");
    expect(screen.getByText(/Ana \(hace 20 días\) · y 1 más/)).toBeInTheDocument();
    const link = screen.getByRole("link", { name: /Ir a Calificaciones/ });
    expect(link).toHaveAttribute("href", "https://cesa.brightspace.com/d2l/x?ou=7");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
    // URL no https: no se renderiza como enlace
    expect(screen.queryByRole("link", { name: /Ir a Lista de clase/ })).toBeNull();
  });

  it("descarta una alerta por sesión y la recuerda al volver a montar", async () => {
    apiGet.mockResolvedValue(ALERTS);
    const { unmount } = render(<TeacherAlerts orgUnitId={7} />);
    await screen.findByText("Corte 1: vencido sin reporte");
    fireEvent.click(screen.getByRole("button", { name: "Descartar alerta: Corte 1: vencido sin reporte" }));
    expect(screen.queryByText("Corte 1: vencido sin reporte")).toBeNull();
    expect(JSON.parse(sessionStorage.getItem("gemelo_dismissed_alerts_7"))).toEqual(["corte-vencido-1"]);
    unmount();

    render(<TeacherAlerts orgUnitId={7} />);
    await screen.findByText("2 estudiantes sin ingresar al curso");
    expect(screen.queryByText("Corte 1: vencido sin reporte")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Mostrar descartadas (1)" }));
    expect(screen.getByText("Corte 1: vencido sin reporte")).toBeInTheDocument();
  });

  it("estado vacío: Todo al día", async () => {
    apiGet.mockResolvedValue({ alerts: [], counts: {}, notes: [] });
    render(<TeacherAlerts orgUnitId={7} />);
    expect(await screen.findByText("Todo al día")).toBeInTheDocument();
  });

  it("muestra un error si la carga falla y permite actualizar", async () => {
    apiGet.mockRejectedValueOnce(Object.assign(new Error("x"), { status: 500 }));
    render(<TeacherAlerts orgUnitId={7} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("No se pudieron cargar las alertas del curso.");
    apiGet.mockResolvedValueOnce({ alerts: [], notes: [] });
    fireEvent.click(screen.getByRole("button", { name: "Actualizar alertas" }));
    await screen.findByText("Todo al día");
    expect(apiGet).toHaveBeenLastCalledWith("/gemelo/course/7/teacher-alerts?refresh=true", expect.any(Object));
  });
});

const HEALTH = {
  score: 60,
  counts: { ok: 3, advertencia: 1, error: 1, info: 1 },
  checks: [
    { id: "nota-final", title: "Calificación final calculada", status: "ok", message: "Todo bien.", suggestion: "", items: [], moreItems: 0, action: null },
    { id: "bonos", title: "Bonos", status: "info", message: "1 bono.", suggestion: "", items: ["Bono"], moreItems: 0, action: null },
    {
      id: "pesos", title: "Pesos del libro de calificaciones", status: "error",
      message: "Los pesos no suman 100 %.", suggestion: "Ajusta los pesos.", items: ["Total del curso: 90 %"], moreItems: 0,
      action: { label: "Administrar calificaciones", url: "https://cesa.brightspace.com/d2l/g?ou=7" },
    },
    { id: "cortes", title: "Cortes del curso", status: "advertencia", message: "2 de 3.", suggestion: "Crea el corte.", items: ["Corte 3"], moreItems: 2, action: null },
  ],
};

describe("CourseHealthCard", () => {
  it("muestra el puntaje plegada y los chequeos ordenados al expandir", async () => {
    apiGet.mockResolvedValue(HEALTH);
    render(<CourseHealthCard orgUnitId={7} />);
    expect(await screen.findByTestId("health-score")).toHaveTextContent("60%");
    expect(screen.getByText("2 puntos por revisar")).toBeInTheDocument();
    expect(apiGet).toHaveBeenCalledWith("/gemelo/course/7/structure-check", expect.any(Object));
    expect(screen.queryByText("Pesos del libro de calificaciones")).toBeNull();

    const toggle = screen.getByRole("button", { name: /Salud del curso/ });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");

    const rows = screen.getAllByRole("listitem").filter((li) => li.dataset.status);
    expect(rows.map((r) => r.dataset.status)).toEqual(["error", "advertencia", "info", "ok"]);
    expect(screen.getByText("Ajusta los pesos.")).toBeInTheDocument();
    expect(screen.getByText("y 2 más")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Administrar calificaciones/ })).toHaveAttribute("href", "https://cesa.brightspace.com/d2l/g?ou=7");
  });

  it("volver a revisar pide refresh y muestra error si falla", async () => {
    apiGet.mockResolvedValueOnce(HEALTH).mockRejectedValueOnce(new Error("x"));
    render(<CourseHealthCard orgUnitId={7} defaultOpen />);
    await screen.findByText("Pesos del libro de calificaciones");
    fireEvent.click(screen.getByRole("button", { name: "Volver a revisar la estructura" }));
    await waitFor(() => expect(apiGet).toHaveBeenLastCalledWith("/gemelo/course/7/structure-check?refresh=true", expect.any(Object)));
    expect(await screen.findByRole("alert")).toHaveTextContent("No se pudo revisar la estructura del curso.");
  });
});
