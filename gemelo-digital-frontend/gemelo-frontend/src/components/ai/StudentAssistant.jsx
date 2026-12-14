import React from "react";
import { apiPostStream } from "../../utils/api";
import AiMarkdown from "./AiMarkdown";
import FeedbackButtons from "./FeedbackButtons";

const SUGGESTIONS = [
  "¿Cómo voy en este curso?",
  "¿Qué entregas debería priorizar?",
  "¿Qué resultado de aprendizaje debo reforzar?",
];

const newId = () => Date.now();

/**
 * Asistente IA del portal del estudiante: responde con SUS datos del curso
 * (POST /gemelo/student/course/{orgUnitId}/assistant, en streaming).
 */
export default function StudentAssistant({ orgUnitId }) {
  const [msgs, setMsgs] = React.useState([]);
  const [input, setInput] = React.useState("");
  const [busy, setBusy] = React.useState(false);
  const [note, setNote] = React.useState("");
  const abortRef = React.useRef(null);
  const listRef = React.useRef(null);

  React.useEffect(() => () => abortRef.current?.abort(), []);
  React.useEffect(() => {
    if (listRef.current) listRef.current.scrollTop = listRef.current.scrollHeight;
  }, [msgs]);

  const upsert = (id, patch) => setMsgs((prev) => (prev.some((m) => m.id === id)
    ? prev.map((m) => (m.id === id ? { ...m, ...patch } : m))
    : [...prev, { id, role: "assistant", ...patch }]));

  const ask = async (text) => {
    const question = (text ?? input).trim();
    if (!question || busy || !orgUnitId) return;
    setInput("");
    const history = msgs.filter((m) => m.text && !m.error).map((m) => ({ role: m.role, content: m.text }));
    const uid = newId();
    const aid = uid + 1;
    setMsgs((prev) => [...prev, { id: uid, role: "user", text: question }]);
    setBusy(true);
    setNote("Pensando…");
    abortRef.current?.abort();
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    let answer = "";
    try {
      await apiPostStream(`/gemelo/student/course/${orgUnitId}/assistant`, { question, history }, {
        signal: ctrl.signal,
        onEvent: (ev) => {
          if (ev.type === "text") {
            answer += ev.text;
            setNote("");
            upsert(aid, { text: answer, question });
          } else if (ev.type === "error" || ev.type === "refusal") {
            upsert(aid, { text: ev.message, error: true });
          }
        },
      });
      if (answer) upsert(aid, { text: answer, question, complete: true });
    } catch (e) {
      if (e?.name === "AbortError") return;
      upsert(aid, {
        text: e?.status === 503 ? "El asistente no está disponible en este momento." : "No se pudo contactar al asistente. Intenta de nuevo.",
        error: true,
      });
    } finally {
      setBusy(false);
      setNote("");
    }
  };

  if (!orgUnitId) return null;
  return (
    <div>
      <div ref={listRef} style={{ display: "flex", flexDirection: "column", gap: 10, maxHeight: 420, overflowY: "auto", marginBottom: 10 }} aria-live="polite">
        {msgs.length === 0 && (
          <div style={{ fontSize: 13, color: "var(--muted)" }}>
            Pregúntame sobre tu desempeño en este curso: cómo vas, qué entregas priorizar o qué reforzar. Solo uso tus propios datos.
          </div>
        )}
        {msgs.map((m) => (
          <div key={m.id} style={{ alignSelf: m.role === "user" ? "flex-end" : "flex-start", maxWidth: "88%" }}>
            <div style={{
              padding: "8px 12px", borderRadius: 12,
              background: m.role === "user" ? "var(--brand)" : "var(--bg)",
              color: m.role === "user" ? "#fff" : "var(--text)",
              border: m.role === "user" ? "none" : "1px solid var(--border)",
            }}>
              {m.role === "user"
                ? <span style={{ fontSize: 13 }}>{m.text}</span>
                : <AiMarkdown text={m.text} style={{ color: m.error ? "var(--critical)" : "var(--text)" }} />}
            </div>
            {m.role === "assistant" && m.complete && (
              <div style={{ marginTop: 4 }}>
                <FeedbackButtons endpoint={`/gemelo/student/course/${orgUnitId}/assistant/feedback`} question={m.question} answer={m.text} />
              </div>
            )}
          </div>
        ))}
        {note && <div role="status" style={{ fontSize: 12, color: "var(--muted)" }}>{note}</div>}
      </div>
      {msgs.length === 0 && (
        <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginBottom: 8 }}>
          {SUGGESTIONS.map((s) => (
            <button key={s} type="button" className="btn" style={{ fontSize: 11, padding: "5px 10px" }} onClick={() => ask(s)} disabled={busy}>{s}</button>
          ))}
        </div>
      )}
      <form onSubmit={(e) => { e.preventDefault(); ask(); }} style={{ display: "flex", gap: 8 }}>
        <input
          aria-label="Pregunta para el asistente"
          placeholder="Escribe tu pregunta…"
          value={input}
          maxLength={2000}
          onChange={(e) => setInput(e.target.value)}
          style={{ flex: 1, padding: "9px 12px", borderRadius: 10, border: "1px solid var(--border)", background: "var(--card)", color: "var(--text)", fontSize: 13, fontFamily: "var(--font)" }}
        />
        <button type="submit" className="btn btn-primary" disabled={busy || !input.trim()}>Enviar</button>
      </form>
      <div style={{ fontSize: 10.5, color: "var(--muted)", marginTop: 6 }}>
        Respuestas generadas con IA a partir de tus datos del curso; pueden contener errores. Ante dudas, consulta a tu profesor.
      </div>
    </div>
  );
}
