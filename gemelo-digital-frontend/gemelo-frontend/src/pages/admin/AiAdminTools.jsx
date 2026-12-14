import React from "react";
import { apiGet, apiPost } from "../../utils/api";
import { pickDefaultSemester, fmtRelative } from "../coordinator/coordinatorUtils";
import { selectStyle } from "../coordinator/styles";

const card = {
  background: "var(--card)", border: "1px solid var(--border)",
  borderRadius: 14, padding: 18, minWidth: 0,
};
const fieldStyle = {
  width: "100%", padding: "8px 10px", borderRadius: 8, border: "1px solid var(--border)",
  background: "var(--card)", color: "var(--text)", fontSize: 12.5, fontFamily: "var(--font)", boxSizing: "border-box",
};

/**
 * Alertas tempranas con IA. El administrador genera borradores por curso,
 * los revisa o edita y decide cuáles enviar. Nada se envía solo.
 */
function AlertsSection() {
  const [semesters, setSemesters] = React.useState([]);
  const [semesterId, setSemesterId] = React.useState("");
  const [state, setState] = React.useState({ status: "idle" }); // idle | loading | ok | error
  const [drafts, setDrafts] = React.useState([]);
  const [selected, setSelected] = React.useState({});
  const [sending, setSending] = React.useState(false);
  const [sendResult, setSendResult] = React.useState(null);

  React.useEffect(() => {
    let alive = true;
    apiGet("/brightspace/semesters?min_year=2025")
      .then((d) => {
        if (!alive) return;
        const items = Array.isArray(d?.items) ? d.items : [];
        setSemesters(items);
        const def = pickDefaultSemester(items);
        if (def) setSemesterId(String(def.id));
      })
      .catch(() => { if (alive) setSemesters([]); });
    return () => { alive = false; };
  }, []);

  const generate = async () => {
    setState({ status: "loading" });
    setSendResult(null);
    try {
      const res = await apiPost("/gemelo/admin/alerts/preview", { semesterId: Number(semesterId) });
      const list = (res?.drafts || []).filter((d) => !d.error && !d.skip);
      setDrafts(list);
      setSelected(Object.fromEntries(list.filter((d) => d.recipients?.length).map((d) => [d.orgUnitId, true])));
      setState({ status: "ok", info: res, failed: (res?.drafts || []).filter((d) => d.error).length });
    } catch (e) {
      setState({ status: "error", message: e?.body?.detail || "No se pudieron generar los borradores." });
    }
  };

  const update = (ou, patch) => setDrafts((prev) => prev.map((d) => (d.orgUnitId === ou ? { ...d, ...patch } : d)));
  const chosen = drafts.filter((d) => selected[d.orgUnitId] && d.recipients?.length && d.subject?.trim() && d.body?.trim());

  const send = async () => {
    if (!chosen.length) return;
    const ok = window.confirm(`Se enviarán ${chosen.length} correo(s) a los profesores de esos cursos. ¿Confirmas el envío?`);
    if (!ok) return;
    setSending(true);
    try {
      const res = await apiPost("/gemelo/admin/alerts/send", {
        drafts: chosen.map((d) => ({ orgUnitId: d.orgUnitId, subject: d.subject, body: d.body, recipients: d.recipients })),
      });
      setSendResult({ ok: true, sent: res?.sent || 0, total: chosen.length });
    } catch (e) {
      setSendResult({ ok: false, message: e?.body?.detail || "No se pudo enviar." });
    } finally {
      setSending(false);
    }
  };

  return (
    <section style={card} aria-labelledby="ai-alerts-title" aria-busy={state.status === "loading" || undefined}>
      <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap", marginBottom: 6 }}>
        <span id="ai-alerts-title" style={{ fontSize: 14, fontWeight: 800, color: "var(--text)", flex: 1 }}>✨ Alertas tempranas con IA</span>
        <label htmlFor="ai-alerts-semester" style={{ fontSize: 11, fontWeight: 700, color: "var(--muted)" }}>Período</label>
        <select id="ai-alerts-semester" value={semesterId} onChange={(e) => setSemesterId(e.target.value)} style={selectStyle}>
          {semesters.map((s) => <option key={s.id} value={String(s.id)}>{s.name || s.code}</option>)}
        </select>
        <button type="button" className="btn btn-primary" onClick={generate} disabled={!semesterId || state.status === "loading"}>
          {state.status === "loading" ? "Generando…" : "Generar borradores"}
        </button>
      </div>
      <p style={{ fontSize: 12, color: "var(--muted)", margin: "0 0 12px" }}>
        Redacta un correo por curso para sus profesores con los estudiantes a priorizar, usando el estado guardado de los cursos que piden atención (hasta 40).
        <strong> No se envía nada hasta que lo confirmes.</strong>
      </p>

      {state.status === "loading" && <div role="status" style={{ fontSize: 12, color: "var(--muted)" }}>Redactando borradores… puede tardar un minuto.</div>}
      {state.status === "error" && <div role="alert" style={{ fontSize: 12, color: "var(--critical)" }}>{state.message}</div>}
      {state.status === "ok" && (
        <>
          <div style={{ fontSize: 12, color: "var(--muted)", marginBottom: 10 }}>
            {drafts.length} borrador(es) de {state.info?.coursesInPeriod ?? 0} cursos del período
            {state.info?.coursesWithoutData ? ` · ${state.info.coursesWithoutData} sin datos guardados (calcúlalos en el panel de coordinación)` : ""}
            {state.failed ? ` · ${state.failed} con error` : ""}
            {state.info?.smtpConfigured === false && " · ⚠️ el correo (SMTP) no está configurado"}
          </div>
          <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            {drafts.map((d) => (
              <div key={d.orgUnitId} style={{ border: "1px solid var(--border)", borderRadius: 10, padding: 12 }}>
                <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13, fontWeight: 800, color: "var(--text)" }}>
                  <input
                    type="checkbox"
                    checked={!!selected[d.orgUnitId]}
                    disabled={!d.recipients?.length}
                    onChange={(e) => setSelected((prev) => ({ ...prev, [d.orgUnitId]: e.target.checked }))}
                  />
                  {d.course || `Curso ${d.orgUnitId}`}
                </label>
                <div style={{ fontSize: 11, color: "var(--muted)", margin: "4px 0 8px" }}>
                  Para: {d.recipients?.length ? d.recipients.join(", ") : "sin correo de profesor (no se puede enviar)"}
                </div>
                <input aria-label="Asunto" style={{ ...fieldStyle, fontWeight: 700, marginBottom: 6 }} value={d.subject || ""} onChange={(e) => update(d.orgUnitId, { subject: e.target.value })} />
                <textarea aria-label="Mensaje" rows={8} style={{ ...fieldStyle, resize: "vertical", lineHeight: 1.5 }} value={d.body || ""} onChange={(e) => update(d.orgUnitId, { body: e.target.value })} />
              </div>
            ))}
          </div>
          {drafts.length > 0 && (
            <div style={{ display: "flex", alignItems: "center", gap: 12, marginTop: 12, flexWrap: "wrap" }}>
              <button type="button" className="btn btn-primary" onClick={send} disabled={!chosen.length || sending}>
                {sending ? "Enviando…" : `Enviar seleccionados (${chosen.length})`}
              </button>
              {sendResult?.ok && <span role="status" style={{ fontSize: 12, color: "var(--ok)" }}>Enviados {sendResult.sent} de {sendResult.total}.</span>}
              {sendResult && !sendResult.ok && <span role="alert" style={{ fontSize: 12, color: "var(--critical)" }}>{sendResult.message}</span>}
            </div>
          )}
        </>
      )}
    </section>
  );
}

