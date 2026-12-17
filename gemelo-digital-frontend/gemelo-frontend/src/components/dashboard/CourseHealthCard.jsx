import React, { useCallback, useEffect, useId, useState } from "react";
import { ChevronDown, ChevronUp, CircleCheck, CircleX, ExternalLink, HeartPulse, Info, RefreshCw, TriangleAlert } from "lucide-react";
import { apiGet } from "../../utils/api";

/**
 * CourseHealthCard: tarjeta plegable "Salud del curso" del tablero docente.
 *
 * Lee GET /gemelo/course/{ou}/structure-check: chequeos de estructura del
 * libro de calificaciones (nota final, cortes, pesos, fechas, ocultos, bonos,
 * RA) con estado ok/advertencia/error/info, sugerencia y enlace a Brightspace.
 * El encabezado muestra el puntaje (% de chequeos en ok) aun plegada.
 */

const STATUS_STYLES = {
  ok: { label: "OK", Icon: CircleCheck, fg: "var(--ok-fg)", bg: "var(--ok-bg)", border: "var(--ok-border)" },
  advertencia: { label: "Advertencia", Icon: TriangleAlert, fg: "var(--watch-fg)", bg: "var(--watch-bg)", border: "var(--watch-border)" },
  error: { label: "Error", Icon: CircleX, fg: "var(--critical-fg)", bg: "var(--critical-bg)", border: "var(--critical-border)" },
  info: { label: "Info", Icon: Info, fg: "var(--info-fg)", bg: "var(--info-bg)", border: "var(--info-border)" },
};

// Primero lo que hay que corregir.
const STATUS_ORDER = { error: 0, advertencia: 1, info: 2, ok: 3 };

const safeUrl = (url) => (typeof url === "string" && url.startsWith("https://") ? url : null);

function scoreTone(score) {
  if (score == null) return STATUS_STYLES.info;
  if (score >= 85) return STATUS_STYLES.ok;
  if (score >= 60) return STATUS_STYLES.advertencia;
  return STATUS_STYLES.error;
}

function CheckRow({ check }) {
  const st = STATUS_STYLES[check.status] || STATUS_STYLES.info;
  const { Icon } = st;
  const url = safeUrl(check.action?.url);
  return (
    <li data-status={check.status} style={{ listStyle: "none", display: "flex", gap: 10, padding: "10px 0", borderTop: "1px solid var(--border)" }}>
      <span style={{ color: st.fg, lineHeight: 0, marginTop: 2 }} title={st.label}>
        <Icon size={18} aria-label={st.label} />
      </span>
      <div style={{ flex: 1, minWidth: 0 }}>
        <div style={{ fontSize: "var(--text-md)", fontWeight: 800, color: "var(--text)" }}>{check.title}</div>
        <div style={{ fontSize: "var(--text-base)", color: "var(--muted-strong)", marginTop: 2, lineHeight: "var(--leading-normal)" }}>
          {check.message}
        </div>
        {Array.isArray(check.items) && check.items.length > 0 && (
          <ul style={{ margin: "4px 0 0", paddingLeft: 18, fontSize: "var(--text-sm)", color: "var(--muted)" }}>
            {check.items.map((it, i) => <li key={`${check.id}-${i}`}>{it}</li>)}
            {check.moreItems > 0 && <li>y {check.moreItems} más</li>}
          </ul>
        )}
        {check.suggestion && (
          <div style={{ fontSize: "var(--text-sm)", marginTop: 6, padding: "6px 8px", borderRadius: 8, background: st.bg, border: `1px solid ${st.border}`, color: "var(--text)" }}>
            <strong style={{ color: st.fg }}>Cómo corregirlo: </strong>{check.suggestion}
            {url && (
              <>
                {" "}
                <a href={url} target="_blank" rel="noopener noreferrer" style={{ color: st.fg, fontWeight: 700, display: "inline-flex", alignItems: "center", gap: 3 }}>
                  {check.action.label || "Abrir en Brightspace"} <ExternalLink size={11} aria-hidden="true" />
                </a>
              </>
            )}
          </div>
        )}
      </div>
    </li>
  );
}

