"""Asistente IA del curso: responde preguntas del profesor/coordinador sobre
UN curso con la API de Claude, usando los datos que el Gemelo ya calcula.

Diseño:
  - El contexto del curso se arma en el backend (nunca se confía en datos del
    navegador): overview (DB-first), resumen de actividad docente (guardado en
    Postgres por la vista de coordinador) y métricas por estudiante (snapshots).
  - El contexto se serializa de forma determinista y se cachea 10 min por curso
    para que los bytes no cambien entre preguntas: así la caché de prompts de
    Claude lo reutiliza y las preguntas siguientes cuestan ~10% de la primera.
  - Los estudiantes viajan seudonimizados (alias E-001…) y la respuesta se
    restaura con los nombres reales antes de llegar al navegador.
  - Lo caro o largo (detalle de un estudiante, resultados de aprendizaje) se
    consulta con herramientas solo cuando la pregunta lo necesita.
  - La respuesta se emite como eventos SSE ({"type": "text"|"status"|"done"|"refusal"|"error"}).
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

from app.services.assistant_privacy import AliasRestorer, NoopPseudonymizer, Pseudonymizer, names_from_students
from app.services.assistant_tools import TOOL_STATUS, TOOLS, CourseTools

logger = logging.getLogger("uvicorn.error")

#|---------- Parámetros ----------|
CONTEXT_TTL_S = 600.0          # contexto del curso reutilizado 10 min
CONTEXT_CACHE_MAX = 200
MAX_TOKENS = 2000              # tope de la respuesta (chat: respuestas cortas y rápidas)
EFFORT = "low"                 # chat: esfuerzo bajo es suficiente y más barato
MAX_TOOL_ROUNDS = 2            # vueltas de herramientas por pregunta
HISTORY_MAX_TURNS = 12
HISTORY_MAX_CHARS = 4000
QUESTION_MAX_CHARS = 2000
FALLBACK_BETA = "server-side-fallback-2026-07-01"

SYSTEM_PROMPT = """Eres el asistente del Visor de desempeño estudiantil de CESA (Colegio de Estudios Superiores de Administración). Ayudas a profesores y coordinadores a entender el estado de UN curso a partir de los datos que vienen en <datos_del_curso> y de tus herramientas.

Cómo leer los datos:
- Los porcentajes de desempeño van de 0 a 100. La nota equivalente sobre 10 es el porcentaje dividido entre 10 (72% = 7.2).
- La NOTA de cada estudiante es `notaFinalPct` (Calificación final calculada de Brightspace); `desempenoPct` es solo el promedio de lo ya calificado. Si `notaFinalPct` es null, usa `desempenoPct` y dilo. La nota mínima aprobatoria es 6.0 (60%). El campo `riesgo` ya viene calculado con los umbrales del curso.
- Umbrales de riesgo: desempeño por debajo de `thresholds.critical` es riesgo alto (crítico); por debajo de `thresholds.watch` es riesgo medio (observación); por encima, sólido.
- "Cobertura" es el porcentaje del peso evaluativo del curso que ya tiene nota.
- `resumenDocente` describe la actividad del profesor: reporte de notas por corte (estado "publicado", "parcial", "pendiente" o "vencido_sin_reporte"), contenido publicado, actividades creadas y entregas sin calificar.
- `resumenDocente.finalGrade` es la "Calificación final calculada" de Brightspace para los estudiantes del curso: promedio (%), cuántos la tienen, mínimo y máximo, distribución crítico/observación/sólido y cuántas están publicadas (`released`). Si `available` es false, el curso no tiene calificación final configurada.
- Una sección con "error" significa que ese dato no se pudo leer de Brightspace; no lo trates como cero.
- Si `resumenDocente` trae "sinDatos", todavía no hay resumen de actividad docente guardado: dilo así y sugiere abrir el Panel de coordinación para generarlo.
- Por privacidad, los estudiantes pueden aparecer con un alias como E-001. Escribe el alias exactamente así (el sistema lo cambia por el nombre real al mostrar tu respuesta) y nunca intentes adivinar el nombre.

