import { computeKpis, courseMetrics } from "../coordinator/coordinatorUtils";

/** Ids de los cursos que aún no tienen resumen guardado en el servidor. */
export function pendingCourseIds(courses, summaries) {
  return (courses || [])
    .map((c) => String(c.id))
    .filter((id) => {
      const s = summaries?.[id];
      return s === undefined || s?.pending === true;
    });
}

/** Quita los marcadores {pending} para que las métricas los traten como "cargando". */
export function withoutPending(summaries) {
  const out = {};
  for (const [id, s] of Object.entries(summaries || {})) {
    if (s && !s.pending) out[id] = s;
  }
  return out;
}

/** Fecha del resumen más viejo entre los cargados (lo que "tiene de antigüedad" el global). */
export function oldestGeneratedAt(summaries) {
  let oldest = null;
  for (const s of Object.values(summaries || {})) {
    const iso = s && !s.pending && !s.error ? s.generatedAt : null;
    if (!iso) continue;
    if (!oldest || new Date(iso) < new Date(oldest)) oldest = iso;
  }
  return oldest;
}

export function hasStale(summaries) {
  return Object.values(summaries || {}).some((s) => s?.stale === true);
}

/**
 * Cursos que piden atención: cortes vencidos sin reporte, estudiantes en
 * riesgo o entregas sin calificar. Ordenados por gravedad.
 */
export function coursesNeedingAttention(courses, summaries, limit = 5) {
  return (courses || [])
    .map((c) => ({ course: c, m: courseMetrics(summaries?.[String(c.id)]) }))
    .filter(({ m }) => m.state === "ok" && (m.cortesLate > 0 || (m.atRiskCount || 0) > 0 || (m.backlogPending || 0) > 0))
    .sort((a, b) =>
      (b.m.cortesLate - a.m.cortesLate)
      || ((b.m.atRiskPct || 0) - (a.m.atRiskPct || 0))
      || ((b.m.backlogPending || 0) - (a.m.backlogPending || 0)))
    .slice(0, limit);
}

/** KPIs del global (mismo cálculo que el Panel Coordinador). */
export function globalKpis(courses, summaries) {
  return computeKpis(courses, withoutPending(summaries));
}
