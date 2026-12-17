import React, { useCallback, useEffect, useId, useMemo, useState } from "react";
import useDialogA11y from "../../hooks/useDialogA11y";
import { apiGet } from "../../utils/api";
import { colorForPct } from "../../utils/colors";
import { injectStyles } from "../../styles/global";
import {
  RISK_LABELS,
  buildTimeline,
  fmtDueShort,
  fmtGrade10Comma,
  fmtPctComma,
  planShortText,
  relativeDue,
  sortCoursesByUrgency,
} from "../../utils/studentPlan";

/**
 * MySemesterPanel — "Mi semestre": todos los cursos del periodo del
 * estudiante de la sesión a la vez (GET /gemelo/student/semester).
 *
 * - Cursos ordenados por urgencia (vencidas y riesgo primero).
 * - Línea de tiempo combinada de próximas entregas (14 días).
 * - Cada curso abre su detalle en el portal (onSelectCourse).
 *
 * Props:
 *   onClose:        cierra el panel
 *   onSelectCourse: (orgUnitId) => void, abre el detalle del curso
 */

const RISK_STYLE = {
  alto: { bg: "var(--critical-bg)", fg: "var(--critical-fg)" },
  medio: { bg: "var(--watch-bg)", fg: "var(--watch-fg)" },
  bajo: { bg: "var(--ok-bg)", fg: "var(--ok-fg)" },
  pending: { bg: "var(--pending-bg)", fg: "var(--muted)" },
};