Herramientas:
- `detalle_estudiante`: notas por ítem, pendientes, resultados de aprendizaje, proyección y ruta sugerida de UN estudiante. Úsala solo si preguntan por alguien en particular y el dato no está en `estudiantes`.
- `resultados_aprendizaje`: desempeño y cobertura por resultado de aprendizaje (RA) del curso.
- Para listas, rankings o comparaciones de estudiantes (riesgo, notas bajas, quién va mejor) usa SOLO las métricas de `estudiantes`; nunca pidas el detalle de varios estudiantes.
- Si con los datos del contexto basta, responde sin herramientas. Como máximo 3 consultas por pregunta.

Cómo responder:
- En español, breve y al grano: por defecto máximo 100 palabras (una frase de respuesta y hasta 4 viñetas). Extiéndete solo si piden explícitamente un informe o más detalle.
- Empieza directamente con la respuesta: sin saludos, sin repetir la pregunta, sin introducciones ni conclusiones de cortesía.
- Incluye solo lo que responde la pregunta y lo que el profesor puede accionar; omite datos de contexto que no cambian la decisión.
- Si la lista es larga, muestra los 3 a 5 casos más relevantes con una sola cifra clave cada uno y di cuántos hay en total.
- Recomendaciones: como máximo 2, de una línea cada una.
- Basa cada afirmación en los datos. Si un dato no está, dilo y sugiere dónde revisarlo en el tablero; nunca inventes nombres, notas ni fechas.
- Cuando nombres estudiantes, incluye la cifra que justifica la mención (por ejemplo, desempeño y cobertura).
- Si te piden recomendaciones, que sean acciones concretas que el profesor pueda hacer en Brightspace o con sus estudiantes.
- Usa Markdown sencillo: negritas y listas cortas. Sin tablas ni encabezados grandes.
- No menciones los nombres internos de los datos (como `resumenDocente` o `courseGradebook`); habla en términos del tablero ("resumen del curso", "actividad docente", "estudiantes").
- Solo hablas de este curso y del uso del tablero; si te preguntan otra cosa, indícalo con amabilidad."""


#|---------- Contexto del curso ----------|
@dataclass
class CourseContext:
    text: str                                   # JSON enviado a Claude (seudonimizado)
    students: List[Dict[str, Any]] = field(default_factory=list)  # métricas con nombres reales
    pseudo: Pseudonymizer = field(default_factory=NoopPseudonymizer)
    data: Dict[str, Any] = field(default_factory=dict)            # contexto sin seudonimizar


_CONTEXT_CACHE: Dict[Tuple[int, bool], Tuple[float, CourseContext]] = {}


def clear_context_cache() -> None:
    _CONTEXT_CACHE.clear()


def _student_metrics_sync(org_unit_id: int) -> List[Dict[str, Any]]:
    """Métricas por estudiante activo desde los snapshots de Postgres."""
    from sqlalchemy import select

    from app.db.models import Enrollment, Student, StudentCourseMetricSnapshot
    from app.db.session import SessionLocal

    db = SessionLocal()
    try:
        rows = db.execute(
            select(StudentCourseMetricSnapshot)
            .join(
                Enrollment,
                (Enrollment.org_unit_id == StudentCourseMetricSnapshot.org_unit_id)
                & (Enrollment.brightspace_user_id == StudentCourseMetricSnapshot.brightspace_user_id),
            )
            .where(
                StudentCourseMetricSnapshot.org_unit_id == org_unit_id,
                Enrollment.is_active.is_(True),
            )
        ).scalars().all()
        ids = [r.brightspace_user_id for r in rows]
        names = {
            s.brightspace_user_id: s.display_name
            for s in db.execute(select(Student).where(Student.brightspace_user_id.in_(ids))).scalars().all()
        } if ids else {}
        out = [
            {
                "nombre": names.get(r.brightspace_user_id) or f"Estudiante {r.brightspace_user_id}",
                "userId": r.brightspace_user_id,
                "desempenoPct": r.current_performance_pct,
                "coberturaPct": r.coverage_pct,
                "itemsCalificados": r.graded_items_count,
                "itemsTotales": r.total_items_count,
                "vencidosSinEntregar": r.overdue_count,
                "abiertos": r.open_count,
                "riesgo": r.risk_level,
            }
            for r in rows
        ]
        out.sort(key=lambda s: str(s["nombre"]).lower())
        return out
    finally:
        db.close()


SUMMARY_PENDING_NOTE = (
    "Aún no hay resumen de actividad docente guardado para este curso; "
    "se genera al abrir el Panel de coordinación."
)


def _trim_summary(summary: Dict[str, Any]) -> Dict[str, Any]:
    """Quita del resumen docente los metadatos de caché (cambian sin que
    cambien los datos) y explica cuando todavía no hay resumen guardado."""
    if (summary or {}).get("pending"):
        return {"sinDatos": SUMMARY_PENDING_NOTE}
    return {k: v for k, v in (summary or {}).items() if k not in {"fromCache", "cacheSource", "stale"}}


def _trim_overview(ov: Dict[str, Any]) -> Dict[str, Any]:
    keep = (
        "studentsCount", "courseGradebook", "globalRiskDistribution", "performanceBands",
        "thresholds", "alerts", "studentsAtRisk", "macroCompetencies", "lastSyncAt",
    )
    return {k: ov[k] for k in keep if isinstance(ov, dict) and k in ov}


def _student_names(context: Dict[str, Any]) -> List[str]:
    """Nombres de estudiantes en cualquier parte del contexto (para seudonimizar)."""
    names = names_from_students(context.get("estudiantes"))
    risk_lists = [
        (context.get("resumenCurso") or {}).get("studentsAtRisk"),
        ((context.get("resumenDocente") or {}).get("risk") or {}).get("studentsAtRisk"),
    ]
    for lst in risk_lists:
        for s in lst if isinstance(lst, list) else []:
            if isinstance(s, dict):
                names += [s.get(k) for k in ("displayName", "name", "nombre") if s.get(k)]
    return names


def _risk_students(context: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Estudiantes de las listas de riesgo ({nombre, userId}): respaldo para
    `detalle_estudiante` cuando el curso aún no tiene métricas sincronizadas."""
    out: Dict[Any, Dict[str, Any]] = {}
    risk_lists = [
        (context.get("resumenCurso") or {}).get("studentsAtRisk"),
        ((context.get("resumenDocente") or {}).get("risk") or {}).get("studentsAtRisk"),
    ]
    for lst in risk_lists:
        for s in lst if isinstance(lst, list) else []:
            if not isinstance(s, dict) or s.get("userId") is None:
                continue
            name = next((s.get(k) for k in ("displayName", "name", "nombre") if s.get(k)), None)
            if name:
                out.setdefault(s["userId"], {"nombre": name, "userId": s["userId"]})
    return list(out.values())


