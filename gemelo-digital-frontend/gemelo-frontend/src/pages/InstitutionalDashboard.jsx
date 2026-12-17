import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { ArrowLeft, Download, Info, Landmark, AlertTriangle } from "lucide-react";
import { useAuth } from "../context/useAuth";
import { apiGet } from "../utils/api";
import { downloadCsv } from "../utils/export";
import CesaLoader from "../components/ui/CesaLoader";
import { pickDefaultSemester, fmtRelative, formatSemester } from "./coordinator/coordinatorUtils";
import { selectStyle, thStyle, tdStyle } from "./coordinator/styles";
import {
  fmtPct, fmtNum, sortGroups, distributionShares, aggregateCsvRows, CSV_HEADERS,
} from "./institutional/institutionalUtils";

/* ────────────────────────────────────────────────────────────────────────────
   Tablero institucional — agregados por área y categoría del semestre.
   Fuente: GET /gemelo/institutional/overview (solo datos guardados; nunca
   Brightspace). Sin nombres de estudiantes ni de profesores.
   ──────────────────────────────────────────────────────────────────────────── */

const card = {
  background: "var(--card)", border: "1px solid var(--border)",
  borderRadius: 14, padding: 18, minWidth: 0,
};

function Kpi({ label, value, hint, tone }) {
  const color = tone ? `var(--${tone})` : "var(--text)";
  return (
    <div style={{ ...card, flex: "1 1 160px", padding: "14px 16px" }}>
      <div style={{ fontSize: 10.5, fontWeight: 800, color: "var(--muted)", textTransform: "uppercase", letterSpacing: "0.07em" }}>
        {label}
      </div>
      <div style={{ fontSize: 26, fontWeight: 900, color, letterSpacing: "-0.03em", lineHeight: 1.15, marginTop: 6 }}>
        {value}
      </div>
      {hint ? <div style={{ fontSize: 11, color: "var(--muted)", marginTop: 4 }}>{hint}</div> : null}
    </div>
  );
}

/** Barra horizontal simple (0-100) con tokens del tema. */
function Bar({ pct, tone = "brand", label }) {
  const w = pct == null ? 0 : Math.max(0, Math.min(100, Number(pct)));
  return (
    <div style={{ display: "flex", alignItems: "center", gap: 8, minWidth: 110 }}>
      <div
        role="img"
        aria-label={label ? `${label}: ${fmtPct(pct)}` : fmtPct(pct)}
        style={{ flex: 1, height: 8, borderRadius: 99, background: "var(--border)", overflow: "hidden" }}
      >
        <div style={{ width: `${w}%`, height: "100%", borderRadius: 99, background: `var(--${tone})` }} />
      </div>
      <span style={{ fontSize: 12, fontWeight: 700, color: "var(--text)", minWidth: 44, textAlign: "right" }}>{fmtPct(pct)}</span>
    </div>
  );
}

function DistributionBar({ dist }) {
  const shares = distributionShares(dist);
  if (!shares) return <span style={{ color: "var(--muted)", fontSize: 12 }}>Sin notas finales</span>;
  const parts = [
    { k: "critico", label: "Crítico", tone: "critical" },
    { k: "observacion", label: "Observación", tone: "watch" },
    { k: "solido", label: "Sólido", tone: "ok" },
  ];
  return (
    <div>
      <div
        role="img"
        aria-label={parts.map((p) => `${p.label} ${dist[p.k] || 0}`).join(", ")}
        style={{ display: "flex", height: 12, borderRadius: 99, overflow: "hidden", background: "var(--border)" }}
      >
        {parts.map((p) => (shares[p.k] > 0 ? (
          <div key={p.k} style={{ width: `${shares[p.k]}%`, background: `var(--${p.tone})` }} />
        ) : null))}
      </div>
      <div style={{ display: "flex", gap: 14, flexWrap: "wrap", marginTop: 8, fontSize: 11.5, color: "var(--muted)" }}>
        {parts.map((p) => (
          <span key={p.k} style={{ display: "inline-flex", alignItems: "center", gap: 5 }}>
            <span aria-hidden="true" style={{ width: 9, height: 9, borderRadius: 3, background: `var(--${p.tone})` }} />
            {p.label}: <strong style={{ color: "var(--text)" }}>{fmtNum(dist[p.k] || 0)}</strong>
          </span>
        ))}
      </div>
    </div>
  );
}

