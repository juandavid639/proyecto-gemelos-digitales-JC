// @vitest-environment jsdom
// Componentes de IA: valoraciones, asistente del estudiante y resumen semanal.
import React from "react";
import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";

vi.mock("../../utils/api", () => ({
  apiGet: vi.fn(),
  apiPost: vi.fn(),
  apiPostStream: vi.fn(),
}));
vi.mock("../../utils/speech", () => ({ elSpeak: vi.fn(), elStop: vi.fn() }));

import { apiGet, apiPost, apiPostStream } from "../../utils/api";
import FeedbackButtons from "./FeedbackButtons";
import StudentAssistant from "./StudentAssistant";
import AINarrativeSummary from "../dashboard/AINarrativeSummary";

beforeEach(() => {
  vi.clearAllMocks();
});

describe("FeedbackButtons", () => {
  it("envía 👍 de inmediato", async () => {
    apiPost.mockResolvedValue({ ok: true });
    render(<FeedbackButtons endpoint="/x/feedback" question="q" answer="a" />);
    fireEvent.click(screen.getByRole("button", { name: "Respuesta útil" }));
    await screen.findByText("Gracias por tu valoración");
    expect(apiPost).toHaveBeenCalledWith("/x/feedback", { question: "q", answer: "a", rating: 1, comment: null });
  });

  it("con 👎 pide un comentario opcional", async () => {
    apiPost.mockResolvedValue({ ok: true });
    render(<FeedbackButtons endpoint="/x/feedback" question="q" answer="a" />);
    fireEvent.click(screen.getByRole("button", { name: "Respuesta no útil" }));
    fireEvent.change(screen.getByLabelText("¿Qué estuvo mal?"), { target: { value: "datos viejos" } });
    fireEvent.click(screen.getByRole("button", { name: "Enviar" }));
    await screen.findByText("Gracias por tu valoración");
    expect(apiPost).toHaveBeenCalledWith("/x/feedback", { question: "q", answer: "a", rating: -1, comment: "datos viejos" });
  });
});

describe("StudentAssistant", () => {
  it("muestra la respuesta en streaming con su historial", async () => {
    apiPostStream.mockImplementation(async (path, body, { onEvent }) => {
      onEvent({ type: "text", text: "Vas **bien**" });
      onEvent({ type: "text", text: " en el curso." });
      onEvent({ type: "done", truncated: false });
    });
    render(<StudentAssistant orgUnitId={7} />);
    fireEvent.click(screen.getByRole("button", { name: "¿Cómo voy en este curso?" }));
    await screen.findByText(/en el curso\./);
    expect(apiPostStream.mock.calls[0][0]).toBe("/gemelo/student/course/7/assistant");
    expect(apiPostStream.mock.calls[0][1]).toEqual({ question: "¿Cómo voy en este curso?", history: [] });
    expect(screen.getByRole("button", { name: "Respuesta útil" })).toBeTruthy();
  });

  it("informa cuando la IA no está disponible", async () => {
    apiPostStream.mockRejectedValue(Object.assign(new Error("HTTP 503"), { status: 503 }));
    render(<StudentAssistant orgUnitId={7} />);
    fireEvent.change(screen.getByLabelText("Pregunta para el asistente"), { target: { value: "hola" } });
    fireEvent.click(screen.getByRole("button", { name: "Enviar" }));
    await screen.findByText("El asistente no está disponible en este momento.");
  });
});

describe("AINarrativeSummary", () => {
  const rows = [
    { displayName: "Ana Ruiz", currentPerformancePct: 80, coveragePct: 90 },
    { displayName: "Luis Mora", currentPerformancePct: 40, coveragePct: 50 },
  ];

  it("muestra el resumen redactado por la IA", async () => {
    apiGet.mockResolvedValue({ content: "**Estado general**: va bien.", generatedAt: new Date().toISOString() });
    render(<AINarrativeSummary orgUnitId={7} studentRows={rows} courseInfo={{ Name: "Finanzas" }} />);
    await screen.findByText(/Redactado con IA/);
    expect(apiGet).toHaveBeenCalledWith("/gemelo/course/7/ai-summary");
    expect(screen.getByText("Estado general")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Regenerar el resumen con IA" }));
    await waitFor(() => expect(apiGet).toHaveBeenLastCalledWith("/gemelo/course/7/ai-summary?refresh=true"));
  });

  it("si la IA falla, muestra el resumen por reglas", async () => {
    apiGet.mockRejectedValue(new Error("503"));
    render(<AINarrativeSummary orgUnitId={7} studentRows={rows} courseInfo={{ Name: "Finanzas" }} />);
    await screen.findByText(/la IA no está disponible/);
  });
});
