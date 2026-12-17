import React, { useState } from "react";
import Dialog from "../../components/ui/Dialog";
import { apiDelete, apiPut } from "../../utils/api";
import { accessLabel } from "./userAccessUtils";

/* ────────────────────────────────────────────────────────────────────────────
   Control de usuarios (superadmin): bloquear, suspender hasta una fecha o
   desbloquear. El acceso es abierto para la comunidad CESA; esto restringe a
   usuarios puntuales. Backend: /gemelo/admin/user-access.
   ──────────────────────────────────────────────────────────────────────────── */

const TONE = {
  ok: { background: "var(--ok-bg)", color: "var(--ok)" },
  critical: { background: "var(--critical-bg)", color: "var(--critical)" },
  watch: { background: "var(--watch-bg)", color: "var(--watch)" },
  muted: { background: "var(--bg)", color: "var(--muted)" },
};

export function AccessBadge({ item }) {
  const { text, tone } = accessLabel(item);
  return (
    <span style={{
      display: "inline-block", padding: "3px 9px", borderRadius: 99,
      fontSize: 10.5, fontWeight: 800, whiteSpace: "nowrap", ...(TONE[tone] || TONE.muted),
    }}>
      {text}
    </span>
  );
}

function tomorrowIso() {
  const d = new Date(Date.now() + 86400000);
  return d.toISOString().slice(0, 10);
}

/** Diálogo para gestionar el acceso de un usuario. `onDone(item|null)` al guardar. */
export default function UserAccessDialog({ user, current, onClose, onDone }) {
  const [mode, setMode] = useState(current && current.status !== "active" ? "unblock" : "block");
  const [until, setUntil] = useState(tomorrowIso());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const name = user?.name || `Usuario ${user?.user_id}`;
  const restricted = current && current.status !== "active";

  const save = async () => {
    setBusy(true);
    setError("");
    try {
      if (mode === "unblock") {
        await apiDelete(`/gemelo/admin/user-access/${user.user_id}`);
        onDone(null);
      } else {
        // Fin de la suspensión: final del día elegido en hora de Colombia (UTC-5).
        const body = mode === "suspend"
          ? { status: "suspended", until: `${until}T23:59:59-05:00`, display_name: name }
          : { status: "blocked", display_name: name };
        const res = await apiPut(`/gemelo/admin/user-access/${user.user_id}`, body);
        onDone(res?.item || null);
      }
    } catch (e) {
      const detail = e?.body && typeof e.body === "object" ? e.body.detail : null;
      setError(detail || String(e?.message || e).slice(0, 200));
    } finally {
      setBusy(false);
    }
  };

  const option = (value, label, hint) => (
    <label style={{ display: "flex", gap: 8, alignItems: "flex-start", padding: "8px 0", cursor: "pointer" }}>
      <input type="radio" name="user-access-mode" value={value} checked={mode === value} onChange={() => setMode(value)} />
      <span>
        <span style={{ fontWeight: 800, color: "var(--text)", fontSize: 13 }}>{label}</span>
        <span style={{ display: "block", fontSize: 12, color: "var(--muted)", lineHeight: 1.4 }}>{hint}</span>
      </span>
    </label>
  );

  return (
    <Dialog open onClose={onClose} ariaLabelledBy="user-access-title" width="min(460px, 100%)">
      <div style={{ padding: 20 }}>
        <h3 id="user-access-title" style={{ fontSize: 15, fontWeight: 800, color: "var(--text)", margin: "0 0 4px" }}>
          Acceso de {name}
        </h3>
        <div style={{ fontSize: 12, color: "var(--muted)", marginBottom: 12 }}>
          #{user.user_id} · Estado actual: <AccessBadge item={current} />
        </div>

        {option("block", "Bloquear", "No podrá entrar a la plataforma hasta que lo desbloquees. Si tiene la sesión abierta, se cierra en su siguiente acción.")}
        {option("suspend", "Suspender hasta una fecha", "Bloqueo temporal que se levanta solo al terminar el día elegido.")}
        {mode === "suspend" && (
          <div style={{ margin: "0 0 8px 24px" }}>
            <label htmlFor="user-access-until" style={{ fontSize: 12, fontWeight: 700, color: "var(--muted)", marginRight: 8 }}>Hasta</label>
            <input
              id="user-access-until" type="date" value={until} min={tomorrowIso()}
              onChange={(e) => setUntil(e.target.value)}
              style={{ padding: "6px 8px", borderRadius: 8, border: "1px solid var(--border)", background: "var(--bg)", color: "var(--text)", fontFamily: "var(--font)" }}
            />
          </div>
        )}
        {restricted && option("unblock", "Desbloquear", "Vuelve a tener acceso normal de inmediato.")}

        {error && (
          <div role="alert" style={{ fontSize: 12.5, color: "var(--critical)", margin: "8px 0" }}>{error}</div>
        )}

        <div style={{ display: "flex", gap: 8, justifyContent: "flex-end", marginTop: 14 }}>
          <button type="button" className="btn" onClick={onClose} disabled={busy} style={{ padding: "7px 12px", fontSize: 12 }}>
            Cancelar
          </button>
          <button
            type="button" className="btn btn-primary" onClick={save}
            disabled={busy || (mode === "suspend" && !until)}
            style={{ padding: "7px 12px", fontSize: 12 }}
          >
            {busy ? "Guardando…" : mode === "unblock" ? "Desbloquear" : mode === "suspend" ? "Suspender" : "Bloquear"}
          </button>
        </div>
      </div>
    </Dialog>
  );
}