export default function CourseHealthCard({ orgUnitId, defaultOpen = false }) {
  const [open, setOpen] = useState(defaultOpen);
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(false);
  const bodyId = useId();

  const load = useCallback(async (refresh = false, signal) => {
    if (!orgUnitId) return;
    setLoading(true);
    setError(null);
    try {
      const res = await apiGet(
        `/gemelo/course/${encodeURIComponent(orgUnitId)}/structure-check${refresh ? "?refresh=true" : ""}`,
        { signal },
      );
      if (!signal?.aborted) setData(res || null);
    } catch (e) {
      if (!signal?.aborted && e?.name !== "AbortError") {
        setError("No se pudo revisar la estructura del curso.");
      }
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, [orgUnitId]);

  useEffect(() => {
    const ctrl = new AbortController();
    load(false, ctrl.signal);
    return () => ctrl.abort();
  }, [load]);

  const checks = Array.isArray(data?.checks)
    ? [...data.checks].sort((a, b) => (STATUS_ORDER[a.status] ?? 9) - (STATUS_ORDER[b.status] ?? 9))
    : [];
  const counts = data?.counts || {};
  const tone = scoreTone(data?.score);
  const toFix = (counts.error || 0) + (counts.advertencia || 0);

  return (
    <section
      aria-label="Salud del curso"
      style={{
        background: "var(--card)",
        border: "1px solid var(--border)",
        borderRadius: "var(--radius)",
        boxShadow: "var(--shadow)",
        padding: "12px 14px",
        marginBottom: 12,
      }}
    >
      <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
        <button
          type="button"
          onClick={() => setOpen((o) => !o)}
          aria-expanded={open}
          aria-controls={bodyId}
          style={{
            flex: 1, display: "flex", alignItems: "center", gap: 10, background: "transparent", border: "none",
            cursor: "pointer", padding: 0, textAlign: "left", color: "var(--text)",
          }}
        >
          <HeartPulse size={16} aria-hidden="true" style={{ color: "var(--brand)" }} />
          <span style={{ fontSize: "var(--text-lg)", fontWeight: 800 }}>Salud del curso</span>
          {data?.score != null && (
            <span
              data-testid="health-score"
              style={{ fontSize: "var(--text-sm)", fontWeight: 800, color: tone.fg, background: tone.bg, border: `1px solid ${tone.border}`, borderRadius: 999, padding: "1px 8px" }}
            >
              {data.score}%
            </span>
          )}
          {data && (
            <span style={{ fontSize: "var(--text-sm)", color: "var(--muted)" }}>
              {toFix > 0 ? `${toFix} ${toFix === 1 ? "punto por revisar" : "puntos por revisar"}` : "Estructura en orden"}
            </span>
          )}
          {loading && !data && <span role="status" style={{ fontSize: "var(--text-sm)", color: "var(--muted)" }}>Revisando…</span>}
          <span style={{ marginLeft: "auto", lineHeight: 0, color: "var(--muted)" }}>
            {open ? <ChevronUp size={16} aria-hidden="true" /> : <ChevronDown size={16} aria-hidden="true" />}
          </span>
        </button>
        <button
          type="button"
          onClick={() => load(true)}
          disabled={loading}
          aria-label="Volver a revisar la estructura"
          title="Volver a revisar"
          style={{ background: "transparent", border: "none", color: "var(--brand)", cursor: "pointer", padding: 2, lineHeight: 0 }}
        >
          <RefreshCw size={14} aria-hidden="true" />
        </button>
      </div>

      {open && (
        <div id={bodyId} style={{ marginTop: 8 }}>
          {error && <div role="alert" style={{ fontSize: "var(--text-base)", color: "var(--critical-fg)" }}>{error}</div>}
          {!error && checks.length > 0 && (
            <ul style={{ margin: 0, padding: 0 }}>
              {checks.map((c) => <CheckRow key={c.id} check={c} />)}
            </ul>
          )}
          {!error && !loading && data && checks.length === 0 && (
            <div style={{ fontSize: "var(--text-base)", color: "var(--muted)" }}>No hay chequeos disponibles.</div>
          )}
        </div>
      )}
    </section>
  );
}
