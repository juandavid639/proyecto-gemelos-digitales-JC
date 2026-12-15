import React from "react";
import { apiPost } from "../../utils/api";
import AiMarkdown from "../../components/ai/AiMarkdown";
import { fmtDate, fmtRelative } from "./coordinatorUtils";
import { linkButtonStyle } from "./styles";

const POLL_MS = 5000;        // consulta mientras el servidor redacta el informe
const POLL_MAX_TRIES = 48;   // ~4 min

function errorText(e) {
  if (e?.status === 409 || e?.status === 503) return e?.body?.detail || "No hay datos suficientes para el informe.";
  if (e?.status === 429) return "Demasiadas solicitudes; intenta de nuevo en un minuto.";
  return "No se pudo generar el informe. Intenta de nuevo.";
}

/**
 * Informe del semestre redactado por la IA (POST /gemelo/coordinator/report)
 * con el estado guardado de los cursos del coordinador: qué profesores
 * necesitan apoyo y por qué. Se genera en segundo plano (el panel vuelve a
 * consultar hasta que está listo) y como máximo una vez por semana.
 */
export default function AiReportPanel({ semesterId, semesterLabel, readOnly = false }) {
  const [state, setState] = React.useState({ status: "idle" }); // idle | loading | ok | error
  const timerRef = React.useRef(null);
  const aliveRef = React.useRef(true);
  const numeric = /^\d+$/.test(String(semesterId || ""));

  React.useEffect(() => {
    aliveRef.current = true;
    return () => { aliveRef.current = false; clearTimeout(timerRef.current); };
  }, []);

  const request = async (refresh, tries = 0) => {
    try {
      const doc = await apiPost("/gemelo/coordinator/report", { semesterId: Number(semesterId), refresh });
      if (!aliveRef.current) return;
      if (doc?.status === "generating") {
        if (tries >= POLL_MAX_TRIES) {
          setState({ status: "error", message: "El informe está tardando más de lo normal. Vuelve a intentarlo en unos minutos." });
          return;
        }
        setState({ status: "loading" });
        timerRef.current = setTimeout(() => request(false, tries + 1), POLL_MS);
        return;
      }
      if (doc?.status === "error" || !doc?.content) {
        setState({ status: "error", message: doc?.message || "No se pudo generar el informe. Intenta de nuevo." });
        return;
      }
      setState({
        status: "ok", content: doc.content, generatedAt: doc.generatedAt,
        nextAvailableAt: doc.nextAvailableAt, limited: !!doc.limited, pending: doc?.meta?.pending || 0,
      });
    } catch (e) {
      if (aliveRef.current) setState({ status: "error", message: errorText(e) });
    }
  };

  const generate = (refresh = false) => {
    clearTimeout(timerRef.current);
    setState((prev) => ({ ...prev, status: "loading" }));
    request(refresh);
  };

  const download = () => {
    const blob = new Blob([state.content || ""], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `informe-ia-${(semesterLabel || semesterId || "periodo").toString().replace(/[^\w-]+/g, "_")}.md`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const canRegenerate = !readOnly && (state.nextAvailableAt ? new Date(state.nextAvailableAt) <= new Date() : true);

  if (!numeric) return null;
  return (
    <section className="kpi-card" style={{ padding: 16, marginBottom: 20 }} aria-labelledby="ai-report-title" aria-busy={state.status === "loading" || undefined}>
      <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
        <div id="ai-report-title" style={{ fontSize: 14, fontWeight: 800, color: "var(--text)", flex: 1, minWidth: 200 }}>
          ✨ Informe del período con IA
          <div style={{ fontSize: 11, fontWeight: 600, color: "var(--muted)", marginTop: 2 }}>
            Qué profesores necesitan apoyo y por qué, con los datos guardados de los cursos. Se genera una vez por semana.
          </div>
        </div>
        {state.status !== "ok" && (
          <button type="button" className="btn btn-primary" onClick={() => generate(false)} disabled={state.status === "loading"}>
            {state.status === "loading" ? "Generando…" : "Ver informe"}
          </button>
        )}
      </div>

      {state.status === "loading" && (
        <div role="status" style={{ fontSize: 12, color: "var(--muted)", marginTop: 10 }}>
          Redactando el informe con los datos de todos los cursos… puede tardar hasta un minuto. Puedes seguir usando el panel.
        </div>
      )}
      {state.status === "error" && (
        <div role="alert" style={{ fontSize: 12, color: "var(--critical)", marginTop: 10 }}>{state.message}</div>
      )}
      {state.status === "ok" && (
        <>
          <AiMarkdown text={state.content} style={{ marginTop: 12 }} />
          <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 12, marginTop: 12, fontSize: 11, color: "var(--muted)" }}>
            <span>
              Redactado con IA {fmtRelative(state.generatedAt)}
              {state.pending > 0 && ` · ${state.pending} curso${state.pending !== 1 ? "s" : ""} sin datos guardados no se incluyeron`}
              {state.nextAvailableAt && !canRegenerate && ` · próximo informe disponible el ${fmtDate(state.nextAvailableAt)}`}
            </span>
            <span style={{ flex: 1 }} />
            <button type="button" style={{ ...linkButtonStyle, fontSize: 12 }} onClick={() => navigator.clipboard?.writeText(state.content)}>Copiar</button>
            <button type="button" style={{ ...linkButtonStyle, fontSize: 12 }} onClick={download}>Descargar (.md)</button>
            {canRegenerate && (
              <button type="button" style={{ ...linkButtonStyle, fontSize: 12 }} onClick={() => generate(true)}>Regenerar</button>
            )}
          </div>
        </>
      )}
    </section>
  );
}
