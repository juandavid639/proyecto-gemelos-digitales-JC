import { describe, it, expect } from "vitest";
import {
  fmtGrade10Comma,
  fmtPctComma,
  planHeadline,
  planShortText,
  relativeDue,
  sortCoursesByUrgency,
  buildTimeline,
} from "./studentPlan";

const base = { passPct: 60, pendingWeightPct: 35, grade: { pct: 55, source: "promedio" } };

describe("formatos", () => {
  it("nota /10 y porcentajes con coma decimal", () => {
    expect(fmtGrade10Comma(72)).toBe("7,2");
    expect(fmtGrade10Comma(null)).toBe("—");
    expect(fmtPctComma(35)).toBe("35 %");
    expect(fmtPctComma(12.46)).toBe("12,5 %");
  });

  it("fecha relativa", () => {
    const now = new Date(2026, 9, 1, 10);
    expect(relativeDue(new Date(2026, 9, 1, 23).toISOString(), now)).toBe("Hoy");
    expect(relativeDue(new Date(2026, 9, 2, 8).toISOString(), now)).toBe("Mañana");
    expect(relativeDue(new Date(2026, 9, 6).toISOString(), now)).toBe("En 5 días");
    expect(relativeDue(new Date(2026, 8, 28).toISOString(), now)).toBe("Venció hace 3 días");
    expect(relativeDue(null, now)).toBe("");
  });
});

describe("planHeadline", () => {
  it("alcanzable: titular en lenguaje claro", () => {
    const h = planHeadline({ ...base, status: "alcanzable", neededForPassPct: 72 });
    expect(h.tone).toBe("info");
    expect(h.title).toBe("Para aprobar necesitas en promedio 7,2 en lo que falta (35 % del curso).");
  });

  it("difícil, asegurado, no alcanzable y sin datos", () => {
    expect(planHeadline({ ...base, status: "dificil", neededForPassPct: 95 }).tone).toBe("watch");
    expect(planHeadline({ ...base, status: "aprobado_asegurado" }).title).toMatch(/asegurado el 6,0/);
    const no = planHeadline({ ...base, status: "no_alcanzable" });
    expect(no.tone).toBe("critical");
    expect(no.detail).toMatch(/docente/);
    expect(planHeadline({ status: "sin_datos" }).tone).toBe("muted");
    expect(planHeadline(null).title).toBe("");
  });

  it("curso completo usa la nota final publicada", () => {
    const ok = planHeadline({ ...base, completo: true, status: "aprobado_asegurado", grade: { pct: 81, source: "final" } });
    expect(ok.title).toBe("¡Aprobaste! Todo el curso ya está calificado y tu nota final es 8,1.");
    const ko = planHeadline({ ...base, completo: true, status: "no_alcanzable", grade: { pct: 45, source: "promedio" } });
    expect(ko.tone).toBe("critical");
    expect(ko.title).toMatch(/tu promedio es 4,5/);
  });

  it("texto corto para Mi semestre", () => {
    expect(planShortText({ status: "alcanzable", neededForPassPct: 66 })).toBe("Necesitas 6,6 en lo que falta");
    expect(planShortText({ status: "aprobado_asegurado" })).toBe("Aprobación asegurada");
    expect(planShortText({ completo: true })).toBe("Curso calificado por completo");
  });
});

describe("Mi semestre", () => {
  const courses = [
    { orgUnitId: 1, risk: "bajo", overdueCount: 0, plan: { status: "aprobado_asegurado" } },
    { orgUnitId: 2, error: true },
    { orgUnitId: 3, risk: "medio", overdueCount: 2, plan: { status: "alcanzable" } },
    { orgUnitId: 4, risk: "alto", overdueCount: 0, plan: { status: "dificil" } },
    { orgUnitId: 5, risk: "medio", overdueCount: 0, plan: { status: "alcanzable" } },
  ];

  it("ordena por urgencia (igual que el backend)", () => {
    expect(sortCoursesByUrgency(courses).map((c) => c.orgUnitId)).toEqual([4, 3, 5, 1, 2]);
    expect(courses[0].orgUnitId).toBe(1); // no muta la entrada
  });

  it("línea de tiempo combinada por fecha", () => {
    const tl = buildTimeline([
      { orgUnitId: 1, name: "Finanzas", upcoming: [{ gradeObjectId: 9, name: "Quiz", dueDate: "2026-10-05T00:00:00Z" }] },
      { orgUnitId: 2, name: "Mercadeo", upcoming: [{ gradeObjectId: 7, name: "Ensayo", dueDate: "2026-10-03T00:00:00Z" }, { name: "Sin fecha" }] },
      { orgUnitId: 3, error: true, upcoming: [{ name: "x", dueDate: "2026-10-01T00:00:00Z" }] },
    ]);
    expect(tl.map((t) => `${t.courseName}:${t.name}`)).toEqual(["Mercadeo:Ensayo", "Finanzas:Quiz"]);
  });
});
