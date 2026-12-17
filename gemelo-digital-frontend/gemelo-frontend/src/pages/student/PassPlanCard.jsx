import React, { useEffect, useId, useState } from "react";
import { apiGet } from "../../utils/api";
import {
  fmtDueShort,
  fmtGrade10Comma,
  fmtPctComma,
  planHeadline,
  relativeDue,
} from "../../utils/studentPlan";

/**
 * PassPlanCard — "¿Qué necesito para aprobar?" del estudiante en un curso.
 *
 * Lee /gemelo/student/course/{orgUnitId}/plan (siempre los datos del usuario
 * de la sesión) y muestra: el titular en lenguaje claro, cómo va (promedio y
 * cuánto del curso ya está calificado), lo que falta ordenado por fecha y,
 * si aplica, la nota de que el cálculo es aproximado.
 */

const TONES = {
  ok: { bg: "var(--ok-bg)", fg: "var(--ok-fg)", border: "var(--ok)" },
  info: { bg: "var(--brand-light)", fg: "var(--text)", border: "var(--brand)" },
  watch: { bg: "var(--watch-bg)", fg: "var(--watch-fg)", border: "var(--watch)" },
  critical: { bg: "var(--critical-bg)", fg: "var(--critical-fg)", border: "var(--critical)" },
  muted: { bg: "var(--bg)", fg: "var(--muted)", border: "var(--border)" },
};

const VISIBLE_ITEMS = 6;

