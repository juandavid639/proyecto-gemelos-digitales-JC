/** Utilidades del Tablero institucional (agregados sin datos individuales). */

export function fmtPct(v) {
  return v == null || Number.isNaN(Number(v)) ? "—" : `${Number(v).toFixed(1).replace(/\.0$/, "")}%`;
}

export function fmtNum(v) {
  return v == null ? "—" : Number(v).toLocaleString("es-CO");
}

/** Columnas ordenables de la tabla por área/categoría: valor numérico o texto. */
export const SORT_ACCESSORS = {
  key: (g) => String(g.key || ""),
  courses: (g) => g.courses ?? 0,
  coursesWithData: (g) => g.coursesWithData ?? 0,
  students: (g) => g.students ?? 0,
  avgFinalPct: (g) => g.avgFinalPct,
  atRiskPct: (g) => g.atRiskPct,
  publishedPct: (g) => g.cortes?.publishedPct,
  overduePct: (g) => g.cortes?.overduePct,
  backlog: (g) => g.gradingBacklog?.pending ?? 0,
  withoutFinalGrade: (g) => g.withoutFinalGrade ?? 0,
};

/** Ordena grupos; los valores vacíos (null) siempre van al final. */
export function sortGroups(groups, sortKey = "courses", dir = "desc") {
  const get = SORT_ACCESSORS[sortKey] || SORT_ACCESSORS.courses;
  const sign = dir === "asc" ? 1 : -1;
  return [...(Array.isArray(groups) ? groups : [])].sort((a, b) => {
    const va = get(a);
    const vb = get(b);
    if (va == null && vb == null) return String(a.key).localeCompare(String(b.key), "es");
    if (va == null) return 1;
    if (vb == null) return -1;
    if (typeof va === "string" || typeof vb === "string") {
      return sign * String(va).localeCompare(String(vb), "es", { sensitivity: "base" });
    }
    if (va !== vb) return sign * (va - vb);
    return String(a.key).localeCompare(String(b.key), "es");
  });
}

/** Ancho (0-100) de cada tramo de la distribución de nota final. */
export function distributionShares(dist) {
  const c = Number(dist?.critico) || 0;
  const o = Number(dist?.observacion) || 0;
  const s = Number(dist?.solido) || 0;
  const total = c + o + s;
  if (!total) return null;
  return {
    critico: (c * 100) / total,
    observacion: (o * 100) / total,
    solido: (s * 100) / total,
    total,
  };
}

export const CSV_HEADERS = [
  "Agrupación", "Clave", "Cursos", "Con datos", "Sin datos guardados", "Estudiantes",
  "Con nota final", "Promedio nota final (%)", "Crítico", "Observación", "Sólido",
  "En riesgo", "En riesgo (%)", "Cortes", "Cortes publicados (%)", "Cortes vencidos sin reporte (%)",
  "Entregas por calificar", "Entregas atrasadas", "Cursos con entregas por calificar",
  "Cursos sin nota final configurada", "Dato más antiguo", "Dato más reciente",
];

function csvRow(kind, key, g) {
  return [
    kind, key, g.courses, g.coursesWithData, g.pending, g.students,
    g.studentsWithGrade, g.avgFinalPct ?? "", g.distribution?.critico ?? 0,
    g.distribution?.observacion ?? 0, g.distribution?.solido ?? 0,
    g.atRisk, g.atRiskPct ?? "", g.cortes?.total ?? 0, g.cortes?.publishedPct ?? "",
    g.cortes?.overduePct ?? "", g.gradingBacklog?.pending ?? 0, g.gradingBacklog?.stale ?? 0,
    g.gradingBacklog?.coursesWithPending ?? 0, g.withoutFinalGrade ?? 0,
    g.freshness?.oldest || "", g.freshness?.newest || "",
  ];
}

/** Filas del CSV del agregado: total, luego por área y por categoría. */
export function aggregateCsvRows(data) {
  if (!data?.total) return [];
  return [
    csvRow("Total", "Total", data.total),
    ...(data.byArea || []).map((g) => csvRow("Área", g.key, g)),
    ...(data.byCategory || []).map((g) => csvRow("Categoría", g.key, g)),
  ];
}
