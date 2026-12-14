# app/api/gemelo_assistant.py
"""Asistente IA del curso (API de Claude). Se monta bajo /gemelo.

- POST /gemelo/course/{orgUnitId}/assistant  {question, history}
  Solo el profesor del curso o un administrador. Responde en streaming
  (text/event-stream) con eventos {"type": "text"|"done"|"refusal"|"error"}.
"""
from typing import Any, Dict, List

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.api.course_auth import require_course_staff
from app.api.gemelo_coordinator import _source_for
from app.api.gemelo_shared import get_service
from app.config import settings
from app.rate_limit import limiter
from app.services import course_assistant as ca
from app.services.gemelo_service import GemeloService

router = APIRouter()


class AssistantTurn(BaseModel):
    role: str
    content: str


class AssistantIn(BaseModel):
    question: str = Field(..., min_length=1, max_length=ca.QUESTION_MAX_CHARS)
    history: List[AssistantTurn] = Field(default_factory=list)


@router.post("/course/{orgUnitId}/assistant")
@limiter.limit("20/minute")
async def course_assistant(
    request: Request,
    orgUnitId: int,
    body: AssistantIn,
    svc: GemeloService = Depends(get_service),
    access: Dict[str, Any] = Depends(require_course_staff),
):
    """Responde una pregunta sobre el curso con los datos del Gemelo."""
    if not settings.anthropic_api_key:
        raise HTTPException(status_code=503, detail="El asistente IA no está configurado (falta ANTHROPIC_API_KEY).")
    if not body.question.strip():
        raise HTTPException(status_code=400, detail="La pregunta no puede estar vacía.")

    src = _source_for(request, svc)
    context_text = await ca.build_course_context(src, svc, orgUnitId)
    params = ca.build_request(
        context_text,
        ca.sanitize_history([t.model_dump() for t in body.history]),
        body.question,
        settings.assistant_model,
    )
    return StreamingResponse(
        ca.stream_answer(ca.get_client(), params, ou=orgUnitId),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
