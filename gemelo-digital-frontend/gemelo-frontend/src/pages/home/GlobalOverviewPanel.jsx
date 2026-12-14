import React, { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { BarChart3, RefreshCw, ArrowRight, AlertTriangle, Database } from "lucide-react";
import { KpiCard, LoadProgress } from "../coordinator/parts";
import { selectStyle, linkButtonStyle } from "../coordinator/styles";
import { pickDefaultSemester, formatSemester, fmtRelative } from "../coordinator/coordinatorUtils";
import { AUTO_COMPUTE_MAX, readSnapshot, useGlobalOverview, writeSnapshot } from "./useGlobalOverview";
import { coursesNeedingAttention, globalKpis, hasStale, oldestGeneratedAt } from "./globalOverviewUtils";

const SEMESTER_PREF_KEY = "gemelo_home_overview_semester";

function readSemesterPref() {
  try { return localStorage.getItem(SEMESTER_PREF_KEY) || ""; } catch { return ""; }
}

function writeSemesterPref(id) {
  try { localStorage.setItem(SEMESTER_PREF_KEY, String(id)); } catch { /* sin almacenamiento */ }
}

const fmtPct = (v) => (v == null ? "—" : `${Math.round(v)}%`);
const fmtInt = (v) => (v == null ? "—" : Number(v).toLocaleString("es-CO"));

/**
 * Global de los cursos del profesor/coordinador en un semestre, en la página
 * principal. Usa el estado guardado en el servidor (sin esperar a Brightspace)
 * y solo calcula los cursos que aún no tienen resumen.
 */
export default function GlobalOverviewPanel({ semesters, userKey, isSuperAdmin, onSelectCourse }) {
  const navigate = useNavigate();
  const [prefId, setPrefId] = useState(() => readSemesterPref());

  // Si no hay preferencia (o ya no existe ese semestre) se toma el actual.
  const semesterId = useMemo(() => {
    if (!semesters?.length) return "";
    if (prefId && semesters.some((s) => String(s.id) === String(prefId))) return String(prefId);
    const def = pickDefaultSemester(semesters);
    return def ? String(def.id) : "";
  }, [semesters, prefId]);

  const ov = useGlobalOverview(semesterId, { autoCompute: !isSuperAdmin });
  const kpis = useMemo(() => globalKpis(ov.courses, ov.summaries), [ov.courses, ov.summaries]);
  const attention = useMemo(() => coursesNeedingAttention(ov.courses, ov.summaries), [ov.courses, ov.summaries]);
  const oldest = useMemo(() => oldestGeneratedAt(ov.summaries), [ov.summaries]);
  const stale = useMemo(() => hasStale(ov.summaries), [ov.summaries]);
  const busy = ov.progress.total > 0 && ov.progress.done < ov.progress.total;

  // Último global visto: se pinta mientras llega la respuesta del servidor.
  const snapshot = useMemo(() => (semesterId ? readSnapshot(userKey, semesterId) : null), [userKey, semesterId]);
  useEffect(() => {
    if (semesterId && !ov.loading && kpis.loaded > 0) writeSnapshot(userKey, semesterId, kpis);
  }, [userKey, semesterId, ov.loading, kpis]);

  const shown = ov.loading && snapshot ? snapshot.kpis : kpis;
  const semester = (semesters || []).find((s) => String(s.id) === String(semesterId));

  const onSemesterChange = (e) => {
    setPrefId(e.target.value);
    writeSemesterPref(e.target.value);
  };

  if (!semesters?.length) return null;

  return (
    <section className="home-panel" style={{ animationDelay: "0.04s" }} aria-busy={ov.loading || busy || undefined} aria-labelledby="global-overview-title">
      <div className="section-header-v2" style={{ flexWrap: "wrap" }}>
        <div className="section-header-icon-wrap">
          <BarChart3 size={22} strokeWidth={2.2} />
        </div>
        <div style={{ flex: 1, minWidth: 180 }}>
          <div className="section-header-title" id="global-overview-title">Resumen global de mis cursos</div>
          <div className="section-header-count">
            {ov.loading && !snapshot
              ? "Cargando…"
              : `${fmtInt(shown.courses)} curso${shown.courses !== 1 ? "s" : ""}${semester ? ` · ${formatSemester(semester.code) || semester.name}` : ""}`}
          </div>
        </div>
        <label htmlFor="global-overview-semester" style={{ fontSize: 11, fontWeight: 700, color: "var(--muted)" }}>Período</label>
        <select id="global-overview-semester" value={semesterId} onChange={onSemesterChange} style={selectStyle}>
          {semesters.map((s) => (
            <option key={s.id} value={String(s.id)}>{s.name || s.code}</option>
          ))}
        </select>
      </div>

      {ov.error ? (
        <div role="alert" style={{ fontSize: 13, color: "var(--critical)", padding: "8px 0" }}>{ov.error}</div>
      ) : !ov.loading && ov.courses.length === 0 ? (
        <div style={{ fontSize: 13, color: "var(--muted)", padding: "8px 0" }}>
          No tienes cursos como profesor o coordinador en este período.
        </div>
      ) : (
        <>
          <LoadProgress done={ov.progress.done} total={ov.progress.total} />
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))", gap: 12 }}>
            <KpiCard label="Cursos con datos" value={`${fmtInt(shown.loaded)}/${fmtInt(shown.courses)}`} hint={shown.failed ? `${shown.failed} con error` : undefined} />
            <KpiCard label="Estudiantes" value={fmtInt(shown.students)} />
            <KpiCard label="Desempeño promedio" value={fmtPct(shown.avgPct)} hint={shown.avgCoverage != null ? `Cobertura ${fmtPct(shown.avgCoverage)}` : undefined} />
            <KpiCard
              label="Nota final calculada"
              value={shown.finalAvgPct != null ? (shown.finalAvgPct / 10).toFixed(1) : "—"}
              hint={shown.finalCourses ? `${fmtInt(shown.finalWithGrade)} estudiantes · ${fmtInt(shown.finalReleased)} publicadas` : "Sin datos todavía"}
            />
            <KpiCard label="En riesgo" value={fmtInt(shown.atRiskUnique)} tone={shown.atRiskUnique > 0 ? "critical" : "ok"} hint="Estudiantes únicos" />
            <KpiCard label="Cortes publicados" value={fmtPct(shown.cortesPct)} tone={shown.cortesLate > 0 ? "watch" : undefined} hint={shown.cortesLate ? `${shown.cortesLate} vencido${shown.cortesLate !== 1 ? "s" : ""} sin reporte` : undefined} />
            <KpiCard label="Sin calificar" value={fmtInt(shown.backlog)} tone={shown.backlog > 0 ? "watch" : undefined} hint="Entregas pendientes" />
          </div>

          {attention.length > 0 && (
            <div style={{ marginTop: 18 }}>
              <div style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 11, fontWeight: 800, color: "var(--muted)", textTransform: "uppercase", letterSpacing: "0.08em", marginBottom: 8 }}>
                <AlertTriangle size={13} strokeWidth={2.4} /> Cursos que piden atención
              </div>
              <ul style={{ listStyle: "none", margin: 0, padding: 0, display: "flex", flexDirection: "column", gap: 6 }}>
                {attention.map(({ course, m }) => (
                  <li key={course.id}>
                    <button
                      type="button"
                      onClick={() => onSelectCourse?.(course.id)}
                      style={{
                        width: "100%", display: "flex", alignItems: "center", gap: 10, textAlign: "left",
                        padding: "9px 12px", borderRadius: 10, border: "1px solid var(--border)",
                        background: "var(--bg)", color: "var(--text)", cursor: "pointer", fontFamily: "var(--font)",
                      }}
                    >
                      <span style={{ flex: 1, minWidth: 0, fontSize: 13, fontWeight: 700, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                        {course.name || course.code || course.id}
                      </span>
                      {m.cortesLate > 0 && <span style={{ fontSize: 11, fontWeight: 800, color: "var(--critical)" }}>{m.cortesLate} corte{m.cortesLate !== 1 ? "s" : ""} vencido{m.cortesLate !== 1 ? "s" : ""}</span>}
                      {(m.atRiskCount || 0) > 0 && <span style={{ fontSize: 11, fontWeight: 800, color: "var(--watch)" }}>{m.atRiskCount} en riesgo</span>}
                      {(m.backlogPending || 0) > 0 && <span style={{ fontSize: 11, fontWeight: 700, color: "var(--muted)" }}>{m.backlogPending} sin calificar</span>}
                      <ArrowRight size={14} strokeWidth={2.4} style={{ color: "var(--muted)", flexShrink: 0 }} />
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          )}

          <div style={{ display: "flex", alignItems: "center", flexWrap: "wrap", gap: 10, marginTop: 16, fontSize: 11, color: "var(--muted)" }}>
            <span style={{ display: "inline-flex", alignItems: "center", gap: 5 }}>
              <Database size={12} strokeWidth={2.4} />
              {oldest ? `Datos guardados ${fmtRelative(oldest)}` : "Sin datos guardados todavía"}
              {stale && " · algunos cursos tienen datos de más de 12 h"}
            </span>
            {ov.pendingIds.length > 0 && !busy && (
              <button type="button" onClick={ov.computePending} style={linkButtonStyle}>
                Calcular {ov.pendingIds.length} curso{ov.pendingIds.length !== 1 ? "s" : ""} sin datos
                {ov.pendingIds.length > AUTO_COMPUTE_MAX ? " (puede tardar)" : ""}
              </button>
            )}
            <span style={{ flex: 1 }} />
            <button type="button" onClick={ov.refreshAll} disabled={busy || ov.loading || ov.courses.length === 0} style={{ ...linkButtonStyle, display: "inline-flex", alignItems: "center", gap: 5 }}>
              <RefreshCw size={12} strokeWidth={2.4} /> Actualizar datos
            </button>
            <button type="button" onClick={() => navigate("/coordinator")} style={{ ...linkButtonStyle, display: "inline-flex", alignItems: "center", gap: 5 }}>
              Abrir panel de coordinación <ArrowRight size={12} strokeWidth={2.4} />
            </button>
          </div>
        </>
      )}
    </section>
  );
}
