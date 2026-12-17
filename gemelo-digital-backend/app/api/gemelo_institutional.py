# app/api/gemelo_institutional.py
"""Tablero institucional agregado (se monta bajo /gemelo).

- GET /gemelo/institutional/semesters  períodos con lista de cursos guardada.
- GET /gemelo/institutional/overview?semesterId=  agregados por área,
  categoría y total del semestre.

Acceso: superadmin y vicerrectoría (todo) y director de programa (solo su
alcance). Se calcula SOLO con lo guardado (lista de cursos del semestre +
resúmenes de coordinación); nunca consulta Brightspace y la respuesta no
contiene nombres de estudiantes.
"""
import asyncio
from datetime import datetime, timezone
from typing import Any, Dict

from fastapi import APIRouter, HTTPException, Query, Request

from app.rate_limit import limiter
from app.api.course_auth import _session_from_request, institutional_access, warm_session_roles
from app.services import coordinator_summary_store as summary_store
from app.services import institutional
from app.services import roles as roles_service
from app.services.coordinator_summary import stored_summaries

router = APIRouter()


async def _require_institutional(request: Request) -> Dict[str, Any]:
    sess = _session_from_request(request) or {}
    if not sess.get("user_id") and not sess.get("role"):
        raise HTTPException(status_code=401, detail="No autenticado. Inicia sesión en /auth/brightspace/login")
    await warm_session_roles(sess)
    access = institutional_access(sess)
    if access is None:
        raise HTTPException(status_code=403, detail="No tienes acceso al tablero institucional.")
    return access


@router.get("/institutional/semesters")
@limiter.limit("30/minute")
async def institutional_semesters(request: Request):
    """Períodos con lista de cursos guardada (más reciente primero)."""
    await _require_institutional(request)
    items = await asyncio.to_thread(summary_store.list_semesters)
    return {"count": len(items), "items": items}


@router.get("/institutional/overview")
@limiter.limit("30/minute")
async def institutional_overview(
    request: Request,
    semesterId: int = Query(..., description="Id de la unidad organizativa del semestre"),
):
    """Agregados del semestre por área, categoría y total (solo datos guardados)."""
    access = await _require_institutional(request)
    scope = access.get("scope")
    stored = await asyncio.to_thread(summary_store.load_semester_courses, int(semesterId))
    if stored is None:
        raise HTTPException(
            status_code=409,
            detail="Aún no hay datos guardados de este período. Se guardan cuando el administrador lo consulta.",
        )
    courses = [c for c in (stored.get("items") or []) if isinstance(c, dict) and str(c.get("id") or "").isdigit()]
    if scope is not None:
        courses = [c for c in courses if roles_service.course_in_scope(c, scope)]
    summaries = await stored_summaries([int(c["id"]) for c in courses])
    agg = institutional.aggregate(courses, summaries)
    sem = stored.get("semester") or {}
    return {
        "semester": {
            "id": int(semesterId),
            "code": str(sem.get("code") or ""),
            "name": str(sem.get("name") or ""),
        },
        "scope": scope,
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "note": institutional.FRESHNESS_NOTE,
        **agg,
    }