async def _with_final_grades(svc, ou: int, students: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Añade la nota final de Brightspace (la que ve el profesor en el
    listado) y recalcula el riesgo con ella y los umbrales del curso."""
    from app.services.risk_utils import risk_from_pct
    from app.services.scale_utils import course_thresholds

    thr = course_thresholds(ou)
    try:
        finals = await svc.final_grades_by_user(ou, [int(s["userId"]) for s in students if s.get("userId") is not None])
    except Exception as e:  # noqa: BLE001 — opcional
        logger.info("assistant ou=%s sin nota final: %s", ou, e)
        finals = None
    out = []
    for s in students:
        fg = (finals or {}).get(s.get("userId")) or {}
        nota = None if fg.get("pct") is None else round(float(fg["pct"]), 1)
        base = nota if nota is not None else s.get("desempenoPct")
        out.append({**s, "notaFinalPct": nota, "riesgo": risk_from_pct(base, thr)})
    return out


async def _safe(coro, label: str, ou: int):
    try:
        return await coro
    except Exception as e:  # noqa: BLE001 — cada fuente es opcional
        logger.warning("assistant ou=%s: %s no disponible (%s)", ou, label, e)
        return {"error": f"No se pudo leer {label}"}


def pseudonymize_enabled() -> bool:
    from app.config import settings

    return str(getattr(settings, "assistant_pseudonymize", "1")).strip().lower() not in {"0", "false", "no", "off"}


async def build_course_context(src, svc, ou: int, *, pseudonymize: bool = True, clock=time.monotonic) -> CourseContext:
    """Contexto del curso como JSON determinista (cacheado 10 min por curso)."""
    from app.services.coordinator_summary import get_course_summary

    key = (int(ou), bool(pseudonymize))
    now_m = clock()
    hit = _CONTEXT_CACHE.get(key)
    if hit and (now_m - hit[0]) < CONTEXT_TTL_S:
        return hit[1]

    ou_id = key[0]
    info, overview, summary, students = await asyncio.gather(
        _safe(svc.bs.get_course_info(ou_id), "la información del curso", ou_id),
        _safe(src.overview(ou_id), "el resumen del curso", ou_id),
        # Solo lo ya guardado: calcular el resumen docente aquí haría esperar
        # decenas de llamadas a Brightspace antes de la primera respuesta.
        _safe(get_course_summary(src, ou_id, cached_only=True), "el resumen docente", ou_id),
        _safe(asyncio.to_thread(_student_metrics_sync, ou_id), "las métricas por estudiante", ou_id),
    )
    info = info if isinstance(info, dict) else {}
    if isinstance(students, list) and students:
        students = await _with_final_grades(svc, ou_id, students)
    data = {
        "curso": {
            "orgUnitId": ou_id,
            "nombre": info.get("Name"),
            "codigo": info.get("Code"),
            "inicio": info.get("StartDate"),
            "fin": info.get("EndDate"),
        },
        "resumenCurso": _trim_overview(overview) if "error" not in (overview or {}) else overview,
        "resumenDocente": _trim_summary(summary) if isinstance(summary, dict) else summary,
        "estudiantes": students,
    }
    pseudo = Pseudonymizer(_student_names(data)) if pseudonymize else NoopPseudonymizer()
    sent = pseudo.obj(data)
    sent["curso"]["orgUnitId"] = ou_id  # el id del curso no es un dato personal
    text = json.dumps(sent, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":"))
    tool_students = students if isinstance(students, list) and students else _risk_students(data)
    ctx = CourseContext(text=text, students=tool_students, pseudo=pseudo, data=data)
    if len(_CONTEXT_CACHE) >= CONTEXT_CACHE_MAX:
        _CONTEXT_CACHE.clear()
    _CONTEXT_CACHE[key] = (now_m, ctx)
    return ctx


#|---------- Conversación ----------|
def sanitize_history(history: Optional[List[Dict[str, Any]]]) -> List[Dict[str, str]]:
    """Últimos turnos válidos, solo texto, empezando por un turno del usuario."""
    clean: List[Dict[str, str]] = []
    for turn in (history or [])[-HISTORY_MAX_TURNS:]:
        role = (turn or {}).get("role")
        content = (turn or {}).get("content")
        if role not in ("user", "assistant") or not isinstance(content, str) or not content.strip():
            continue
        clean.append({"role": role, "content": content.strip()[:HISTORY_MAX_CHARS]})
    while clean and clean[0]["role"] != "user":
        clean.pop(0)
    return clean


def build_request(
    context_text: str,
    history: List[Dict[str, str]],
    question: str,
    model: str,
    *,
    system_prompt: str = SYSTEM_PROMPT,
    tools: bool = True,
    max_tokens: int = MAX_TOKENS,
    effort: str = EFFORT,
) -> Dict[str, Any]:
    """Parámetros de la llamada a Claude. Prefijo estable (tools + system +
    datos del curso, con cache_control) y lo variable (historial + pregunta) al final."""
    params: Dict[str, Any] = {
        "model": model,
        "max_tokens": max_tokens,
        "system": [
            {"type": "text", "text": system_prompt},
            {
                "type": "text",
                "text": f"<datos_del_curso>\n{context_text}\n</datos_del_curso>",
                "cache_control": {"type": "ephemeral"},
            },
        ],
        "messages": history + [{"role": "user", "content": question.strip()[:QUESTION_MAX_CHARS]}],
        "output_config": {"effort": effort},
        "betas": [FALLBACK_BETA],
        "fallbacks": "default",
    }
    if tools:
        params["tools"] = TOOLS
    return params


def sse(payload: Dict[str, Any]) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


_client = None


def get_client():
    """Cliente async compartido (lee la key de Settings, cargada del .env/taskdef)."""
    global _client
    if _client is None:
        import anthropic

        from app.config import settings

        _client = anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key, timeout=90.0, max_retries=2)
    return _client


def error_message(exc: BaseException) -> str:
    import anthropic

    if isinstance(exc, anthropic.AuthenticationError):
        return "La API key de Anthropic no es válida. Revisa ANTHROPIC_API_KEY."
    if isinstance(exc, anthropic.PermissionDeniedError):
        return "La API key de Anthropic no tiene permiso para este modelo."
    if isinstance(exc, anthropic.RateLimitError):
        return "El asistente está recibiendo demasiadas consultas; intenta de nuevo en un minuto."
    if isinstance(exc, anthropic.BadRequestError):
        return "No se pudo procesar la pregunta (solicitud inválida)."
    if isinstance(exc, anthropic.APIStatusError):
        return "El servicio de IA no respondió correctamente; intenta de nuevo."
    if isinstance(exc, anthropic.APIConnectionError):
        return "No hay conexión con el servicio de IA; intenta de nuevo."
    return "Ocurrió un error inesperado en el asistente."


_error_message = error_message  # compatibilidad


def log_usage(kind: str, ou: Any, final) -> Dict[str, Any]:
    usage = getattr(final, "usage", None)
    data = {
        "model": getattr(final, "model", None),
        "stop": getattr(final, "stop_reason", None),
        "input": getattr(usage, "input_tokens", None),
        "cacheRead": getattr(usage, "cache_read_input_tokens", None),
        "cacheWrite": getattr(usage, "cache_creation_input_tokens", None),
        "output": getattr(usage, "output_tokens", None),
    }
    logger.info(
        "%s ou=%s model=%s stop=%s in=%s cache_read=%s cache_write=%s out=%s",
        kind, ou, data["model"], data["stop"], data["input"], data["cacheRead"], data["cacheWrite"], data["output"],
    )
    return data


def _valid_tool_input(name: str, tool_input: Any) -> bool:
    if not isinstance(tool_input, dict):
        return False
    if name == "detalle_estudiante":
        return isinstance(tool_input.get("estudiante"), str) and bool(tool_input["estudiante"].strip())
    return True


async def stream_answer(
    client,
    params: Dict[str, Any],
    *,
    ou: Any,
    tools: Optional[CourseTools] = None,
    restorer: Optional[AliasRestorer] = None,
    kind: str = "assistant",
) -> AsyncIterator[str]:
    """Emite la respuesta como eventos SSE, ejecutando las herramientas que
    Claude pida entre vueltas. Nunca lanza: los errores salen como
    {"type": "error"} para que el chat lo muestre."""
    messages = list(params["messages"])
    json_retries = 0
    try:
        for _round in range(MAX_TOOL_ROUNDS + 1):
            req = {**params, "messages": messages}
            if tools is None:
                req.pop("tools", None)
            try:
                async with client.beta.messages.stream(**req) as stream:
                    async for text in stream.text_stream:
                        out = restorer.feed(text) if restorer else text
                        if out:
                            yield sse({"type": "text", "text": out})
                    final = await stream.get_final_message()
            except ValueError:
                # Entrada de herramienta con JSON imposible de leer: se repite la vuelta (acotado).
                json_retries += 1
                if json_retries > 2:
                    raise
                continue
            log_usage(kind, ou, final)

            if final.stop_reason == "refusal":
                yield sse({"type": "refusal", "message": "El asistente no puede responder esa pregunta. Intenta reformularla."})
                return
            tool_uses = [b for b in final.content if getattr(b, "type", None) == "tool_use"]
            if final.stop_reason == "tool_use" and tool_uses and tools is not None:
                messages.append({"role": "assistant", "content": final.content})
                results = []
                for tu in tool_uses:
                    yield sse({"type": "status", "message": TOOL_STATUS.get(tu.name, "Consultando datos…")})
                    if _valid_tool_input(tu.name, tu.input):
                        content, is_error = await tools.run(tu.name, tu.input)
                    else:
                        content, is_error = "Entrada inválida: revisa los parámetros de la herramienta.", True
                    block = {"type": "tool_result", "tool_use_id": tu.id, "content": content}
                    if is_error:
                        block["is_error"] = True
                    results.append(block)
                messages.append({"role": "user", "content": results})
                continue

            if restorer:
                tail = restorer.flush()
                if tail:
                    yield sse({"type": "text", "text": tail})
            yield sse({"type": "done", "truncated": final.stop_reason == "max_tokens"})
            return
        yield sse({"type": "done", "truncated": True})
    except Exception as e:  # noqa: BLE001
        logger.warning("%s ou=%s fallo: %s", kind, ou, e)
        yield sse({"type": "error", "message": error_message(e)})
