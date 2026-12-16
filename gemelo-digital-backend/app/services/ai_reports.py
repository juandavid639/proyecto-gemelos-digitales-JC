"""Textos generados con IA a partir de los datos del Gemelo:

- Resumen semanal de un curso (para el tablero docente), guardado 24 h.
- Informe del semestre para coordinadores (qué profesores necesitan apoyo),
  como máximo uno por semana.

Los dos se generan en segundo plano: el endpoint responde al instante con el
estado y el navegador vuelve a consultar.
- Borradores de alertas tempranas por correo (solo los envía un administrador).
- Contexto y prompt del asistente para estudiantes (solo sus propios datos).

Todo pasa por el mismo cliente y fallback que el asistente del curso.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from app.services import ai_store, job_lease
from app.services import course_assistant as ca
from app.services.assistant_privacy import Pseudonymizer

logger = logging.getLogger("uvicorn.error")

WEEKLY_TTL_S = 24 * 3600.0
REPORT_TTL_S = 7 * 24 * 3600.0   # un informe por semana (por período y usuario)
JOB_ERROR_TTL_S = 120.0          # un fallo reciente se informa en vez de reintentar en bucle
ALERTS_MAX_COURSES = 40
ALERTS_CONCURRENCY = 3


async def generate_text(client, params: Dict[str, Any], *, kind: str, ou: Any) -> Tuple[str, Dict[str, Any]]:
    """Texto completo de una llamada (streaming por debajo para no chocar con
    timeouts). Lanza RuntimeError si Claude declina."""
    async with client.beta.messages.stream(**params) as stream:
        final = await stream.get_final_message()
    usage = ca.log_usage(kind, ou, final)
    if final.stop_reason == "refusal":
        raise RuntimeError("refusal")
    text = "".join(getattr(b, "text", "") for b in final.content if getattr(b, "type", None) == "text")
    return text.strip(), usage


def restore(pseudo: Pseudonymizer, text: str) -> str:
    r = pseudo.restorer()
    return r.feed(text) + r.flush()


#|---------- Generación en segundo plano ----------|
# Los textos largos (resumen semanal, informe) se generan fuera de la solicitud
# HTTP: el endpoint responde al instante {"status": "generating"} y el navegador
# vuelve a consultar hasta {"status": "ready"}. Así ninguna solicitud espera
# decenas de segundos en el balanceador (latencia p95 / límite de 60 s del ALB).
_JOBS: Dict[Tuple[str, str], "asyncio.Task[Any]"] = {}
_JOB_ERRORS: Dict[Tuple[str, str], Tuple[float, str]] = {}


def clear_jobs() -> None:
    for task in _JOBS.values():
        task.cancel()
    _JOBS.clear()
    _JOB_ERRORS.clear()


def job_running(kind: str, key: str) -> bool:
    task = _JOBS.get((kind, key))
    return bool(task and not task.done())


def recent_job_error(kind: str, key: str, *, clock=time.monotonic) -> Optional[str]:
    hit = _JOB_ERRORS.get((kind, key))
    if hit and (clock() - hit[0]) < JOB_ERROR_TTL_S:
        return hit[1]
    return None


async def job_active(kind: str, key: str) -> bool:
    """¿Hay una generación en curso en ESTA tarea o en cualquier otra?"""
    if job_running(kind, key):
        return True
    st = await asyncio.to_thread(job_lease.state, kind, key)
    return bool(st and st["status"] == "generating")


async def job_error(kind: str, key: str) -> Optional[str]:
    """Error reciente de la última generación (de esta tarea o de otra)."""
    local = recent_job_error(kind, key)
    if local:
        return local
    st = await asyncio.to_thread(job_lease.state, kind, key)
    if st and st["status"] == "error" and st.get("updated_at"):
        age = (datetime.utcnow() - st["updated_at"]).total_seconds()
        if age < JOB_ERROR_TTL_S:
            return st.get("error") or "No se pudo generar."
    return None


async def start_job(kind: str, key: str, factory, *, clock=time.monotonic) -> None:
    """Lanza `factory()` en segundo plano si nadie (ninguna tarea) lo está
    generando: la reserva en Postgres (job_lease) evita generaciones dobles."""
    if job_running(kind, key):
        return
    if not await asyncio.to_thread(job_lease.claim, kind, key):
        return  # otra tarea lo está generando
    _JOB_ERRORS.pop((kind, key), None)

    async def runner():
        error: Optional[str] = None
        try:
            await factory()
        except asyncio.CancelledError:
            error = "Generación cancelada."
            raise
        except Exception as e:  # noqa: BLE001
            logger.warning("ai job %s/%s fallo: %s", kind, key, e)
            error = ca.error_message(e)
            _JOB_ERRORS[(kind, key)] = (clock(), error)
        finally:
            _JOBS.pop((kind, key), None)
            await asyncio.to_thread(job_lease.finish, kind, key, error)

    _JOBS[(kind, key)] = asyncio.create_task(runner())


def _status(doc: Optional[Dict[str, Any]], status: str, **extra) -> Dict[str, Any]:
    return {**(doc or {}), "status": status, **extra}


#|---------- Resumen semanal del curso ----------|
WEEKLY_INSTRUCTION = """Redacta el resumen semanal de este curso para el profesor, en Markdown sencillo y máximo 220 palabras, con estas partes:
1. **Estado general**: 2 o 3 frases con las cifras clave (desempeño promedio, cobertura, distribución de riesgo).
2. **A quién priorizar**: hasta 5 estudiantes, cada uno con su cifra y una acción concreta. Si nadie está en riesgo, dilo y menciona a quienes conviene seguir de cerca.
3. **Actividad docente pendiente**: cortes sin reportar, entregas sin calificar o poco contenido, si los datos lo muestran.
4. **Recomendación de la semana**: una sola acción concreta.
No inventes datos y no uses tablas."""


async def generate_weekly_summary(src, svc, ou: int, *, user_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Redacta y guarda el resumen semanal del curso."""
    from app.config import settings

    ctx = await ca.build_course_context(src, svc, ou, pseudonymize=ca.pseudonymize_enabled())
    params = ca.build_request(ctx.text, [], WEEKLY_INSTRUCTION, settings.assistant_model, max_tokens=4000)
    params["tool_choice"] = {"type": "none"}  # mismo prefijo que el chat (caché compartida), sin herramientas
    text, usage = await generate_text(ca.get_client(), params, kind="ai_weekly", ou=ou)
    content = restore(ctx.pseudo, text)
    return await asyncio.to_thread(
        ai_store.save_document, "course_weekly", str(int(ou)), content,
        meta={"usage": usage}, model=settings.assistant_model, created_by=user_id,
    )


