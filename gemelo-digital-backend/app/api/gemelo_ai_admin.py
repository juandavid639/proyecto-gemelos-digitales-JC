# app/api/gemelo_ai_admin.py
"""Herramientas de IA para el administrador. Se monta bajo /gemelo.

- GET  /gemelo/admin/assistant/feedback?days=  valoraciones 👍/👎 del asistente.
- POST /gemelo/admin/alerts/preview  {semesterId, orgUnitIds?}  borradores de
  alertas tempranas por curso (NO envía nada).
- POST /gemelo/admin/alerts/send  {drafts: [...]}  envía los borradores que el
  administrador revisó y confirmó. Nada se envía de forma automática.
"""
import asyncio
from html import escape
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.api.gemelo_admin import _require_super_admin
from app.api.gemelo_coordinator import _semester_courses_for, _source_for
from app.api.gemelo_shared import get_service
from app.config import settings
from app.rate_limit import limiter
from app.services import ai_store
from app.services.coordinator_summary import stored_summaries
from app.services.email_service import send_email, smtp_configured
from app.services.gemelo_service import GemeloService

router = APIRouter()


@router.get("/admin/assistant/feedback")
async def admin_assistant_feedback(request: Request, days: int = Query(30, ge=1, le=365)):
    _require_super_admin(request)
    return await asyncio.to_thread(ai_store.list_feedback, days)


class AlertsPreviewIn(BaseModel):
    semesterId: int
    orgUnitIds: Optional[List[int]] = None


def attention_score(summary: Dict[str, Any]) -> int:
    """Gravedad aproximada para elegir a qué cursos redactar alerta."""
    def ok(sec):
        return sec if isinstance(sec, dict) and "error" not in sec else {}

    risk = ok(summary.get("risk"))
    cortes = ok(summary.get("gradeReporting")).get("cortes") or []
    late = sum(1 for c in cortes if isinstance(c, dict) and c.get("status") == "vencido_sin_reporte")
    backlog = int(ok(summary.get("gradingBacklog")).get("pending") or 0)
    at_risk = len(risk.get("studentsAtRisk") or [])
    return late * 10 + at_risk * 3 + min(backlog, 20)


@router.post("/admin/alerts/preview")
@limiter.limit("4/minute")
async def admin_alerts_preview(
    request: Request,
    body: AlertsPreviewIn,
    svc: GemeloService = Depends(get_service),
):
    """Borradores de alerta para los cursos del período que piden atención
    (según su estado guardado), o para los cursos indicados. No envía nada."""
    sess = _require_super_admin(request)
    if not settings.anthropic_api_key:
        raise HTTPException(status_code=503, detail="La IA no está configurada (falta ANTHROPIC_API_KEY).")
    from app.services import ai_reports

    data = await _semester_courses_for(request, body.semesterId)
    courses = [c for c in data["items"] if str(c.get("id") or "").isdigit()]
    if body.orgUnitIds:
        wanted = {int(x) for x in body.orgUnitIds}
        courses = [c for c in courses if int(c["id"]) in wanted]
    summaries = await stored_summaries([int(c["id"]) for c in courses])
    scored = []
    for c in courses:
        s = summaries.get(str(c["id"]))
        if not isinstance(s, dict) or s.get("pending"):
            continue
        score = attention_score(s)
        if score > 0 or body.orgUnitIds:
            scored.append((score, c))
    scored.sort(key=lambda x: -x[0])
    selected = [c for _, c in scored[: ai_reports.ALERTS_MAX_COURSES]]
    without_data = sum(1 for c in courses if (summaries.get(str(c["id"])) or {}).get("pending"))
    drafts = await ai_reports.alert_drafts(_source_for(request, svc), svc, selected, user_id=str(sess.get("user_id") or ""))
    return {
        "semester": data["semester"],
        "coursesInPeriod": len(data["items"]),
        "coursesWithoutData": without_data,
        "drafts": drafts,
        "smtpConfigured": smtp_configured(),
    }


class AlertDraftIn(BaseModel):
    orgUnitId: int
    subject: str = Field(..., min_length=1, max_length=200)
    body: str = Field(..., min_length=1, max_length=10000)
    recipients: List[str] = Field(..., min_length=1, max_length=10)


class AlertsSendIn(BaseModel):
    drafts: List[AlertDraftIn] = Field(..., min_length=1, max_length=40)


@router.post("/admin/alerts/send")
@limiter.limit("3/minute")
async def admin_alerts_send(request: Request, body: AlertsSendIn):
    """Envía SOLO los borradores que el administrador confirmó (uno por curso,
    a los profesores del curso)."""
    _require_super_admin(request)
    if not smtp_configured():
        raise HTTPException(status_code=409, detail="El correo (SMTP) no está configurado en el servidor.")
    results = []
    for d in body.drafts:
        html = (
            "<div style='font-family:Arial,sans-serif;max-width:600px'>"
            f"<div style='white-space:pre-wrap;font-size:15px;line-height:1.6'>{escape(d.body)}</div>"
            "<hr style='border:none;border-top:1px solid #eee;margin:24px 0'>"
            "<p style='font-size:12px;color:#888'>Alerta temprana enviada por la coordinación académica · "
            "Visor de desempeño estudiantil CESA.</p></div>"
        )
        res = await asyncio.to_thread(send_email, d.recipients, d.subject, d.body, html)
        results.append({"orgUnitId": d.orgUnitId, "ok": bool(res.get("ok")), "error": res.get("error")})
    return {"sent": sum(1 for r in results if r["ok"]), "results": results}
