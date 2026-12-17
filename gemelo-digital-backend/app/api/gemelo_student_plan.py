# app/api/gemelo_student_plan.py
"""Endpoints del estudiante sobre SU PROPIA información (montado bajo /gemelo):

- GET /gemelo/student/course/{orgUnitId}/plan  → "¿Qué necesito para aprobar?"
- GET /gemelo/student/semester                 → "Mi semestre" (todos sus cursos)

Nunca aceptan un userId del request: el usuario sale siempre de la sesión
(o de whoami con su propio token), así que nadie puede pedir datos ajenos.
La lógica y la matemática viven en app/services/student_plan.py.
"""
from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.api.course_auth import require_course_member
from app.api.deps import _auth_headers, _get_whoami_id, _require_token_from_request
from app.api.gemelo_admin import _session_from_request
from app.api.gemelo_shared import _http500, get_service, logger
from app.rate_limit import limiter
from app.services.brightspace.enrollments import _fetch_my_enrollments
from app.services.gemelo.caches import _caller_scope, _get_course_data_cached
from app.services.gemelo_service import GemeloService
from app.services.student_plan import (
    build_student_course_plan,
    is_current_term,
    risk_from_pct,
    semester_sort_key,
    student_enrollment_candidates,
    upcoming_items,
)

router = APIRouter()

# Cursos procesados en paralelo en Mi semestre (cada uno hace ~5 lecturas
# cacheadas a Brightspace).
SEMESTER_CONCURRENCY = 4
# Caché por usuario de Mi semestre.
SEMESTER_CACHE_TTL = 300.0  # 5 min
_SEMESTER_CACHE_MAX = 2000
_SEMESTER_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}


def clear_semester_cache() -> None:
    """Vacía la caché de Mi semestre (tests / invalidación manual)."""
    _SEMESTER_CACHE.clear()


def _semester_cache_put(key: str, value: Dict[str, Any]) -> None:
    _SEMESTER_CACHE.pop(key, None)
    if len(_SEMESTER_CACHE) >= _SEMESTER_CACHE_MAX:
        _SEMESTER_CACHE.pop(next(iter(_SEMESTER_CACHE)), None)
    _SEMESTER_CACHE[key] = (time.monotonic(), value)


async def _own_user_id(request: Request, headers: dict) -> str:
    sess = _session_from_request(request)
    uid = str(sess.get("user_id") or "")
    if not uid:
        uid2, _err = await _get_whoami_id(headers)
        uid = str(uid2 or "")
    return uid


@router.get("/student/course/{orgUnitId}/plan")
@limiter.limit("60/minute")
async def student_course_plan(
    request: Request,
    orgUnitId: int,
    svc: GemeloService = Depends(get_service),
    access: Dict[str, Any] = Depends(require_course_member),
):
    """Cuánto necesita el estudiante de la sesión, en promedio, en lo que le
    falta del curso para aprobar (60 %) y para salir de "observación"."""
    uid = access.get("userId")
    if not uid:
        raise HTTPException(status_code=401, detail="No se pudo identificar tu usuario.")
    try:
        return await build_student_course_plan(svc, orgUnitId, int(uid))
    except Exception as e:
        _http500(e, "student_course_plan", orgUnitId=orgUnitId)


async def _semester_course(
    svc: GemeloService, course: Dict[str, Any], uid: int, now: datetime
) -> Optional[Dict[str, Any]]:
    """Fila de un curso en Mi semestre; None si el curso no es del periodo.
    Errores aislados: un curso que falla devuelve {"error": True}."""
    ou = course["orgUnitId"]
    entry: Dict[str, Any] = {
        "orgUnitId": ou,
        "name": course.get("name"),
        "code": course.get("code") or "",
    }
    try:
        info: Dict[str, Any] = {}
        get_info = getattr(svc.bs, "get_course_info", None)
        if callable(get_info):
            info = await _get_course_data_cached(
                "course_info", ou, lambda: get_info(ou)
            ) or {}
        start = info.get("StartDate") or course.get("startDate")
        end = info.get("EndDate") or course.get("endDate")
        if not is_current_term(start, end, info.get("IsActive", True), now=now):
            return None
        if info.get("Name"):
            entry["name"] = info["Name"]

        plan = await build_student_course_plan(svc, ou, uid, now=now)
        grade = plan.get("grade") or {}
        thresholds = plan.get("thresholds") or {}
        entry.update({
            "grade": grade,
            "risk": risk_from_pct(grade.get("pct"), thresholds),
            "thresholds": thresholds,
            "coveragePct": plan.get("coveragePct"),
            "overdueCount": plan.get("overdueCount", 0),
            "upcoming": upcoming_items(plan.get("pendingItems") or [], now=now)[:5],
            "plan": {
                "status": plan.get("status"),
                "neededForPassPct": plan.get("neededForPassPct"),
                "pendingWeightPct": plan.get("pendingWeightPct"),
                "confiabilidad": plan.get("confiabilidad"),
                "completo": plan.get("completo"),
            },
            "error": False,
        })
        return entry
    except Exception as e:  # noqa: BLE001 — un curso no tumba la lista
        logger.warning("Mi semestre: curso ou=%s falló: %s", ou, str(e)[:200])
        entry.update({"error": True, "risk": "pending", "overdueCount": 0, "upcoming": []})
        return entry


@router.get("/student/semester")
@limiter.limit("20/minute")
async def student_semester(
    request: Request,
    refresh: bool = Query(False, description="Ignorar la caché de 5 minutos."),
    svc: GemeloService = Depends(get_service),
):
    """Resumen de todos los cursos del periodo en los que el usuario de la
    sesión es estudiante: nota a mostrar, riesgo, cobertura, próximas
    entregas (14 días), vencidas y estado del plan para aprobar."""
    token, err = _require_token_from_request(request)
    if err:
        raise HTTPException(status_code=401, detail="No autenticado.")
    headers = _auth_headers(token)
    try:
        uid = await _own_user_id(request, headers)
        if not uid:
            raise HTTPException(status_code=401, detail="No se pudo identificar tu usuario.")

        cache_key = f"{uid}|{_caller_scope(svc.bs)}"
        hit = _SEMESTER_CACHE.get(cache_key)
        if not refresh and hit and (time.monotonic() - hit[0]) < SEMESTER_CACHE_TTL:
            return {**hit[1], "cached": True}

        now = datetime.now(timezone.utc)
        enrollments = await _fetch_my_enrollments(headers)
        candidates = student_enrollment_candidates(enrollments)

        sem = asyncio.Semaphore(SEMESTER_CONCURRENCY)

        async def one(c: Dict[str, Any]):
            async with sem:
                return await _semester_course(svc, c, int(uid), now)

        rows = await asyncio.gather(*(one(c) for c in candidates))
        courses: List[Dict[str, Any]] = [r for r in rows if r is not None]
        courses.sort(key=semester_sort_key)

        result = {
            "generatedAt": now.isoformat(),
            "courses": courses,
            "count": len(courses),
            "errorsCount": sum(1 for c in courses if c.get("error")),
            "upcomingDays": 14,
            "cached": False,
        }
        # Con cursos fallidos no se cachea: el siguiente intento los reintenta.
        if not result["errorsCount"]:
            _semester_cache_put(cache_key, result)
        return result
    except Exception as e:
        _http500(e, "student_semester")