async def weekly_summary(src, svc, ou: int, *, refresh: bool = False, user_id: Optional[str] = None) -> Dict[str, Any]:
    """Estado del resumen semanal: "ready" (guardado y vigente), "generating"
    (en curso; trae el anterior si existe) o "error". Nunca espera a la IA."""
    key = str(int(ou))
    doc = await asyncio.to_thread(ai_store.get_document, "course_weekly", key)
    # Primero el trabajo en curso: al regenerar, el resumen anterior sigue
    # "vigente" y devolverlo como listo cortaría la espera del navegador.
    if await job_active("course_weekly", key):
        return _status(doc, "generating")
    if not refresh and ai_store.is_fresh(doc, WEEKLY_TTL_S):
        return _status(doc, "ready")
    err = await job_error("course_weekly", key)
    if err and not refresh:
        return _status(doc, "error", message=err)
    await start_job("course_weekly", key, lambda: generate_weekly_summary(src, svc, ou, user_id=user_id))
    return _status(doc, "generating")


#|---------- Informe del semestre (coordinación) ----------|
def course_row(course: Dict[str, Any], summary: Dict[str, Any]) -> Dict[str, Any]:
    """Métricas planas de un curso para el informe (sin nombres de estudiantes)."""
    def ok(sec):
        return sec if isinstance(sec, dict) and "error" not in sec else None

    risk = ok(summary.get("risk")) or {}
    gr = ok(summary.get("gradeReporting")) or {}
    content = ok(summary.get("content")) or {}
    backlog = ok(summary.get("gradingBacklog")) or {}
    final = ok(summary.get("finalGrade")) or {}
    cortes = [
        {"corte": c.get("period"), "estado": c.get("status"), "pctConNota": c.get("pct")}
        for c in (gr.get("cortes") or []) if isinstance(c, dict)
    ]
    teachers = summary.get("teachers") if isinstance(summary.get("teachers"), list) else []
    return {
        "curso": course.get("name"),
        "profesores": [{"nombre": t.get("name"), "ultimoAcceso": t.get("lastAccess")} for t in teachers],
        "estudiantes": risk.get("studentsCount"),
        "desempenoPromedioPct": risk.get("avgCurrentPerformancePct"),
        "coberturaPromedioPct": risk.get("avgCoveragePct"),
        "enRiesgo": len(risk.get("studentsAtRisk") or []) if risk else None,
        "usaCortes": gr.get("usesCortes"),
        "cortes": cortes,
        "temasPublicados": content.get("topics"),
        "entregasSinCalificar": backlog.get("pending"),
        "diasEntregaMasAntigua": backlog.get("oldestPendingDays"),
        "notaFinalCalculada": {
            "promedioPct": final.get("avgPct"),
            "estudiantesConNota": final.get("studentsWithGrade"),
            "estudiantes": final.get("studentsTotal"),
            "distribucion": final.get("distribution"),
            "publicadas": final.get("released"),
        } if final.get("available") else None,
    }


