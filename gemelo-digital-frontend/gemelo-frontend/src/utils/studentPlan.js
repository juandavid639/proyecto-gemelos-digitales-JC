// Utilidades del plan del estudiante ("¿Qué necesito para aprobar?") y de
// "Mi semestre". Textos en español sencillo y tono de apoyo: sin jerga.
// El cálculo lo hace el backend (/gemelo/student/...); aquí solo se formatea.

import { PASS_PCT } from "./helpers";

const DAY_MS = 24 * 60 * 60 * 1000;

// Nota 0-10 con coma decimal ("7,2"), como se escribe en Colombia.
export function fmtGrade10Comma(pct) {
  if (pct === null || pct === undefined || Number.isNaN(Number(pct))) return "—";
  return (Number(pct) / 10).toFixed(1).replace(".", ",");
}

// Porcentaje entero o con un decimal, con coma ("35 %", "12,5 %").
export function fmtPctComma(pct) {
  if (pct === null || pct === undefined || Number.isNaN(Number(pct))) return "—";
  const n = Math.round(Number(pct) * 10) / 10;
  return `${Number.isInteger(n) ? n : n.toFixed(1).replace(".", ",")} %`;
}

// Fecha corta ("5 oct.") o "Sin fecha".
export function fmtDueShort(iso) {
  if (!iso) return "Sin fecha";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "Sin fecha";
  return d.toLocaleDateString("es-CO", { day: "numeric", month: "short" });
}

// "Hoy", "Mañana", "En 3 días", "Venció hace 2 días".
export function relativeDue(iso, now = new Date()) {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const startOf = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const days = Math.round((startOf(d) - startOf(now)) / DAY_MS);
  if (days === 0) return "Hoy";
  if (days === 1) return "Mañana";
  if (days > 1) return `En ${days} días`;
  if (days === -1) return "Venció ayer";
  return `Venció hace ${-days} días`;
}

/**
 * Titular del plan en lenguaje claro. Devuelve { tone, title, detail }:
 * tone ∈ ok | info | watch | critical | muted (para el color de la tarjeta).
 */
export function planHeadline(plan) {
  if (!plan) return { tone: "muted", title: "", detail: "" };
  const pass = fmtGrade10Comma(plan.passPct ?? PASS_PCT);
  const needed = fmtGrade10Comma(plan.neededForPassPct);
  const pending = fmtPctComma(plan.pendingWeightPct);
  const grade = plan.grade?.pct;
  const gradeLabel = plan.grade?.source === "final" ? "tu nota final" : "tu promedio";

  if (plan.completo && grade != null) {
    return grade >= (plan.passPct ?? PASS_PCT)
      ? { tone: "ok", title: `¡Aprobaste! Todo el curso ya está calificado y ${gradeLabel} es ${fmtGrade10Comma(grade)}.`, detail: "" }
      : {
          tone: "critical",
          title: `Todo el curso ya está calificado y ${gradeLabel} es ${fmtGrade10Comma(grade)}.`,
          detail: `No alcanza el ${pass} para aprobar. Habla con tu docente para conocer tus opciones.`,
        };
  }

  switch (plan.status) {
    case "aprobado_asegurado":
      return {
        tone: "ok",
        title: `¡Vas muy bien! Ya tienes asegurado el ${pass} para aprobar.`,
        detail: "Aunque falten actividades por calificar, con lo que llevas ya alcanzas la nota mínima. ¡Sigue así!",
      };
    case "alcanzable":
      return {
        tone: "info",
        title: `Para aprobar necesitas en promedio ${needed} en lo que falta (${pending} del curso).`,
        detail: "Está a tu alcance: organiza tus próximas entregas y apóyate en tu docente si lo necesitas.",
      };
    case "dificil":
      return {
        tone: "watch",
        title: `Para aprobar necesitas en promedio ${needed} en lo que falta (${pending} del curso).`,
        detail: "Es un reto, pero todavía es posible. Prioriza las actividades de mayor peso y busca apoyo de tu docente pronto.",
      };
    case "no_alcanzable":
      return {
        tone: "critical",
        title: `Con lo que falta (${pending} del curso) ya no alcanza el promedio para llegar a ${pass}.`,
        detail: "No te desanimes: habla con tu docente. Puede haber bonos, recuperaciones u otras opciones que este cálculo no conoce.",
      };
    default:
      return {
        tone: "muted",
        title: "Aún no hay suficiente información de este curso para calcular qué necesitas.",
        detail: "Cuando tus docentes publiquen actividades con nota, aquí verás tu plan.",
      };
  }
}

// Texto corto del plan para la lista de "Mi semestre".
export function planShortText(plan) {
  if (!plan) return "";
  if (plan.completo) return "Curso calificado por completo";
  switch (plan.status) {
    case "aprobado_asegurado": return "Aprobación asegurada";
    case "alcanzable":
    case "dificil":
      return `Necesitas ${fmtGrade10Comma(plan.neededForPassPct)} en lo que falta`;
    case "no_alcanzable": return "Habla con tu docente sobre tus opciones";
    default: return "Sin datos suficientes";
  }
}

const RISK_ORDER = { alto: 0, medio: 1, pending: 2, bajo: 3 };
const STATUS_ORDER = { no_alcanzable: 0, dificil: 1, alcanzable: 2, sin_datos: 3, aprobado_asegurado: 4 };

// Urgencia (igual que el backend): vencidas o riesgo alto primero, luego
// riesgo, estado del plan, más vencidas y entrega más próxima; errores al final.
export function sortCoursesByUrgency(courses) {
  const key = (c) => {
    if (c?.error) return [2, 0, 0, 0, ""];
    const overdue = Number(c?.overdueCount) || 0;
    const next = c?.upcoming?.[0]?.dueDate || "9999";
    return [
      overdue > 0 || c?.risk === "alto" ? 0 : 1,
      RISK_ORDER[c?.risk] ?? 2,
      STATUS_ORDER[c?.plan?.status] ?? 3,
      -overdue,
      String(next),
    ];
  };
  return [...(courses || [])].sort((a, b) => {
    const ka = key(a), kb = key(b);
    for (let i = 0; i < ka.length; i++) {
      if (ka[i] < kb[i]) return -1;
      if (ka[i] > kb[i]) return 1;
    }
    return 0;
  });
}

// Línea de tiempo combinada de próximas entregas de todos los cursos.
export function buildTimeline(courses) {
  const out = [];
  for (const c of courses || []) {
    if (c?.error) continue;
    for (const it of c?.upcoming || []) {
      if (!it?.dueDate) continue;
      out.push({ ...it, orgUnitId: c.orgUnitId, courseName: c.name || `Curso ${c.orgUnitId}` });
    }
  }
  return out.sort((a, b) => String(a.dueDate).localeCompare(String(b.dueDate)));
}

export const RISK_LABELS = {
  alto: "Necesita atención",
  medio: "En observación",
  bajo: "Vas bien",
  pending: "Sin datos",
};
