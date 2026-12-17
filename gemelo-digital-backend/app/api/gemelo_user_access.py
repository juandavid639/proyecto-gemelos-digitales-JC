# app/api/gemelo_user_access.py
"""Control de usuarios del administrador (solo superadmin).

- GET    /gemelo/admin/user-access            usuarios bloqueados o suspendidos
- PUT    /gemelo/admin/user-access/{user_id}  {status: "blocked"|"suspended", until?: ISO, display_name?}
- DELETE /gemelo/admin/user-access/{user_id}  desbloquear
"""
import asyncio
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app.api.gemelo_admin import _SUPERADMIN_IDS, _require_super_admin
from app.rate_limit import limiter
from app.services import access_log, user_access

router = APIRouter()


class UserAccessIn(BaseModel):
    status: str
    until: Optional[str] = None
    display_name: Optional[str] = None


def _parse_until(raw: Optional[str]) -> datetime:
    if not raw:
        raise HTTPException(status_code=422, detail="La suspensión necesita una fecha de fin.")
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(status_code=422, detail="Fecha de fin inválida.")
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    if dt <= datetime.utcnow():
        raise HTTPException(status_code=422, detail="La fecha de fin debe ser futura.")
    return dt


@router.get("/admin/user-access")
@limiter.limit("60/minute")
async def list_user_access(request: Request):
    _require_super_admin(request)
    items = await asyncio.to_thread(user_access.list_access)
    return {"count": len(items), "items": items}


@router.put("/admin/user-access/{user_id}")
@limiter.limit("30/minute")
async def set_user_access(user_id: str, body: UserAccessIn, request: Request):
    admin = _require_super_admin(request)
    admin_id = str(admin.get("user_id") or "")
    if not user_id.isdigit():
        raise HTTPException(status_code=422, detail="Id de usuario inválido.")
    # Protección contra quedarse sin administradores.
    if user_id == admin_id:
        raise HTTPException(status_code=409, detail="No puedes bloquear tu propia cuenta.")
    if user_id in _SUPERADMIN_IDS:
        raise HTTPException(status_code=409, detail="No se puede bloquear a un superadministrador.")
    if body.status not in user_access.STATUSES:
        raise HTTPException(status_code=422, detail="Estado inválido (blocked o suspended).")
    until = _parse_until(body.until) if body.status == "suspended" else None
    item = await asyncio.to_thread(
        user_access.set_access, user_id, body.status, until, by=admin_id, display_name=body.display_name,
    )
    access_log.record(user_id=admin_id, user_role="superadmin", action=f"usuario_{body.status}",
                      org_unit_id=None, student_id=int(user_id), path=request.url.path, status=200)
    return {"ok": True, "item": item}


@router.delete("/admin/user-access/{user_id}")
@limiter.limit("30/minute")
async def clear_user_access(user_id: str, request: Request):
    admin = _require_super_admin(request)
    removed = await asyncio.to_thread(user_access.clear_access, user_id)
    if not removed:
        raise HTTPException(status_code=404, detail="Ese usuario no estaba bloqueado.")
    if user_id.isdigit():
        access_log.record(user_id=str(admin.get("user_id") or ""), user_role="superadmin",
                          action="usuario_desbloqueado", org_unit_id=None, student_id=int(user_id),
                          path=request.url.path, status=200)
    return {"ok": True}