#|---------- Contexto compacto del informe ----------|
# El informe recibía un JSON con TODOS los cursos del semestre (~195k tokens
# de entrada). Ahora las cifras globales se calculan aquí y a la IA solo van
# los cursos que necesitan atención y una muestra de los mejores, en una tabla
# TSV (encabezado una sola vez).
REPORT_MAX_ATTENTION = 40
REPORT_TOP_GOOD = 10
_CORTE_SHORT = {"publicado": "pub", "parcial": "parc", "pendiente": "pend", "vencido_sin_reporte": "VENC"}


def _days_since(iso: Any) -> Optional[int]:
    from datetime import timezone
    if not iso:
        return None
    try:
        dt = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return max(0, (datetime.now(timezone.utc) - dt).days)


def _attention_score(r: Dict[str, Any]) -> float:
    """Cuánto necesita atención un curso (0 = nada)."""
    score = 0.0
    score += 3 * sum(1 for c in r.get("cortes") or [] if c.get("estado") == "vencido_sin_reporte")
    days = r.get("diasEntregaMasAntigua") or 0
    if days > 7:
        score += 1 + min(days, 60) / 15
    n = r.get("estudiantes") or 0
    if n and (r.get("enRiesgo") or 0) / n >= 0.3:
        score += 2
    final = (r.get("notaFinalCalculada") or {}).get("promedioPct")
    perf = final if final is not None else r.get("desempenoPromedioPct")
    if perf is not None and perf < 60:
        score += 2
    return score


def _fmt(v: Any) -> str:
    if v is None:
        return "-"
    if isinstance(v, float):
        return f"{v:.0f}"
    return str(v).replace("\t", " ").replace("\n", " ")


