import React, { useCallback, useEffect, useState } from "react";
import { Bell, CircleCheck, ExternalLink, RefreshCw, X } from "lucide-react";
import { apiGet } from "../../utils/api";

/**
 * TeacherAlerts: bloque "Alertas del curso" del tablero docente.
 *
 * Lee GET /gemelo/course/{ou}/teacher-alerts (cortes por vencer o vencidos,
 * entregas sin calificar, estudiantes sin acceso, nota final sin publicar).
 * Cada alerta se puede descartar durante la sesión del navegador
 * (sessionStorage por curso); "Mostrar descartadas" las recupera.
 */

// Colores por severidad: solo tokens de styles/global.js (claro y oscuro).
const SEVERITY_STYLES = {
  alta: { label: "Alta", fg: "var(--critical-fg)", bg: "var(--critical-bg)", border: "var(--critical-border)" },
  media: { label: "Media", fg: "var(--watch-fg)", bg: "var(--watch-bg)", border: "var(--watch-border)" },
  info: { label: "Info", fg: "var(--info-fg)", bg: "var(--info-bg)", border: "var(--info-border)" },
};

const dismissKey = (ou) => `gemelo_dismissed_alerts_${ou}`;

function readDismissed(ou) {
  try {
    const raw = sessionStorage.getItem(dismissKey(ou));
    const arr = raw ? JSON.parse(raw) : [];
    return Array.isArray(arr) ? arr : [];
  } catch {
    return [];
  }
}

function writeDismissed(ou, ids) {
  try {
    sessionStorage.setItem(dismissKey(ou), JSON.stringify(ids));
  } catch { /* sin almacenamiento: el descarte dura solo en memoria */ }
}

// Solo enlaces https a Brightspace (los arma el backend con la URL base).
const safeUrl = (url) => (typeof url === "string" && url.startsWith("https://") ? url : null);

