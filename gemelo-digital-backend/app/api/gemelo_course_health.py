# app/api/gemelo_course_health.py
"""Salud del curso para el profesor (se monta bajo el router de gemelo, prefix /gemelo).

- GET /gemelo/course/{orgUnitId}/teacher-alerts   alertas accionables
  (cortes por vencer / vencidos, entregas sin calificar, estudiantes sin
  acceso, calificación final sin publicar).
- GET /gemelo/course/{orgUnitId}/structure-check  chequeo de estructura del
  curso (nota final, cortes, pesos, fechas, ocultos, bonos, RA) con puntaje.

Ambos: solo el profesor del curso o un administrador; caché de 10 min por
curso (``?refresh=true`` la ignora).
"""
from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.api.course_auth import require_course_staff
from app.api.deps import _auth_headers, _require_token_from_request
from app.api.gemelo_shared import _http500, get_service
from app.rate_limit import limiter
from app.services.course_health import (
    CourseHealthSource,
    get_structure_check,
    get_teacher_alerts,
)
from app.services.gemelo_service import GemeloService

router = APIRouter()


def _source_for(request: Request, svc: GemeloService) -> CourseHealthSource:
    token, err = _require_token_from_request(request)
    if err:
        raise HTTPException(
            status_code=401,
            detail="No autenticado. Inicia sesión en /auth/brightspace/login",
        )
    return CourseHealthSource(svc.bs, _auth_headers(token), svc)


@router.get("/course/{orgUnitId}/teacher-alerts")
@limiter.limit("60/minute")
async def course_teacher_alerts(
    request: Request,
    orgUnitId: int,
    refresh: bool = Query(False, description="Ignora la caché y recalcula."),
    _access: dict = Depends(require_course_staff),
    svc: GemeloService = Depends(get_service),
):
    """Alertas priorizadas (alta/media/info) para el profesor del curso."""
    src = _source_for(request, svc)
    try:
        return await get_teacher_alerts(src, orgUnitId, refresh=refresh)
    except Exception as e:  # noqa: BLE001
        _http500(e, "course_teacher_alerts", orgUnitId=orgUnitId)


@router.get("/course/{orgUnitId}/structure-check")
@limiter.limit("30/minute")
async def course_structure_check(
    request: Request,
    orgUnitId: int,
    refresh: bool = Query(False, description="Ignora la caché y recalcula."),
    _access: dict = Depends(require_course_staff),
    svc: GemeloService = Depends(get_service),
):
    """Chequeo de estructura del curso con estado ok/advertencia/error/info."""
    src = _source_for(request, svc)
    try:
        return await get_structure_check(src, orgUnitId, refresh=refresh)
    except Exception as e:  # noqa: BLE001
        _http500(e, "course_structure_check", orgUnitId=orgUnitId)