export default function MySemesterPanel({ onClose, onSelectCourse }) {
  useEffect(() => { injectStyles(); }, []);
  const dialogRef = useDialogA11y({ open: true, onClose });
  const titleId = useId();
  const timelineTitleId = useId();
  const coursesTitleId = useId();

  // Cada petición tiene un número; el resultado guarda el número al que
  // responde. Si no coinciden, se está cargando ("Actualizar" pide refresh).
  const [request, setRequest] = useState({ n: 0, refresh: false });
  const [result, setResult] = useState({ n: -1, data: null, error: false });
  const load = useCallback((refresh) => setRequest((r) => ({ n: r.n + 1, refresh })), []);

  useEffect(() => {
    const controller = new AbortController();
    let alive = true;
    apiGet(`/gemelo/student/semester${request.refresh ? "?refresh=true" : ""}`, { signal: controller.signal })
      .then((res) => {
        if (alive) setResult({ n: request.n, data: res, error: false });
      })
      .catch(() => {
        if (alive && !controller.signal.aborted) setResult({ n: request.n, data: null, error: true });
      });
    return () => { alive = false; controller.abort(); };
  }, [request]);

  const status = result.n !== request.n ? "loading" : result.error ? "error" : "ok";
  const data = status === "ok" ? result.data : null;

  const courses = useMemo(() => sortCoursesByUrgency(data?.courses || []), [data]);
  const timeline = useMemo(() => buildTimeline(courses), [courses]);
  const overdueCourses = courses.filter((c) => !c.error && Number(c.overdueCount) > 0).length;
  const riskCourses = courses.filter((c) => !c.error && c.risk === "alto").length;

  return (
    <div
      ref={dialogRef}
      role="dialog"
      aria-modal="true"
      aria-labelledby={titleId}
      tabIndex={-1}
      style={{ position: "fixed", inset: 0, zIndex: 300, background: "var(--bg)", overflow: "auto", fontFamily: "var(--font)", outline: "none" }}
    >
      <header style={{
        position: "sticky", top: 0, zIndex: 10,
        background: "color-mix(in srgb, var(--card) 90%, transparent)", backdropFilter: "blur(16px) saturate(180%)",
        borderBottom: "1px solid var(--border)",
        display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8,
        padding: "0 16px", minHeight: 56,
      }}>
        <h1 id={titleId} style={{ fontSize: 16, fontWeight: 900, color: "var(--text)", margin: 0 }}>📚 Mi semestre</h1>
        <div style={{ display: "flex", gap: 8 }}>
          <button
            type="button"
            onClick={() => load(true)}
            disabled={status === "loading"}
            style={{ padding: "7px 12px", borderRadius: 8, border: "1px solid var(--border)", background: "var(--card)", color: "var(--text)", fontSize: 12, fontWeight: 700, cursor: status === "loading" ? "wait" : "pointer" }}
          >
            Actualizar
          </button>
          <button
            type="button"
            onClick={onClose}
            style={{ padding: "7px 12px", borderRadius: 8, border: "none", background: "var(--brand)", color: "var(--on-brand)", fontSize: 12, fontWeight: 700, cursor: "pointer" }}
          >
            ✕ Cerrar
          </button>
        </div>
      </header>

      <main style={{ padding: "16px", maxWidth: 960, margin: "0 auto", boxSizing: "border-box" }}>
        {status === "loading" && (
          <div role="status" style={{ textAlign: "center", color: "var(--muted)", fontSize: 13, padding: "48px 0" }}>
            Revisando todos tus cursos…
          </div>
        )}

        {status === "error" && (
          <div role="alert" style={{ textAlign: "center", color: "var(--muted)", fontSize: 13, padding: "40px 12px" }}>
            No pudimos cargar tu semestre.{" "}
            <button type="button" onClick={() => load(true)} style={{ background: "none", border: "none", color: "var(--brand)", fontWeight: 700, cursor: "pointer", padding: 0, fontSize: 13 }}>
              Reintentar
            </button>
          </div>
        )}

        {status === "ok" && (
          <>
            <p style={{ fontSize: 13, color: "var(--muted)", margin: "0 0 16px", lineHeight: 1.5 }}>
              {courses.length === 0
                ? "No encontramos cursos activos de este periodo en los que estés como estudiante."
                : summaryText(courses.length, overdueCourses, riskCourses)}
            </p>

            {courses.length > 0 && (
              <section aria-labelledby={timelineTitleId} style={{ marginBottom: 20 }}>
                <h2 id={timelineTitleId} style={sectionTitle}>Próximas entregas (14 días)</h2>
                {timeline.length === 0 ? (
                  <p style={{ fontSize: 12.5, color: "var(--muted)", margin: 0 }}>
                    No tienes entregas con fecha en los próximos 14 días.
                  </p>
                ) : (
                  <ol style={{ listStyle: "none", margin: 0, padding: 0, display: "flex", flexDirection: "column", gap: 6 }}>
                    {timeline.map((it) => (
                      <li
                        key={`${it.orgUnitId}-${it.gradeObjectId ?? it.name}`}
                        style={{ display: "flex", gap: 10, alignItems: "flex-start", padding: "8px 12px", borderRadius: 10, background: "var(--card)", border: "1px solid var(--border)" }}
                      >
                        <div style={{ flexShrink: 0, minWidth: 64, textAlign: "center" }}>
                          <div style={{ fontSize: 12, fontWeight: 800, color: "var(--text)" }}>{fmtDueShort(it.dueDate)}</div>
                          <div style={{ fontSize: 10, color: "var(--muted)" }}>{relativeDue(it.dueDate)}</div>
                        </div>
                        <div style={{ minWidth: 0, flex: 1 }}>
                          <div style={{ fontSize: 13, fontWeight: 700, color: "var(--text)", overflowWrap: "anywhere" }}>{it.name}</div>
                          <div style={{ fontSize: 11, color: "var(--muted)", overflowWrap: "anywhere" }}>
                            {it.courseName}{it.weightPct != null ? ` · ${fmtPctComma(it.weightPct)} del curso` : ""}
                          </div>
                        </div>
                      </li>
                    ))}
                  </ol>
                )}
              </section>
            )}

            {courses.length > 0 && (
              <section aria-labelledby={coursesTitleId}>
                <h2 id={coursesTitleId} style={sectionTitle}>Mis cursos (lo más urgente primero)</h2>
                <ul style={{ listStyle: "none", margin: 0, padding: 0, display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(min(100%, 280px), 1fr))", gap: 10 }}>
                  {courses.map((c) => (
                    <li key={c.orgUnitId}>
                      <CourseCard course={c} onSelect={onSelectCourse} />
                    </li>
                  ))}
                </ul>
              </section>
            )}

            <p style={{ fontSize: 10.5, color: "var(--muted)", marginTop: 18, lineHeight: 1.5 }}>
              La nota es la calificación final de Brightspace cuando ya está publicada; si no, el promedio de lo calificado.
              Las entregas con fecha vencida pueden estar entregadas y esperando nota.
            </p>
          </>
        )}
      </main>
    </div>
  );
}

function summaryText(total, overdue, risk) {
  const parts = [`${total} curso${total !== 1 ? "s" : ""} este periodo`];
  if (overdue > 0) parts.push(`${overdue} con entregas vencidas sin nota`);
  if (risk > 0) parts.push(`${risk} que necesita${risk !== 1 ? "n" : ""} atención`);
  if (overdue === 0 && risk === 0) parts.push("sin alertas por ahora 🎉");
  return parts.join(" · ");
}

const sectionTitle = {
  fontSize: 11, fontWeight: 800, color: "var(--muted)", textTransform: "uppercase",
  letterSpacing: "0.06em", margin: "0 0 8px",
};

function CourseCard({ course: c, onSelect }) {
  const risk = RISK_STYLE[c.risk] || RISK_STYLE.pending;
  const gradePct = c.grade?.pct;
  return (
    <article style={{ height: "100%", boxSizing: "border-box", display: "flex", flexDirection: "column", gap: 8, padding: "12px 14px", borderRadius: 12, background: "var(--card)", border: "1px solid var(--border)", boxShadow: "var(--shadow)" }}>
      <h3 style={{ fontSize: 14, fontWeight: 800, color: "var(--text)", margin: 0, lineHeight: 1.3, overflowWrap: "anywhere" }}>
        {c.name || `Curso ${c.orgUnitId}`}
      </h3>

      {c.error ? (
        <p style={{ fontSize: 12, color: "var(--muted)", margin: 0 }}>No pudimos leer este curso ahora. Intenta actualizar más tarde.</p>
      ) : (
        <>
          <div style={{ display: "flex", alignItems: "baseline", justifyContent: "space-between", gap: 8, flexWrap: "wrap" }}>
            <div>
              <span style={{ fontSize: 22, fontWeight: 900, fontFamily: "var(--font-mono)", color: gradePct != null ? colorForPct(gradePct, c.thresholds) : "var(--muted)" }}>
                {fmtGrade10Comma(gradePct)}
              </span>
              <span style={{ fontSize: 11, color: "var(--muted)", marginLeft: 4 }}>
                {gradePct == null ? "sin notas aún" : c.grade?.source === "final" ? "/10 · nota final" : "/10 · promedio actual"}
              </span>
            </div>
            <span style={{ fontSize: 10.5, fontWeight: 800, padding: "3px 9px", borderRadius: 99, background: risk.bg, color: risk.fg }}>
              {RISK_LABELS[c.risk] || RISK_LABELS.pending}
            </span>
          </div>
          <div style={{ fontSize: 12, color: "var(--muted)", display: "flex", gap: 10, flexWrap: "wrap" }}>
            <span>Calificado: {fmtPctComma(c.coveragePct)}</span>
            {Number(c.overdueCount) > 0 && (
              <span style={{ color: "var(--critical-fg)", fontWeight: 700 }}>
                {c.overdueCount} vencida{c.overdueCount !== 1 ? "s" : ""} sin nota
              </span>
            )}
            {c.upcoming?.length > 0 && (
              <span>Próxima: {fmtDueShort(c.upcoming[0].dueDate)}</span>
            )}
          </div>
          {c.plan && (
            <div style={{ fontSize: 12.5, fontWeight: 700, color: "var(--text)" }}>
              {planShortText(c.plan)}
              {c.plan.confiabilidad === "aproximada" && c.plan.status !== "sin_datos" && !c.plan.completo && (
                <span style={{ fontWeight: 500, color: "var(--muted)" }}> (aproximado)</span>
              )}
            </div>
          )}
        </>
      )}

      <button
        type="button"
        onClick={() => onSelect?.(c.orgUnitId)}
        aria-label={`Ver detalle de ${c.name || `curso ${c.orgUnitId}`}`}
        style={{ marginTop: "auto", alignSelf: "flex-start", padding: "7px 12px", borderRadius: 8, border: "1px solid var(--brand)", background: "var(--brand-light)", color: "var(--brand)", fontSize: 12, fontWeight: 700, cursor: "pointer" }}
      >
        Ver detalle →
      </button>
    </article>
  );
}
