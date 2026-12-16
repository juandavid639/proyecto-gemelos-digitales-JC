import React, { useEffect, useMemo, useState } from "react";
import { fmtPct, gradePctOf, riskOf } from "../../utils/helpers";
import { elSpeak, elStop } from "../../utils/speech";
import { apiGet } from "../../utils/api";
import { fmtRelative } from "../../pages/coordinator/coordinatorUtils";
import AiMarkdown from "../ai/AiMarkdown";

const POLL_MS = 4000;          // consulta mientras el servidor genera el resumen
const POLL_MAX_TRIES = 45;     // ~3 min

/**
 * AINarrativeSummary: resumen semanal del curso. Con `orgUnitId` lo pide al
 * backend, que lo redacta con la IA una vez al día (GET /ai-summary). Mientras
 * carga, o si la IA no está disponible, muestra el resumen por reglas
 * calculado en el navegador. Se puede escuchar con el TTS existente.
 */
// Nota: el padre también pasa `overview`, pero el resumen ya no lo usa.
// `thresholds`: umbrales del curso; si no llegan, se usa el riesgo ya calculado en cada fila.
function AINarrativeSummary({ orgUnitId = null, studentRows = [], courseInfo = null, raDashboard = null, contentKpis = null, thresholds = null }) {
  // Resumen de la IA: {status: "idle"|"ok"|"error", content, generatedAt, updating}.
  // El servidor lo genera en segundo plano: mientras responde "generating" se
  // vuelve a consultar cada POLL_MS (mostrando el resumen anterior si existe).
  const [ai, setAi] = useState({ status: "idle" });
  const [reloadKey, setReloadKey] = useState(0);
  useEffect(() => {
    if (!orgUnitId) return undefined;
    let alive = true;
    let timer = null;
    let tries = 0;
    const fetchSummary = (refresh) => {
      apiGet(`/gemelo/course/${orgUnitId}/ai-summary${refresh ? "?refresh=true" : ""}`)
        .then((d) => {
          if (!alive) return;
          const generating = d?.status === "generating";
          if (d?.content) setAi({ ou: orgUnitId, status: "ok", content: d.content, generatedAt: d.generatedAt, updating: generating });
          else if (!generating) setAi({ ou: orgUnitId, status: "error" });
          if (generating && tries++ < POLL_MAX_TRIES) timer = setTimeout(() => fetchSummary(false), POLL_MS);
          else if (generating) setAi((prev) => (prev.content ? { ...prev, updating: false } : { ou: orgUnitId, status: "error" }));
        })
        .catch(() => { if (alive) setAi((prev) => (prev.ou === orgUnitId && prev.content ? { ...prev, updating: false } : { ou: orgUnitId, status: "error" })); });
    };
    fetchSummary(reloadKey > 0);
    return () => { alive = false; if (timer) clearTimeout(timer); };
  }, [orgUnitId, reloadKey]);
  // Lo que llegó para otro curso (o antes de regenerar) se trata como "cargando".
  const current = ai.ou === orgUnitId ? ai : { status: "idle" };
  const aiLoading = Boolean(orgUnitId) && (current.status === "idle" || current.updating);
  const regenerate = () => { setAi((prev) => ({ ...prev, updating: true })); setReloadKey((k) => k + 1); };
  // Estado de la lectura por voz: "idle" (sin sonar) | "loading" (pidiendo el
  // audio al backend) | "playing" (sonando). Permite deshabilitar el boton
  // mientras carga y mostrar "Detener" mientras suena.
  const [voiceStatus, setVoiceStatus] = useState("idle");

  const narrative = useMemo(() => {
    const rows = Array.isArray(studentRows) ? studentRows : [];
    const loaded = rows.filter((s) => !s.isLoading);
    if (loaded.length === 0) return null;

    const courseName = courseInfo?.Name || "este curso";
    // Nota de cada estudiante: nota final ?? promedio de lo calificado
    const withGrade = loaded.filter((s) => gradePctOf(s) != null);
    const avgGrade = withGrade.length > 0
      ? (withGrade.reduce((a, s) => a + Number(gradePctOf(s)), 0) / withGrade.length)
      : null;
    const avg10 = avgGrade != null ? (avgGrade / 10).toFixed(1) : "—";

    const risky = {
      alto: loaded.filter((s) => riskOf(s, thresholds) === "alto"),
      medio: loaded.filter((s) => riskOf(s, thresholds) === "medio"),
      bajo: loaded.filter((s) => riskOf(s, thresholds) === "bajo"),
      pending: loaded.filter((s) => gradePctOf(s) == null),
    };

    const overdue = loaded.filter((s) => (s.notSubmittedWeightPct ?? 0) > 10);
    const pendingGrade = loaded.filter((s) => (s.pendingSubmittedWeightPct ?? 0) > 15);

    // Weakest RA
    const ras = Array.isArray(raDashboard?.ras) ? raDashboard.ras.filter(r => r.studentsWithData > 0) : [];
    const weakestRa = ras.length > 0 ? ras.slice().sort((a, b) => a.avgPct - b.avgPct)[0] : null;

    // Build paragraph
    const parts = [];
    parts.push(`En **${courseName}** tienes ${loaded.length} estudiantes con nota promedio de **${avg10}/10**.`);

    if (risky.alto.length > 0) {
      const names = risky.alto.slice(0, 3).map((s) => s.displayName.split(" ")[0]).join(", ");
      parts.push(`Hay **${risky.alto.length} en riesgo alto** (${names}${risky.alto.length > 3 ? ", entre otros" : ""}) que requieren intervención inmediata.`);
    } else {
      parts.push(`Ningún estudiante está en riesgo alto, ¡buen trabajo manteniendo el rendimiento!`);
    }

    if (risky.medio.length > 0) {
      parts.push(`${risky.medio.length} estudiante${risky.medio.length !== 1 ? "s están" : " está"} en riesgo medio — buen candidato${risky.medio.length !== 1 ? "s" : ""} para ajustes dirigidos.`);
    }

    if (overdue.length > 0) {
      parts.push(`**${overdue.length}** estudiante${overdue.length !== 1 ? "s tienen" : " tiene"} más del 10% del peso del curso vencido sin entregar. Sugiero reunirte con ellos esta semana.`);
    }

    if (pendingGrade.length > 0) {
      parts.push(`Hay **${pendingGrade.length}** entrega${pendingGrade.length !== 1 ? "s" : ""} pendiente${pendingGrade.length !== 1 ? "s" : ""} por calificar. Cerrar el backlog evaluativo ayuda a bajar la ansiedad del estudiante.`);
    }

    if (weakestRa) {
      parts.push(`El Resultado de Aprendizaje más débil es **${weakestRa.code}** (${fmtPct(weakestRa.avgPct)}). Considera actividades de refuerzo enfocadas en esa competencia.`);
    }

    if (contentKpis?.progressRatio != null && contentKpis.progressRatio < 0.8) {
      parts.push(`Tu ritmo de publicación de contenidos está al ${Math.round(contentKpis.progressRatio * 100)}% del mínimo esperado. Publicar material adicional aumentará el engagement.`);
    }

    // Closing recommendation
    if (risky.alto.length >= 3) {
      parts.push(`**Mi recomendación principal esta semana:** realiza una reunión grupal corta con los estudiantes en riesgo alto.`);
    } else if (overdue.length >= 3) {
      parts.push(`**Mi recomendación principal esta semana:** prioriza activar entregas vencidas antes de nueva evaluación.`);
    } else if (pendingGrade.length > 0) {
      parts.push(`**Mi recomendación principal esta semana:** calificar las entregas pendientes para cerrar el ciclo evaluativo.`);
    } else {
      parts.push(`**Mi recomendación principal esta semana:** mantén el ritmo actual y considera retos adicionales para los estudiantes destacados.`);
    }

    return parts.join(" ");
  }, [studentRows, courseInfo, raDashboard, contentKpis, thresholds]);

  const handleSpeak = () => {
    // Si ya esta sonando, este clic la detiene.
    if (voiceStatus === "playing") {
      elStop();
      setVoiceStatus("idle");
      return;
    }
    // Si esta cargando, ignoramos (el boton ademas queda deshabilitado): asi un
    // doble clic no dispara dos audios.
    if (voiceStatus === "loading") return;
    const source = current.status === "ok" ? current.content : narrative;
    if (!source) return;

    // Strip markdown for TTS
    const clean = source.replace(/\*\*/g, "").replace(/^#+\s*/gm, "").replace(/\n+/g, " ");
    setVoiceStatus("loading");
    elSpeak(
      clean,
      () => setVoiceStatus("playing"),   // onStart: el audio empezo a sonar
      () => setVoiceStatus("idle"),      // onEnd: termino o se detuvo
    );
  };

  if (!narrative && current.status !== "ok") {
    return (
      <div style={{ padding: "20px", textAlign: "center", color: "var(--muted)", fontSize: 12 }}>
        Sin datos suficientes para generar un resumen.
      </div>
    );
  }

  // Render narrative with **bold** → <strong>
  const rendered = (narrative || "").split(/(\*\*[^*]+\*\*)/g).map((seg, i) => {
    if (seg.startsWith("**") && seg.endsWith("**")) {
      return <strong key={i} style={{ color: "var(--brand)" }}>{seg.slice(2, -2)}</strong>;
    }
    return <React.Fragment key={i}>{seg}</React.Fragment>;
  });

  return (
    <div>
      {current.status === "ok" ? (
        <AiMarkdown text={current.content} style={{ lineHeight: 1.7, marginBottom: 8 }} />
      ) : (
        <div style={{ fontSize: 13, lineHeight: 1.7, color: "var(--text)", marginBottom: 14 }}>
          {rendered}
        </div>
      )}
      {orgUnitId && (
        <div style={{ fontSize: 11, color: "var(--muted)", marginBottom: 10 }} aria-live="polite">
          {aiLoading && (current.content ? "✨ Actualizando el resumen con IA…" : "✨ Generando el resumen con IA…")}
          {!aiLoading && current.status === "ok" && `✨ Redactado con IA ${fmtRelative(current.generatedAt)}`}
          {current.status === "error" && "Resumen calculado automáticamente (la IA no está disponible)."}
        </div>
      )}
      <div style={{ display: "flex", gap: 8, justifyContent: "flex-end", flexWrap: "wrap" }}>
        <button
          className="btn"
          onClick={handleSpeak}
          disabled={voiceStatus === "loading"}
          aria-label={
            voiceStatus === "playing" ? "Detener lectura"
            : voiceStatus === "loading" ? "Cargando audio"
            : "Escuchar resumen"
          }
          style={{
            fontSize: 11,
            padding: "6px 12px",
            opacity: voiceStatus === "loading" ? 0.6 : 1,
            cursor: voiceStatus === "loading" ? "wait" : "pointer",
          }}
        >
          {voiceStatus === "playing" ? "⏹ Detener"
            : voiceStatus === "loading" ? "⏳ Cargando…"
            : "🔊 Escuchar"}
        </button>
        {orgUnitId && !aiLoading && (
          <button
            className="btn"
            onClick={regenerate}
            aria-label="Regenerar el resumen con IA"
            style={{ fontSize: 11, padding: "6px 12px" }}
          >
            ↻ Regenerar
          </button>
        )}
        <button
          className="btn"
          onClick={() => {
            const clean = (current.status === "ok" ? current.content : narrative).replace(/\*\*/g, "");
            navigator.clipboard?.writeText(clean);
            alert("Resumen copiado al portapapeles");
          }}
          aria-label="Copiar resumen al portapapeles"
          style={{ fontSize: 11, padding: "6px 12px" }}
        >
          📋 Copiar
        </button>
      </div>
    </div>
  );
}

export default React.memo(AINarrativeSummary);