def _tsv_row(r: Dict[str, Any]) -> str:
    profs = "; ".join(
        f"{p.get('nombre') or '?'} ({_fmt(_days_since(p.get('ultimoAcceso')))}d)" for p in r.get("profesores") or []
    ) or "-"
    cortes = " ".join(f"{c.get('corte')}:{_CORTE_SHORT.get(c.get('estado'), c.get('estado'))}" for c in r.get("cortes") or []) or "-"
    final = r.get("notaFinalCalculada") or {}
    return "\t".join(_fmt(x) for x in (
        r.get("curso"), profs, r.get("estudiantes"), r.get("desempenoPromedioPct"), r.get("enRiesgo"), cortes,
        r.get("entregasSinCalificar"), r.get("diasEntregaMasAntigua"), final.get("promedioPct"),
        f"{_fmt(final.get('estudiantesConNota'))}/{_fmt(final.get('estudiantes'))}" if final else None,
        final.get("publicadas") if final else None,
    ))


_TSV_HEADER = "curso\tprofesores (días desde su último acceso)\testudiantes\tdesempeño%\tenRiesgo\tcortes\tentregasSinCalificar\tdíasEntregaMásAntigua\tnotaFinal%\tconNotaFinal\tfinalesPublicadas"


def semester_context(semester: Dict[str, Any], rows: List[Dict[str, Any]], pending: int) -> str:
    """Texto del contexto: panorama calculado + tabla de cursos relevantes."""
    students = sum(r.get("estudiantes") or 0 for r in rows)
    perf_w = [(r["desempenoPromedioPct"], r.get("estudiantes") or 0) for r in rows if r.get("desempenoPromedioPct") is not None]
    finals = [r["notaFinalCalculada"] for r in rows if r.get("notaFinalCalculada")]
    final_w = [(f["promedioPct"], f.get("estudiantesConNota") or 0) for f in finals if f.get("promedioPct") is not None]
    cortes = [c for r in rows for c in r.get("cortes") or []]
    dist = {"critico": 0, "observacion": 0, "solido": 0}
    for f in finals:
        for k in dist:
            dist[k] += int((f.get("distribucion") or {}).get(k) or 0)

    def wavg(pairs):
        tot = sum(w for _, w in pairs)
        return round(sum(v * w for v, w in pairs) / tot, 1) if tot else None

    panorama = {
        "semestre": {"codigo": semester.get("code"), "nombre": semester.get("name")},
        "cursosAnalizados": len(rows),
        "cursosSinDatosGuardados": pending,
        "estudiantes": students,
        "desempenoPromedioPct": wavg(perf_w),
        "estudiantesEnRiesgo": sum(r.get("enRiesgo") or 0 for r in rows),
        "cortes": {
            "total": len(cortes),
            "publicados": sum(1 for c in cortes if c.get("estado") == "publicado"),
            "vencidosSinReporte": sum(1 for c in cortes if c.get("estado") == "vencido_sin_reporte"),
        },
        "entregasSinCalificar": sum(r.get("entregasSinCalificar") or 0 for r in rows),
        "cursosConNotaFinal": len(finals),
        "notaFinalPromedioPct": wavg(final_w),
        "notaFinalDistribucion": dist,
    }
    ranked = sorted(rows, key=_attention_score, reverse=True)
    attention = [r for r in ranked if _attention_score(r) > 0][:REPORT_MAX_ATTENTION]
    good_pool = [r for r in rows if _attention_score(r) == 0 and (r.get("estudiantes") or 0) > 0]
    good = sorted(
        good_pool,
        key=lambda r: ((r.get("notaFinalCalculada") or {}).get("promedioPct") or r.get("desempenoPromedioPct") or 0),
        reverse=True,
    )[:REPORT_TOP_GOOD]
    parts = [
        "<panorama>", json.dumps(panorama, ensure_ascii=False, separators=(",", ":")), "</panorama>",
        f"<cursos_que_necesitan_atencion total=\"{sum(1 for r in rows if _attention_score(r) > 0)}\" mostrados=\"{len(attention)}\">",
        _TSV_HEADER, *(_tsv_row(r) for r in attention), "</cursos_que_necesitan_atencion>",
        f"<cursos_destacados mostrados=\"{len(good)}\">", _TSV_HEADER, *(_tsv_row(r) for r in good), "</cursos_destacados>",
    ]
    return "\n".join(parts)


