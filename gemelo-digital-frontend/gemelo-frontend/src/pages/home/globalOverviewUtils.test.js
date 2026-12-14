import { describe, expect, it } from "vitest";
import {
  coursesNeedingAttention,
  globalKpis,
  hasStale,
  oldestGeneratedAt,
  pendingCourseIds,
  withoutPending,
} from "./globalOverviewUtils";

const summary = (over = {}) => ({
  generatedAt: "2026-12-14T10:00:00Z",
  risk: { studentsCount: 10, studentsAtRisk: [], avgCurrentPerformancePct: 80, avgCoveragePct: 50 },
  gradeReporting: { usesCortes: true, cortes: [] },
  content: { topics: 8, modules: 2 },
  gradingBacklog: { pending: 0 },
  teachers: [],
  ...over,
});

const courses = [{ id: "1", name: "A" }, { id: "2", name: "B" }, { id: "3", name: "C" }];

describe("globalOverviewUtils", () => {
  it("detecta cursos sin resumen guardado", () => {
    const sums = { 1: summary(), 2: { orgUnitId: 2, pending: true } };
    expect(pendingCourseIds(courses, sums)).toEqual(["2", "3"]);
    expect(Object.keys(withoutPending(sums))).toEqual(["1"]);
  });

  it("los KPIs ignoran los pendientes", () => {
    const k = globalKpis(courses, { 1: summary(), 2: { pending: true } });
    expect(k.courses).toBe(3);
    expect(k.loaded).toBe(1);
    expect(k.students).toBe(10);
  });

  it("toma el resumen más viejo y marca datos vencidos", () => {
    const sums = {
      1: summary({ generatedAt: "2026-12-14T10:00:00Z" }),
      2: summary({ generatedAt: "2026-12-13T08:00:00Z", stale: true }),
      3: { pending: true },
    };
    expect(oldestGeneratedAt(sums)).toBe("2026-12-13T08:00:00Z");
    expect(hasStale(sums)).toBe(true);
    expect(hasStale({ 1: summary() })).toBe(false);
  });

  it("ordena los cursos que piden atención por gravedad", () => {
    const sums = {
      1: summary({ gradingBacklog: { pending: 3 } }),
      2: summary({ gradeReporting: { usesCortes: true, cortes: [{ period: 1, status: "vencido_sin_reporte" }] } }),
      3: summary(),
    };
    const out = coursesNeedingAttention(courses, sums);
    expect(out.map((x) => x.course.id)).toEqual(["2", "1"]);
  });
});