export default function PassPlanCard({ orgUnitId }) {
  const titleId = useId();
  const listId = useId();
  const [reloadKey, setReloadKey] = useState(0);
  // Resultado de la última petición, etiquetado con su clave: mientras la
  // clave actual no tenga resultado, el estado es "cargando" (sin setState
  // síncrono dentro del efecto).
  const requestKey = `${orgUnitId}:${reloadKey}`;
  const [result, setResult] = useState({ key: null, plan: null, error: false });
  const [expandedKey, setExpandedKey] = useState(null);

  useEffect(() => {
    if (!orgUnitId) return undefined;
    const controller = new AbortController();
    let alive = true;
    apiGet(`/gemelo/student/course/${orgUnitId}/plan`, { signal: controller.signal })
      .then((data) => {
        if (alive) setResult({ key: requestKey, plan: data, error: false });
      })
      .catch(() => {
        if (alive && !controller.signal.aborted) setResult({ key: requestKey, plan: null, error: true });
      });
    return () => { alive = false; controller.abort(); };
  }, [orgUnitId, requestKey]);

  const status = result.key !== requestKey ? "loading" : result.error ? "error" : "ok";
  const plan = status === "ok" ? result.plan : null;
  const showAll = expandedKey === requestKey;
  const setShowAll = (fn) => setExpandedKey(fn(showAll) ? requestKey : null);

  const head = planHeadline(plan);
  const tone = TONES[head.tone] || TONES.muted;
  const pending = Array.isArray(plan?.pendingItems) ? plan.pendingItems : [];
  const visible = showAll ? pending : pending.slice(0, VISIBLE_ITEMS);
  const approx = plan?.confiabilidad === "aproximada";

  return (
    <section
      aria-labelledby={titleId}
      className="kpi-card"
      style={{ borderRadius: "var(--radius-lg)", boxShadow: "var(--shadow)", border: "1px solid var(--border)", position: "relative", overflow: "hidden" }}
    >
      <div style={{ position: "absolute", top: 0, left: 0, right: 0, height: 3, background: "var(--brand)" }} />
      <div style={{ background: "var(--bg)", margin: "-20px -20px 14px", padding: "13px 16px 10px", borderBottom: "1px solid var(--border)" }}>
        <h2 id={titleId} style={{ fontSize: 13, fontWeight: 800, color: "var(--text)", margin: 0, textAlign: "center" }}>
          🎯 ¿Qué necesito para aprobar?
        </h2>
      </div>

      {status === "loading" && (
        <div role="status" style={{ textAlign: "center", color: "var(--muted)", fontSize: 12, padding: "24px 0" }}>
          Calculando tu plan…
        </div>
      )}

      {status === "error" && (
        <div role="alert" style={{ textAlign: "center", color: "var(--muted)", fontSize: 12, padding: "18px 10px" }}>
          No pudimos calcular tu plan en este momento.{" "}
          <button
            type="button"
            onClick={() => setReloadKey((k) => k + 1)}
            style={{ background: "none", border: "none", color: "var(--brand)", fontWeight: 700, cursor: "pointer", padding: 0, fontSize: 12 }}
          >
            Reintentar
          </button>
        </div>
      )}

      {status === "ok" && plan && (
        <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
          {/* Titular */}
          <div
            data-testid="plan-headline"
            style={{ background: tone.bg, border: `1px solid ${tone.border}`, borderRadius: 12, padding: "12px 14px" }}
          >
            <p style={{ margin: 0, fontSize: 15, fontWeight: 800, color: tone.fg === "var(--muted)" ? "var(--text)" : tone.fg, lineHeight: 1.4 }}>
              {head.title}
            </p>
            {head.detail && (
              <p style={{ margin: "6px 0 0", fontSize: 12.5, color: "var(--text)", lineHeight: 1.5 }}>{head.detail}</p>
            )}
          </div>

          {/* Cómo voy */}
          {plan.status !== "sin_datos" && (
            <dl style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(130px, 1fr))", gap: 10, margin: 0 }}>
              <Stat
                label={plan.grade?.source === "final" ? "Tu nota final" : "Tu promedio actual"}
                value={plan.grade?.pct != null ? `${fmtGrade10Comma(plan.grade.pct)} / 10` : "—"}
              />
              <Stat label="Ya calificado" value={fmtPctComma(plan.coveragePct)} sub="del curso" />
              {!plan.completo && (
                <Stat label="Por calificar" value={fmtPctComma(plan.pendingWeightPct)} sub="del curso" />
              )}
              {!plan.completo && plan.neededForWatchPct != null && plan.neededForWatchPct <= 100 && plan.neededForWatchPct > 0 && (
                <Stat
                  label={`Para llegar a ${fmtGrade10Comma(plan.watchPct)}`}
                  value={`${fmtGrade10Comma(plan.neededForWatchPct)} / 10`}
                  sub="promedio en lo que falta"
                />
              )}
            </dl>
          )}

          {/* Lo que falta */}
          {!plan.completo && pending.length > 0 && (
            <div>
              <h3 style={{ fontSize: 11, fontWeight: 800, color: "var(--muted)", textTransform: "uppercase", letterSpacing: "0.05em", margin: "0 0 6px" }}>
                Lo que falta ({pending.length})
              </h3>
              <ul id={listId} style={{ listStyle: "none", margin: 0, padding: 0, display: "flex", flexDirection: "column", gap: 4 }}>
                {visible.map((it) => (
                  <li
                    key={it.gradeObjectId ?? it.name}
                    style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap", padding: "7px 10px", borderRadius: 8, background: "var(--bg)", border: "1px solid var(--border)" }}
                  >
                    <span style={{ flex: "1 1 160px", minWidth: 0, fontSize: 12.5, fontWeight: 600, color: "var(--text)", overflowWrap: "anywhere" }}>
                      {it.name}
                    </span>
                    <span style={{ fontSize: 11, color: "var(--muted)", fontFamily: "var(--font-mono)" }}>
                      {fmtPctComma(it.weightPct)}
                    </span>
                    <span style={{ fontSize: 11, fontWeight: it.isOverdue ? 800 : 500, color: it.isOverdue ? "var(--critical-fg)" : "var(--muted)" }}>
                      {it.isOverdue
                        ? `Fecha vencida (${fmtDueShort(it.dueDate)}) · aún sin nota`
                        : it.dueDate
                          ? `${fmtDueShort(it.dueDate)} · ${relativeDue(it.dueDate)}`
                          : "Sin fecha"}
                    </span>
                  </li>
                ))}
              </ul>
              {pending.length > VISIBLE_ITEMS && (
                <button
                  type="button"
                  onClick={() => setShowAll((v) => !v)}
                  aria-expanded={showAll}
                  aria-controls={listId}
                  style={{ marginTop: 6, background: "none", border: "none", cursor: "pointer", fontSize: 12, fontWeight: 700, color: "var(--brand)", padding: 0 }}
                >
                  {showAll ? "Ver menos" : `Ver las ${pending.length}`}
                </button>
              )}
            </div>
          )}

          {/* Notas de honestidad */}
          {approx && plan.confiabilidadMotivo && (
            <p data-testid="plan-approx" style={{ margin: 0, fontSize: 11.5, color: "var(--muted)", lineHeight: 1.5, borderLeft: "3px solid var(--watch)", paddingLeft: 10 }}>
              <strong style={{ color: "var(--text)" }}>Cálculo aproximado. </strong>
              {plan.confiabilidadMotivo}
            </p>
          )}
          {plan.bonusItemsCount > 0 && !plan.completo && (
            <p style={{ margin: 0, fontSize: 11.5, color: "var(--muted)", lineHeight: 1.5 }}>
              Los bonos pueden subir tu nota y no se incluyen en este cálculo.
            </p>
          )}
          {plan.status !== "sin_datos" && !plan.completo && (
            <p style={{ margin: 0, fontSize: 10.5, color: "var(--muted)" }}>
              Se basa en las notas publicadas en Brightspace y el peso de cada actividad. La nota mínima para aprobar es {fmtGrade10Comma(plan.passPct)}.
            </p>
          )}
        </div>
      )}
    </section>
  );
}

function Stat({ label, value, sub }) {
  return (
    <div style={{ padding: "10px 12px", borderRadius: 10, background: "var(--bg)", border: "1px solid var(--border)" }}>
      <dt style={{ fontSize: 10, fontWeight: 800, color: "var(--muted)", textTransform: "uppercase", letterSpacing: "0.05em" }}>{label}</dt>
      <dd style={{ margin: "4px 0 0", fontSize: 17, fontWeight: 900, color: "var(--text)", fontFamily: "var(--font-mono)" }}>
        {value}
        {sub && <span style={{ display: "block", fontSize: 10, fontWeight: 600, color: "var(--muted)", fontFamily: "var(--font)" }}>{sub}</span>}
      </dd>
    </div>
  );
}
