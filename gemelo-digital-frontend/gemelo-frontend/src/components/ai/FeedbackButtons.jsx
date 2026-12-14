import React from "react";
import { apiPost } from "../../utils/api";

const btn = (active) => ({
  background: active ? "var(--brand-light)" : "none",
  border: "1px solid var(--border)",
  borderRadius: 8,
  padding: "2px 8px",
  fontSize: 12,
  cursor: "pointer",
  color: "var(--text)",
  fontFamily: "var(--font)",
});

/**
 * 👍/👎 para una respuesta de la IA. Envía {question, answer, rating, comment}
 * a `endpoint` (…/assistant/feedback). Con 👎 pide un comentario opcional.
 */
export default function FeedbackButtons({ endpoint, question, answer }) {
  const [vote, setVote] = React.useState(0);
  const [askComment, setAskComment] = React.useState(false);
  const [comment, setComment] = React.useState("");
  const [status, setStatus] = React.useState("idle"); // idle | sent | error

  const send = async (rating, text) => {
    try {
      await apiPost(endpoint, { question, answer, rating, comment: text || null });
      setStatus("sent");
    } catch {
      setStatus("error");
    }
  };

  const onVote = (rating) => {
    if (vote) return;
    setVote(rating);
    if (rating > 0) send(1);
    else setAskComment(true);
  };

  if (!endpoint || !answer) return null;
  return (
    <div style={{ display: "inline-flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
      <button type="button" aria-label="Respuesta útil" aria-pressed={vote === 1} disabled={!!vote} onClick={() => onVote(1)} style={btn(vote === 1)}>👍</button>
      <button type="button" aria-label="Respuesta no útil" aria-pressed={vote === -1} disabled={!!vote} onClick={() => onVote(-1)} style={btn(vote === -1)}>👎</button>
      {askComment && status === "idle" && (
        <form
          onSubmit={(e) => { e.preventDefault(); setAskComment(false); send(-1, comment.trim()); }}
          style={{ display: "inline-flex", gap: 6 }}
        >
          <input
            aria-label="¿Qué estuvo mal?"
            placeholder="¿Qué estuvo mal? (opcional)"
            value={comment}
            maxLength={500}
            onChange={(e) => setComment(e.target.value)}
            style={{ fontSize: 12, padding: "3px 8px", borderRadius: 8, border: "1px solid var(--border)", background: "var(--card)", color: "var(--text)", fontFamily: "var(--font)" }}
          />
          <button type="submit" style={btn(false)}>Enviar</button>
        </form>
      )}
      {status === "sent" && <span style={{ fontSize: 11, color: "var(--muted)" }}>Gracias por tu valoración</span>}
      {status === "error" && <span style={{ fontSize: 11, color: "var(--critical)" }}>No se pudo guardar</span>}
    </div>
  );
}