/** Valoraciones 👍/👎 del asistente, para revisar la calidad de las respuestas. */
function FeedbackSection() {
  const [data, setData] = React.useState(null);
  const [error, setError] = React.useState(false);
  const [onlyNegative, setOnlyNegative] = React.useState(true);

  React.useEffect(() => {
    let alive = true;
    apiGet("/gemelo/admin/assistant/feedback?days=30")
      .then((d) => { if (alive) setData(d); })
      .catch(() => { if (alive) setError(true); });
    return () => { alive = false; };
  }, []);

  const items = (data?.items || []).filter((i) => !onlyNegative || i.rating < 0);
  return (
    <section style={card} aria-labelledby="ai-feedback-title">
      <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap", marginBottom: 10 }}>
        <span id="ai-feedback-title" style={{ fontSize: 14, fontWeight: 800, color: "var(--text)", flex: 1 }}>Valoraciones del asistente IA (30 días)</span>
        {data && <span style={{ fontSize: 12, color: "var(--muted)" }}>👍 {data.positive} · 👎 {data.negative}</span>}
        <label style={{ fontSize: 12, color: "var(--muted)", display: "inline-flex", gap: 6, alignItems: "center" }}>
          <input type="checkbox" checked={onlyNegative} onChange={(e) => setOnlyNegative(e.target.checked)} /> Solo 👎
        </label>
      </div>
      {error && <div role="alert" style={{ fontSize: 12, color: "var(--critical)" }}>No se pudieron cargar las valoraciones.</div>}
      {data && items.length === 0 && <div style={{ fontSize: 12, color: "var(--muted)" }}>Sin valoraciones para mostrar.</div>}
      <div style={{ display: "flex", flexDirection: "column", gap: 10, maxHeight: 420, overflowY: "auto" }}>
        {items.map((i) => (
          <div key={i.id} style={{ borderTop: "1px solid var(--border)", paddingTop: 8 }}>
            <div style={{ fontSize: 11, color: "var(--muted)" }}>
              {i.rating > 0 ? "👍" : "👎"} · {i.scope === "student" ? "Portal estudiante" : "Docente"} · curso {i.orgUnitId} · {fmtRelative(i.createdAt)}
            </div>
            <div style={{ fontSize: 12.5, fontWeight: 700, color: "var(--text)", marginTop: 2 }}>{i.question}</div>
            <div style={{ fontSize: 12, color: "var(--muted)", whiteSpace: "pre-wrap", maxHeight: 90, overflow: "hidden" }}>{i.answer}</div>
            {i.comment && <div style={{ fontSize: 12, color: "var(--critical)", marginTop: 2 }}>Comentario: {i.comment}</div>}
          </div>
        ))}
      </div>
    </section>
  );
}

export default function AiAdminTools() {
  return (
    <div style={{ display: "grid", gap: 16, marginTop: 16 }}>
      <AlertsSection />
      <FeedbackSection />
    </div>
  );
}