REPORT_SYSTEM = """Eres el asistente de coordinación académica del Visor de desempeño estudiantil de CESA. Con los datos de <datos_del_semestre> redactas informes para coordinadores. Trae: <panorama> (cifras globales ya calculadas: úsalas tal cual, no las recalcules), <cursos_que_necesitan_atencion> y <cursos_destacados>, tablas separadas por tabuladores con encabezado. En la columna cortes, "1:pub 2:VENC" significa corte 1 publicado y corte 2 vencido sin reporte (pub = publicado, parc = parcial, pend = pendiente, VENC = vencido sin reporte). "-" = sin dato.

- Los porcentajes van de 0 a 100; la nota sobre 10 es el porcentaje dividido entre 10.
- El corte vencido sin reporte es el estado más grave.
- La nota final (notaFinal%) es la "Calificación final calculada" del libro de calificaciones de Brightspace (promedio en %, cuántos estudiantes la tienen, distribución crítico <50% / observación 50-70% / sólido >=70% y cuántas están publicadas). Es la referencia principal del resultado del curso; si es null, el curso no tiene calificación final configurada.
- Un valor null significa que no hay dato; no lo trates como cero.
- Basa cada afirmación en los datos, con cifras; nunca inventes cursos, profesores ni números.
- No escribas nombres internos de los datos (como `usaCortes`, `datosDe` o `null`); explícalos con palabras ("no usa cortes", "sin dato").
- Tono profesional y constructivo: se trata de apoyar a los profesores, no de señalarlos."""

REPORT_INSTRUCTION = """Redacta el informe del semestre para la coordinación, en Markdown (encabezados ##, listas; sin tablas), con:
## Panorama general
Cifras clave del semestre: cursos analizados, desempeño promedio, estudiantes en riesgo, cortes publicados y vencidos, entregas sin calificar.
## Profesores que necesitan apoyo
Los casos más importantes primero. Para cada uno: curso, qué muestran los datos (con cifras) y una acción de apoyo concreta.
## Cursos con riesgo académico alto
Cursos con más estudiantes en riesgo o desempeño bajo, y qué conviene hacer.
## Buenas prácticas para destacar
Cursos o profesores con buen desempeño y reporte al día.
## Próximos pasos
3 a 5 acciones para la coordinación esta semana.
Máximo unas 700 palabras."""


def report_rows(courses: List[Dict[str, Any]], summaries: Dict[str, Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], int]:
    rows, pending = [], 0
    for c in courses:
        s = summaries.get(str(c.get("id")))
        if not isinstance(s, dict) or s.get("pending") or s.get("error"):
            pending += 1
            continue
        rows.append(course_row(c, s))
    return rows, pending


