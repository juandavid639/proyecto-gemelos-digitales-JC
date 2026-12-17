# app/api/gemelo_audit.py
"""Consulta del registro de acceso a datos personales (solo superadmin).

GET /gemelo/admin/access-log?studentId=&userId=&orgUnitId=&days=30
Responde quién consultó datos de un estudiante o curso y cuándo; útil para
atender solicitudes de titulares de datos (Ley 1581) y revisar accesos.
"""
import asyncio
from typing import Optional

from fastapi import APIRouter, Query, Request

from app.api.gemelo_admin import _require_super_admin
from app.rate_limit import limiter
from app.services import access_log

router = APIRouter()


@router.get("/admin/access-log")
@limiter.limit("30/minute")
async def admin_access_log(
    request: Request,
    studentId: Optional[int] = Query(None),
    userId: Optional[str] = Query(None),
    orgUnitId: Optional[int] = Query(None),
    days: int = Query(30, ge=1, le=400),
    limit: int = Query(500, ge=1, le=2000),
):
    _require_super_admin(request)
    items = await asyncio.to_thread(
        access_log.query, student_id=studentId, user_id=userId, org_unit_id=orgUnitId, days=days, limit=limit,
    )
    return {"count": len(items), "items": items}