function AlertRow({ alert, onDismiss }) {
  const sev = SEVERITY_STYLES[alert.severity] || SEVERITY_STYLES.info;
  const url = safeUrl(alert.action?.url);
  return (
    <li
      data-severity={alert.severity}
      style={{
        listStyle: "none",
        display: "flex",
        gap: 10,
        alignItems: "flex-start",
        padding: "10px 12px",
        borderRadius: 10,
        background: sev.bg,
        border: `1px solid ${sev.border}`,
        borderLeft: `4px solid ${sev.fg}`,
      }}
    >
      <div style={{ flex: 1, minWidth: 0 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
          <span
            style={{
              fontSize: "var(--text-xs)", fontWeight: 800, textTransform: "uppercase", letterSpacing: "0.06em",
              color: sev.fg, border: `1px solid ${sev.border}`, borderRadius: 999, padding: "1px 7px",
            }}
          >
            {sev.label}
          </span>
          <span style={{ fontSize: "var(--text-md)", fontWeight: 800, color: "var(--text)" }}>{alert.title}</span>
        </div>
        {alert.message && (
          <div style={{ fontSize: "var(--text-base)", color: "var(--muted-strong)", marginTop: 4, lineHeight: "var(--leading-normal)" }}>
            {alert.message}
          </div>
        )}
        {Array.isArray(alert.items) && alert.items.length > 0 && (
          <div style={{ fontSize: "var(--text-sm)", color: "var(--muted)", marginTop: 4 }}>
            {alert.items.join(" · ")}
            {alert.moreItems > 0 ? ` · y ${alert.moreItems} más` : ""}
          </div>
        )}
        {alert.action && (
          <div style={{ fontSize: "var(--text-sm)", color: "var(--muted)", marginTop: 6, display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
            {url ? (
              <a
                href={url}
                target="_blank"
                rel="noopener noreferrer"
                style={{ color: sev.fg, fontWeight: 700, display: "inline-flex", alignItems: "center", gap: 4 }}
              >
                {alert.action.label || "Abrir en Brightspace"} <ExternalLink size={12} aria-hidden="true" />
              </a>
            ) : null}
            {alert.action.where && <span>{alert.action.where}</span>}
          </div>
        )}
      </div>
      <button
        type="button"
        onClick={() => onDismiss(alert.id)}
        aria-label={`Descartar alerta: ${alert.title}`}
        title="Descartar por esta sesión"
        style={{ background: "transparent", border: "none", cursor: "pointer", color: "var(--muted)", padding: 2, lineHeight: 0 }}
      >
        <X size={14} aria-hidden="true" />
      </button>
    </li>
  );
}

export default function TeacherAlerts({ orgUnitId }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(false);
  const [dismissed, setDismissed] = useState(() => readDismissed(orgUnitId));
  const [showDismissed, setShowDismissed] = useState(false);

  const load = useCallback(async (refresh = false, signal) => {
    if (!orgUnitId) return;
    setLoading(true);
    setError(null);
    try {
      const res = await apiGet(
        `/gemelo/course/${encodeURIComponent(orgUnitId)}/teacher-alerts${refresh ? "?refresh=true" : ""}`,
        { signal },
      );
      if (!signal?.aborted) setData(res || null);
    } catch (e) {
      if (!signal?.aborted && e?.name !== "AbortError") {
        setError(e?.status === 403 ? "Solo el profesor del curso puede ver estas alertas." : "No se pudieron cargar las alertas del curso.");
      }
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, [orgUnitId]);

  useEffect(() => {
    const ctrl = new AbortController();
    load(false, ctrl.signal);
    return () => ctrl.abort();
  }, [orgUnitId, load]);

  const dismiss = (id) => {
    setDismissed((prev) => {
      const next = prev.includes(id) ? prev : [...prev, id];
      writeDismissed(orgUnitId, next);
      return next;
    });
  };

  const restore = () => {
    setDismissed([]);
    writeDismissed(orgUnitId, []);
    setShowDismissed(false);
  };

  const all = Array.isArray(data?.alerts) ? data.alerts : [];
  const visible = showDismissed ? all : all.filter((a) => !dismissed.includes(a.id));
  const hiddenCount = all.length - all.filter((a) => !dismissed.includes(a.id)).length;

  return (
    <section
      aria-label="Alertas del curso"
      className="fade-up"
      style={{
        background: "var(--card)",
        border: "1px solid var(--border)",
        borderRadius: "var(--radius)",
        boxShadow: "var(--shadow)",
        padding: "12px 14px",
        marginBottom: 12,
      }}
    >
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, marginBottom: visible.length || error || loading ? 10 : 0 }}>
        <h2 style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: "var(--text-lg)", fontWeight: 800, color: "var(--text)", margin: 0 }}>
          <Bell size={16} aria-hidden="true" /> Alertas del curso
          {visible.length > 0 && (
            <span style={{ fontSize: "var(--text-sm)", fontWeight: 700, color: "var(--muted)" }}>({visible.length})</span>
          )}
        </h2>
        <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
          {hiddenCount > 0 && !showDismissed && (
            <button type="button" onClick={() => setShowDismissed(true)} style={linkBtn}>
              Mostrar descartadas ({hiddenCount})
            </button>
          )}
          {showDismissed && hiddenCount > 0 && (
            <button type="button" onClick={restore} style={linkBtn}>Restaurar descartadas</button>
          )}
          <button
            type="button"
            onClick={() => load(true)}
            disabled={loading}
            aria-label="Actualizar alertas"
            title="Actualizar alertas"
            style={{ ...linkBtn, lineHeight: 0 }}
          >
            <RefreshCw size={14} aria-hidden="true" />
          </button>
        </div>
      </div>

      {loading && !data && (
        <div role="status" style={{ fontSize: "var(--text-base)", color: "var(--muted)" }}>Revisando el curso…</div>
      )}
      {error && (
        <div role="alert" style={{ fontSize: "var(--text-base)", color: "var(--critical-fg)" }}>{error}</div>
      )}
      {!error && data && visible.length === 0 && (
        <div style={{ display: "flex", alignItems: "center", gap: 8, fontSize: "var(--text-md)", color: "var(--ok-fg)", fontWeight: 700, marginTop: 8 }}>
          <CircleCheck size={16} aria-hidden="true" /> Todo al día
          {hiddenCount > 0 && <span style={{ color: "var(--muted)", fontWeight: 500 }}>({hiddenCount} descartadas)</span>}
        </div>
      )}
      {visible.length > 0 && (
        <ul style={{ display: "flex", flexDirection: "column", gap: 8, margin: 0, padding: 0 }}>
          {visible.map((a) => <AlertRow key={a.id} alert={a} onDismiss={dismiss} />)}
        </ul>
      )}
      {Array.isArray(data?.notes) && data.notes.length > 0 && (
        <div style={{ fontSize: "var(--text-sm)", color: "var(--muted)", marginTop: 8 }}>{data.notes.join(" ")}</div>
      )}
    </section>
  );
}

const linkBtn = {
  background: "transparent",
  border: "none",
  color: "var(--brand)",
  fontSize: "var(--text-sm)",
  fontWeight: 700,
  cursor: "pointer",
  padding: 2,
};
