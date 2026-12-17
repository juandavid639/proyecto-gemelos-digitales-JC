# app/api/gemelo_assistant.py
"""Asistente IA del curso (API de Claude). Se monta bajo /gemelo.

- POST /gemelo/course/{orgUnitId}/assistant  {question, history}
  Solo el profesor del curso o un administrador. Responde en streaming
  (text/event-stream) con eventos {"type": "text"|"status"|"done"|"refusal"|"error"}.
- POST /gemelo/course/{orgUnitId}/assistant/feedback  {question, answer, rating, comment}
  Guarda la valoración 👍/👎 de una respuesta para revisar la calidad.
- GET  /gemelo/course/{orgUnitId}/ai-summary?refresh=  resumen semanal (guardado 24 h).
- POST /gemelo/student/course/{orgUnitId}/assistant  asistente del portal (solo
  estudiantes del curso, solo con sus propios datos) y su /feedback.
"""
import asyncio
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.api.course_auth import require_course_member, require_course_staff
from app.api.gemelo_coordinator import _source_for
from app.api.gemelo_shared import get_service
from app.config import settings
from app.rate_limit import limiter
from app.services.quota import daily_quota
from app.services import ai_store
from app.services import course_assistant as ca
from app.services.assistant_tools import CourseTools
from app.services.gemelo_service import GemeloService

router = APIRouter()


class AssistantTurn(BaseModel):
    role: str
    content: str


class AssistantIn(BaseModel):
    question: str = Field(..., min_length=1, max_length=ca.QUESTION_MAX_CHARS)
    history: List[AssistantTurn] = Field(default_factory=list)


class FeedbackIn(BaseModel):
    question: str = Field(..., max_length=ca.QUESTION_MAX_CHARS)
    answer: str = Field(..., max_length=20000)
    rating: int = Field(..., ge=-1, le=1)
    comment: Optional[str] = Field(None, max_length=2000)


def _ra_provider(request: Request, svc: GemeloService, orgUnitId: int, access: Dict[str, Any]):
    """Resultados de aprendizaje del curso con el mismo cálculo (y caché) del tablero."""
    async def provider() -> Dict[str, Any]:
        from app.api.gemelo import gemelo_course_ra_dashboard

        return await gemelo_course_ra_dashboard(
            request=request, orgUnitId=orgUnitId, only_students=True, limit=None,
            concurrency=8, svc=svc, access=access,
        )
    return provider


@router.post("/course/{orgUnitId}/assistant")
@limiter.limit("20/minute")
async def course_assistant(
    request: Request,
    orgUnitId: int,
    body: AssistantIn,
    svc: GemeloService = Depends(get_service),
    access: Dict[str, Any] = Depends(require_course_staff),
    _quota: None = Depends(daily_quota("ia_curso")),  # tope diario por usuario (todas las tareas)
):
    """Responde una pregunta sobre el curso con los datos del Gemelo."""
    if not settings.anthropic_api_key:
        raise HTTPException(status_code=503, detail="El asistente IA no está configurado (falta ANTHROPIC_API_KEY).")
    if not body.question.strip():
        raise HTTPException(status_code=400, detail="La pregunta no puede estar vacía.")

    src = _source_for(request, svc)
    ctx = await ca.build_course_context(src, svc, orgUnitId, pseudonymize=ca.pseudonymize_enabled())
    pseudo = ctx.pseudo
    history = [
        {"role": t["role"], "content": pseudo.text(t["content"])}
        for t in ca.sanitize_history([t.model_dump() for t in body.history])
    ]
    params = ca.build_request(ctx.text, history, pseudo.text(body.question), settings.assistant_model)
    tools = CourseTools(svc, orgUnitId, ctx.students, pseudo, _ra_provider(request, svc, orgUnitId, access))
    return StreamingResponse(
        ca.stream_answer(ca.get_client(), params, ou=orgUnitId, tools=tools, restorer=pseudo.restorer()),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/course/{orgUnitId}/assistant/feedback")
@limiter.limit("60/minute")
async def course_assistant_feedback(
    request: Request,
    orgUnitId: int,
    body: FeedbackIn,
    access: Dict[str, Any] = Depends(require_course_staff),
):
    """Guarda 👍 (1) / 👎 (-1) sobre una respuesta del asistente."""
    if body.rating == 0:
        raise HTTPException(status_code=400, detail="rating debe ser 1 o -1.")
    saved = await asyncio.to_thread(
        ai_store.save_feedback,
        scope="course", org_unit_id=orgUnitId, user_id=str(access.get("userId") or ""),
        question=body.question, answer=body.answer, rating=body.rating, comment=body.comment,
        model=settings.assistant_model,
    )
    return {"ok": bool(saved)}


#|---------- Resumen semanal del curso ----------|
@router.get("/course/{orgUnitId}/ai-summary")
@limiter.limit("20/minute")
async def course_ai_summary(
    request: Request,
    orgUnitId: int,
    refresh: bool = False,
    svc: GemeloService = Depends(get_service),
    access: Dict[str, Any] = Depends(require_course_staff),
):
    """Resumen semanal del curso redactado por la IA (guardado 24 h;
    `refresh=true` lo regenera)."""
    if not settings.anthropic_api_key:
        raise HTTPException(status_code=503, detail="La IA no está configurada (falta ANTHROPIC_API_KEY).")
    from app.services import ai_reports

    try:
        return await ai_reports.weekly_summary(
            _source_for(request, svc), svc, orgUnitId, refresh=refresh, user_id=str(access.get("userId") or ""),
        )
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=ca.error_message(e))


#|---------- Asistente para estudiantes ----------|
@router.post("/student/course/{orgUnitId}/assistant")
@limiter.limit("10/minute")
async def student_assistant(
    request: Request,
    orgUnitId: int,
    body: AssistantIn,
    svc: GemeloService = Depends(get_service),
    access: Dict[str, Any] = Depends(require_course_member),
    _quota: None = Depends(daily_quota("ia_estudiante")),
):
    """Asistente para el estudiante: solo con SUS datos del curso."""
    if not settings.anthropic_api_key:
        raise HTTPException(status_code=503, detail="El asistente IA no está configurado (falta ANTHROPIC_API_KEY).")
    if access.get("role") != "student" or not str(access.get("userId") or "").isdigit():
        raise HTTPException(status_code=403, detail="El asistente del portal es solo para estudiantes del curso.")
    from app.services import ai_reports

    context_text = await ai_reports.student_context(svc, orgUnitId, int(access["userId"]))
    params = ca.build_request(
        context_text,
        ca.sanitize_history([t.model_dump() for t in body.history]),
        body.question,
        settings.assistant_model,
        system_prompt=ai_reports.STUDENT_SYSTEM,
        tools=False,
    )
    return StreamingResponse(
        ca.stream_answer(ca.get_client(), params, ou=orgUnitId, kind="student_assistant"),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/student/course/{orgUnitId}/assistant/feedback")
@limiter.limit("30/minute")
async def student_assistant_feedback(
    request: Request,
    orgUnitId: int,
    body: FeedbackIn,
    access: Dict[str, Any] = Depends(require_course_member),
):
    if body.rating == 0:
        raise HTTPException(status_code=400, detail="rating debe ser 1 o -1.")
    saved = await asyncio.to_thread(
        ai_store.save_feedback,
        scope="student", org_unit_id=orgUnitId, user_id=str(access.get("userId") or ""),
        question=body.question, answer=body.answer, rating=body.rating, comment=body.comment,
        model=settings.assistant_model,
    )
    return {"ok": bool(saved)}