async def generate_semester_report(
    semester: Dict[str, Any], rows: List[Dict[str, Any]], pending: int, *, scope_key: str, user_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Redacta y guarda el informe del semestre."""
    from app.config import settings

    text_ctx = semester_context(semester, rows, pending)
    params = ca.build_request(
        "", [], REPORT_INSTRUCTION, settings.assistant_model,
        system_prompt=REPORT_SYSTEM, tools=False, max_tokens=8000, effort="medium",
    )
    # Sin caché de prompts: el informe no se repite en minutos y escribir en caché cuesta 25% más.
    params["system"][1] = {"type": "text", "text": f"<datos_del_semestre>\n{text_ctx}\n</datos_del_semestre>"}
    text, usage = await generate_text(ca.get_client(), params, kind="ai_semester_report", ou=semester.get("id"))
    return await asyncio.to_thread(
        ai_store.save_document, "semester_report", scope_key, text,
        meta={"usage": usage, "courses": len(rows), "pending": pending}, model=settings.assistant_model, created_by=user_id,
    )


def next_available(doc: Optional[Dict[str, Any]]) -> Optional[str]:
    from datetime import datetime, timedelta

    try:
        return (datetime.fromisoformat(doc["generatedAt"]) + timedelta(seconds=REPORT_TTL_S)).isoformat()
    except (TypeError, KeyError, ValueError):
        return None


async def semester_report(
    semester: Dict[str, Any],
    courses: List[Dict[str, Any]],
    summaries: Dict[str, Dict[str, Any]],
    *,
    scope_key: str,
    refresh: bool = False,
    user_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Estado del informe del semestre. Se genera como máximo UNA vez por
    semana por período y usuario: mientras el último tenga menos de 7 días se
    devuelve ese (aunque pidan regenerar) con `nextAvailableAt`."""
    doc = await asyncio.to_thread(ai_store.get_document, "semester_report", scope_key)
    if ai_store.is_fresh(doc, REPORT_TTL_S):
        return _status(doc, "ready", nextAvailableAt=next_available(doc), limited=bool(refresh))
    if await job_active("semester_report", scope_key):
        return _status(None, "generating")
    err = await job_error("semester_report", scope_key)
    if err and not refresh:
        return _status(None, "error", message=err)
    rows, pending = report_rows(courses, summaries)
    if not rows:
        return {"status": "error", "content": None, "pendingCourses": pending, "error": "sin_datos"}
    await start_job(
        "semester_report", scope_key,
        lambda: generate_semester_report(semester, rows, pending, scope_key=scope_key, user_id=user_id),
    )
    return _status(None, "generating", pendingCourses=pending)


#|---------- Alertas tempranas (borradores; las envía el administrador) ----------|
ALERT_SYSTEM = """Redactas correos breves de alerta temprana para profesores de CESA, en español, con tono cordial y profesional. Usas solo los datos de <datos_del_curso>. Los estudiantes aparecen con alias (E-001…): escríbelos exactamente así, el sistema los cambia por el nombre real."""

ALERT_INSTRUCTION = """Redacta el correo de alerta temprana para el profesor de este curso:
- Saludo breve.
- Qué estudiantes conviene priorizar esta semana (máximo 6), cada uno con su cifra (desempeño, cobertura o entregas vencidas) y una acción sugerida.
- Si hay cortes sin reportar o entregas sin calificar, menciónalo con tacto.
- Cierre ofreciendo apoyo de la coordinación.
Máximo 220 palabras, texto plano con viñetas "-". Si ningún estudiante está en riesgo ni hay pendientes docentes, responde con asunto vacío."""

ALERT_SCHEMA = {
    "type": "object",
    "properties": {
        "asunto": {"type": "string"},
        "cuerpo": {"type": "string"},
    },
    "required": ["asunto", "cuerpo"],
    "additionalProperties": False,
}


async def alert_draft(src, svc, course: Dict[str, Any], *, user_id: Optional[str] = None) -> Dict[str, Any]:
    from app.config import settings

    ou = int(course["id"])
    ctx = await ca.build_course_context(src, svc, ou, pseudonymize=True)
    summary = ctx.data.get("resumenDocente") or {}
    teachers = summary.get("teachers") if isinstance(summary.get("teachers"), list) else []
    recipients = [t.get("email") for t in teachers if isinstance(t, dict) and t.get("email")]
    params = ca.build_request(
        ctx.text, [], ALERT_INSTRUCTION, settings.assistant_model,
        system_prompt=ALERT_SYSTEM, tools=False, max_tokens=3000,
    )
    params["output_config"] = {"effort": "low", "format": {"type": "json_schema", "schema": ALERT_SCHEMA}}
    text, usage = await generate_text(ca.get_client(), params, kind="ai_alert", ou=ou)
    try:
        parsed = json.loads(text)
    except ValueError:
        parsed = {"asunto": "", "cuerpo": text}
    draft = {
        "orgUnitId": ou,
        "course": course.get("name"),
        "recipients": recipients,
        "teachers": [t.get("name") for t in teachers if isinstance(t, dict)],
        "subject": restore(ctx.pseudo, str(parsed.get("asunto") or "")).strip(),
        "body": restore(ctx.pseudo, str(parsed.get("cuerpo") or "")).strip(),
    }
    draft["skip"] = not draft["subject"]
    await asyncio.to_thread(
        ai_store.save_document, "alert_draft", str(ou), json.dumps(draft, ensure_ascii=False),
        meta={"usage": usage}, model=settings.assistant_model, created_by=user_id,
    )
    return draft


async def alert_drafts(src, svc, courses: List[Dict[str, Any]], *, user_id: Optional[str] = None) -> List[Dict[str, Any]]:
    sem = asyncio.Semaphore(ALERTS_CONCURRENCY)

    async def one(c):
        async with sem:
            try:
                return await alert_draft(src, svc, c, user_id=user_id)
            except Exception as e:  # noqa: BLE001
                logger.warning("ai_alert ou=%s fallo: %s", c.get("id"), e)
                return {"orgUnitId": int(c["id"]), "course": c.get("name"), "error": ca.error_message(e)}

    return list(await asyncio.gather(*(one(c) for c in courses[:ALERTS_MAX_COURSES])))


#|---------- Asistente para estudiantes ----------|
STUDENT_SYSTEM = """Eres el asistente académico del Visor de desempeño estudiantil de CESA y hablas directamente con UN estudiante sobre SU desempeño en un curso, usando solo los datos de <datos_del_curso> (son únicamente sus datos).

- Los porcentajes van de 0 a 100; la nota sobre 10 es el porcentaje dividido entre 10 (72% = 7.2).
- "Cobertura" es cuánto del peso evaluativo del curso ya tiene nota; lo que falta todavía puede cambiar el resultado.
- Responde en español, de tú, con tono cercano y motivador pero honesto. Por defecto en pocas líneas.
- Da recomendaciones concretas: qué entregas priorizar, qué temas o resultados de aprendizaje reforzar, cuándo hablar con el profesor.
- No inventes notas, fechas ni ítems; si un dato no está, dilo y sugiere preguntarle al profesor.
- No tienes datos de otros estudiantes ni comparas con compañeros.
- Usa Markdown sencillo (negritas, listas cortas), sin tablas.
- Solo hablas de este curso y de cómo mejorar en él."""


def _trim_student_twin(twin: Dict[str, Any]) -> Dict[str, Any]:
    keep = ("summary", "macroUnits", "units", "gradebook", "projection", "prescription")
    return {k: twin.get(k) for k in keep if isinstance(twin, dict) and twin.get(k) is not None}


_STUDENT_CTX: Dict[Tuple[int, int], Tuple[float, str]] = {}


async def student_context(svc, ou: int, user_id: int, *, clock=time.monotonic) -> str:
    """Datos del estudiante para su asistente, cacheados 10 min (el gemelo trae
    marcas de tiempo que cambian en cada cálculo y romperían la caché de prompts)."""
    key = (int(ou), int(user_id))
    hit = _STUDENT_CTX.get(key)
    if hit and (clock() - hit[0]) < ca.CONTEXT_TTL_S:
        return hit[1]
    text = await _build_student_context(svc, ou, user_id)
    if len(_STUDENT_CTX) >= 500:
        _STUDENT_CTX.clear()
    _STUDENT_CTX[key] = (clock(), text)
    return text


async def _build_student_context(svc, ou: int, user_id: int) -> str:
    info, twin = await asyncio.gather(
        ca._safe(svc.bs.get_course_info(int(ou)), "la información del curso", ou),
        ca._safe(svc.build_gemelo(int(ou), int(user_id)), "tu desempeño", ou),
    )
    info = info if isinstance(info, dict) else {}
    data = {
        "curso": {"nombre": info.get("Name"), "codigo": info.get("Code"), "inicio": info.get("StartDate"), "fin": info.get("EndDate")},
        "miDesempeno": _trim_student_twin(twin) if isinstance(twin, dict) and "error" not in twin else twin,
    }
    return json.dumps(data, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":"))