const COLUMNS = [
  { key: "key", label: "Clave", numeric: false },
  { key: "courses", label: "Cursos" },
  { key: "coursesWithData", label: "Con datos" },
  { key: "students", label: "Estudiantes" },
  { key: "avgFinalPct", label: "Nota final prom." },
  { key: "atRiskPct", label: "En riesgo" },
  { key: "publishedPct", label: "Cortes publicados" },
  { key: "overduePct", label: "Cortes vencidos" },
  { key: "backlog", label: "Por calificar" },
  { key: "withoutFinalGrade", label: "Sin nota final" },
];

function GroupTable({ title, groups, firstLabel, id }) {
  const [sort, setSort] = useState({ key: "courses", dir: "desc" });
  const rows = useMemo(() => sortGroups(groups, sort.key, sort.dir), [groups, sort]);
  const toggle = (key) => setSort((s) => (s.key === key
    ? { key, dir: s.dir === "asc" ? "desc" : "asc" }
    : { key, dir: key === "key" ? "asc" : "desc" }));

  return (
    <section style={{ ...card, marginBottom: 20, padding: 0 }} aria-labelledby={id}>
      <div id={id} style={{ padding: "14px 18px", fontSize: 14, fontWeight: 800, color: "var(--text)", borderBottom: "1px solid var(--border)" }}>
        {title}
      </div>
      {rows.length === 0 ? (
        <div style={{ padding: 18, fontSize: 13, color: "var(--muted)" }}>Sin cursos en este período.</div>
      ) : (
        <div style={{ overflowX: "auto" }}>
          <table style={{ width: "100%", borderCollapse: "collapse" }}>
            <thead>
              <tr>
                {COLUMNS.map((c) => {
                  const active = sort.key === c.key;
                  return (
                    <th
                      key={c.key}
                      scope="col"
                      style={thStyle}
                      aria-sort={active ? (sort.dir === "asc" ? "ascending" : "descending") : "none"}
                    >
                      <button
                        type="button"
                        onClick={() => toggle(c.key)}
                        style={{
                          background: "none", border: "none", padding: 0, cursor: "pointer",
                          font: "inherit", color: active ? "var(--text)" : "inherit",
                          textTransform: "inherit", letterSpacing: "inherit",
                        }}
                      >
                        {c.key === "key" ? firstLabel : c.label}{active ? (sort.dir === "asc" ? " ▲" : " ▼") : ""}
                      </button>
                    </th>
                  );
                })}
              </tr>
            </thead>
            <tbody>
              {rows.map((g) => (
                <tr key={g.key} style={{ borderTop: "1px solid var(--border)" }}>
                  <th scope="row" style={{ ...tdStyle, fontWeight: 800, textAlign: "left" }}>{g.key}</th>
                  <td style={tdStyle}>{fmtNum(g.courses)}</td>
                  <td style={tdStyle}>
                    {fmtNum(g.coursesWithData)}
                    {g.pending > 0 ? <span style={{ color: "var(--muted)" }}> ({g.pending} sin datos)</span> : null}
                  </td>
                  <td style={tdStyle}>{fmtNum(g.students)}</td>
                  <td style={tdStyle}>{fmtPct(g.avgFinalPct)}</td>
                  <td style={tdStyle}><Bar pct={g.atRiskPct} tone="critical" label="En riesgo" /></td>
                  <td style={tdStyle}><Bar pct={g.cortes?.publishedPct} tone="ok" label="Cortes publicados" /></td>
                  <td style={tdStyle}><Bar pct={g.cortes?.overduePct} tone="watch" label="Cortes vencidos sin reporte" /></td>
                  <td style={tdStyle}>{fmtNum(g.gradingBacklog?.pending ?? 0)}</td>
                  <td style={tdStyle}>{fmtNum(g.withoutFinalGrade ?? 0)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

export default function InstitutionalDashboard() {
  const navigate = useNavigate();
  const { isSuperAdmin, isProgramDirector } = useAuth();
  const [semesters, setSemesters] = useState([]);
  const [semesterId, setSemesterId] = useState("");
  const [semLoading, setSemLoading] = useState(true);
  const [data, setData] = useState(null);
  const [state, setState] = useState({ status: "idle" }); // idle | loading | ok | error

  // Contador de solicitudes: si el usuario cambia de período antes de que
  // llegue la respuesta anterior, esa respuesta se descarta.
  const reqRef = useRef(0);
  const loadOverview = useCallback((id) => {
    setSemesterId(String(id || ""));
    if (!id) return;
    const n = ++reqRef.current;
    setState({ status: "loading" });
    apiGet(`/gemelo/institutional/overview?semesterId=${encodeURIComponent(id)}`)
      .then((d) => {
        if (reqRef.current !== n) return;
        setData(d);
        setState({ status: "ok" });
      })
      .catch((e) => {
        if (reqRef.current !== n) return;
        setData(null);
        setState({ status: "error", message: e?.body?.detail || "No se pudo cargar el tablero institucional." });
      });
  }, []);

  useEffect(() => {
    let alive = true;
    apiGet("/gemelo/institutional/semesters")
      .then((d) => {
        if (!alive) return;
        const items = Array.isArray(d?.items) ? d.items : [];
        setSemesters(items);
        const def = pickDefaultSemester(items);
        if (def) loadOverview(def.id);
      })
      .catch(() => { if (alive) setSemesters([]); })
      .finally(() => { if (alive) setSemLoading(false); });
    return () => { alive = false; };
  }, [loadOverview]);

  const exportCsv = useCallback(() => {
    if (!data) return;
    const code = data.semester?.code || semesterId;
    downloadCsv(`tablero_institucional_${code}.csv`, CSV_HEADERS, aggregateCsvRows(data));
  }, [data, semesterId]);

  const t = data?.total;
  const scope = data?.scope;
  const scopeText = scope
    ? [
      scope.areas?.length ? `Áreas: ${scope.areas.join(", ")}` : null,
      scope.categories?.length ? `Categorías: ${scope.categories.join(", ")}` : null,
    ].filter(Boolean).join(" · ")
    : null;

  return (
    <div style={{ minHeight: "100vh", background: "var(--bg)", fontFamily: "var(--font)" }}>
      <header style={{
        position: "sticky", top: 0, zIndex: 20,
        background: "var(--card)", borderBottom: "1px solid var(--border)",
        padding: "0 24px", minHeight: 56, flexWrap: "wrap",
        display: "flex", alignItems: "center", gap: 14,
      }}>
        <button
          type="button"
          onClick={() => navigate("/")}
          aria-label="Volver al inicio"
          style={{
            display: "inline-flex", alignItems: "center", gap: 6,
            padding: "7px 12px", borderRadius: 10,
            border: "1px solid var(--border)", background: "none",
            color: "var(--muted)", fontSize: 12, fontWeight: 700,
            cursor: "pointer", fontFamily: "var(--font)",
          }}
        >
          <ArrowLeft size={14} strokeWidth={2.4} /> Inicio
        </button>
        <div style={{ display: "flex", alignItems: "center", gap: 9 }}>
          <span aria-hidden="true" style={{
            display: "inline-flex", alignItems: "center", justifyContent: "center",
            width: 30, height: 30, borderRadius: 9, background: "var(--brand)", color: "var(--on-brand)",
          }}>
            <Landmark size={16} strokeWidth={2.4} />
          </span>
          <div>
            <h1 style={{ fontSize: 14, fontWeight: 900, color: "var(--text)", letterSpacing: "-0.02em", lineHeight: 1.15, margin: 0 }}>
              Tablero institucional
            </h1>
            <div style={{ fontSize: 10.5, color: "var(--muted)", fontWeight: 600 }}>
              Agregados por área y categoría · sin datos individuales
            </div>
          </div>
        </div>
        <div style={{ marginLeft: "auto", display: "flex", alignItems: "center", gap: 8 }}>
          <label htmlFor="inst-semester" style={{ fontSize: 11, fontWeight: 700, color: "var(--muted)" }}>Período</label>
          <select
            id="inst-semester"
            value={semesterId}
            onChange={(e) => loadOverview(e.target.value)}
            disabled={semLoading || semesters.length === 0}
            style={selectStyle}
          >
            {semesters.length === 0 && <option value="">{semLoading ? "Cargando…" : "Sin períodos guardados"}</option>}
            {semesters.map((s) => (
              <option key={s.id} value={String(s.id)}>{formatSemester(s.code) || s.name || s.id} · {s.name}</option>
            ))}
          </select>
          <button
            type="button"
            className="btn"
            onClick={exportCsv}
            disabled={!data}
            style={{ display: "inline-flex", alignItems: "center", gap: 6, padding: "7px 12px", fontSize: 12 }}
          >
            <Download size={13} strokeWidth={2.4} /> Exportar CSV
          </button>
        </div>
      </header>

      <main id="main-content" tabIndex={-1} style={{ maxWidth: 1240, margin: "0 auto", padding: "24px 16px 60px" }}>
        <div role="note" style={{
          display: "flex", gap: 10, alignItems: "flex-start",
          padding: "12px 16px", marginBottom: 18, borderRadius: 12,
          background: "var(--info-bg)", border: "1px solid var(--info-border)", color: "var(--text)",
          fontSize: 13, lineHeight: 1.5,
        }}>
          <Info size={16} strokeWidth={2.4} style={{ color: "var(--info-fg)", flexShrink: 0, marginTop: 2 }} />
          <div>
            <strong>Datos guardados; se actualizan cuando coordinación consulta el período.</strong>{" "}
            Este tablero no consulta Brightspace ni muestra estudiantes o profesores individuales.
            {t?.freshness?.newest ? (
              <> Dato más reciente: {fmtRelative(t.freshness.newest)}; más antiguo: {fmtRelative(t.freshness.oldest)}.</>
            ) : null}
            {scopeText && !isSuperAdmin ? (
              <div style={{ marginTop: 4 }}>
                {isProgramDirector ? "Tu alcance" : "Alcance"}: {scopeText}
              </div>
            ) : null}
          </div>
        </div>

        {semLoading ? (
          <CesaLoader subtitle="Cargando períodos" />
        ) : semesters.length === 0 ? (
          <div style={{ ...card, color: "var(--muted)", fontSize: 13 }}>
            Aún no hay períodos con datos guardados. Se guardan cuando el administrador consulta un período en el panel de coordinación.
          </div>
        ) : state.status === "loading" && !data ? (
          <CesaLoader subtitle="Calculando agregados" />
        ) : state.status === "error" ? (
          <div role="alert" style={{
            display: "flex", gap: 10, alignItems: "flex-start",
            background: "var(--critical-bg)", color: "var(--critical-fg)",
            border: "1px solid var(--critical-border)", borderRadius: 12,
            padding: "14px 18px", fontSize: 13, fontWeight: 600,
          }}>
            <AlertTriangle size={17} strokeWidth={2.2} style={{ flexShrink: 0, marginTop: 1 }} />
            {state.message}
          </div>
        ) : t ? (
          <div aria-busy={state.status === "loading" || undefined}>
            <div style={{ display: "flex", flexWrap: "wrap", gap: 12, marginBottom: 18 }}>
              <Kpi label="Cursos" value={fmtNum(t.courses)} hint={`${fmtNum(t.coursesWithData)} con datos · ${fmtNum(t.pending)} sin datos guardados`} />
              <Kpi label="Estudiantes" value={fmtNum(t.students)} hint={`${fmtNum(t.studentsWithGrade)} con nota final`} />
              <Kpi label="Nota final promedio" value={fmtPct(t.avgFinalPct)} hint="Ponderada por estudiantes con nota" />
              <Kpi label="En riesgo" value={fmtPct(t.atRiskPct)} hint={`${fmtNum(t.atRisk)} estudiantes`} tone="critical" />
              <Kpi label="Cortes publicados" value={fmtPct(t.cortes?.publishedPct)} hint={`${fmtNum(t.cortes?.total)} cortes evaluados`} tone="ok" />
              <Kpi label="Cortes vencidos sin reporte" value={fmtPct(t.cortes?.overduePct)} hint={`${fmtNum(t.cortes?.overdue)} cortes`} tone="watch" />
              <Kpi label="Entregas por calificar" value={fmtNum(t.gradingBacklog?.pending)} hint={`${fmtNum(t.gradingBacklog?.stale)} atrasadas · ${fmtNum(t.gradingBacklog?.coursesWithPending)} cursos`} />
              <Kpi label="Sin nota final configurada" value={fmtNum(t.withoutFinalGrade)} hint="Cursos con datos" />
            </div>

            <section style={{ ...card, marginBottom: 20 }} aria-labelledby="inst-dist-title">
              <div id="inst-dist-title" style={{ fontSize: 14, fontWeight: 800, color: "var(--text)", marginBottom: 10 }}>
                Distribución de la nota final
              </div>
              <DistributionBar dist={t.distribution || {}} />
            </section>

            <GroupTable id="inst-area-title" title="Por área" firstLabel="Área" groups={data.byArea} />
            <GroupTable id="inst-cat-title" title="Por categoría" firstLabel="Categoría" groups={data.byCategory} />
          </div>
        ) : null}
      </main>
    </div>
  );
}
