# app/api/gemelo_roles.py
"""Roles institucionales (se monta bajo /gemelo). Solo superadmin.

- GET    /gemelo/roles                       asignaciones actuales
- PUT    /gemelo/roles                       crea/actualiza {user_id, role, scope, display_name}
- DELETE /gemelo/roles/{user_id}/{role}      elimina una asignación
- GET    /gemelo/roles/areas                 áreas y categorías de las listas guardadas
- GET    /gemelo/roles/users?q=              buscador de usuarios conocidos (known_users)

Los roles se aplican en app/api/course_auth.py y gemelo_coordinator.py;
la lógica de alcance vive en app/services/roles.py.
"""
import asyncio
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

from app.rate_limit import limiter
from app.api.gemelo_admin import _require_super_admin
from app.api.gemelo_shared import logger
from app.services import coordinator_summary_store as summary_store
from app.services import roles as roles_service
from app.services.user_registry import list_users as _list_users

router = APIRouter()

ROLE_LABELS = {
    roles_service.ROLE_DIRECTOR: "Director de programa",
    roles_service.ROLE_VICERRECTORIA: "Vicerrectoría",
    roles_service.ROLE_LECTOR: "Lector de coordinación",
}


class RoleIn(BaseModel):
    user_id: str
    role: str
    scope: Optional[Dict[str, Any]] = None
    display_name: Optional[str] = None


def _clean_user_id(raw: Any) -> str:
    uid = str(raw or "").strip()
    if not uid or not uid.isdigit() or len(uid) > 50:
        raise HTTPException(status_code=422, detail="user_id debe ser el Id numérico de Brightspace.")
    return uid


def _db_error(e: Exception, what: str):
    logger.warning("roles: %s falló: %s", what, str(e)[:200])
    raise HTTPException(status_code=503, detail="No se pudo acceder a los roles (BD no disponible).")


@router.get("/roles")
@limiter.limit("30/minute")
async def roles_list(request: Request):
    _require_super_admin(request)
    try:
        items = await asyncio.to_thread(roles_service.list_all)
    except Exception as e:  # noqa: BLE001
        _db_error(e, "listar")
    return {
        "items": items,
        "roles": [{"role": r, "label": ROLE_LABELS[r]} for r in roles_service.VALID_ROLES],
    }


@router.put("/roles")
@limiter.limit("30/minute")
async def roles_upsert(request: Request, body: RoleIn):
    sess = _require_super_admin(request)
    uid = _clean_user_id(body.user_id)
    role = str(body.role or "").strip()
    if role not in roles_service.VALID_ROLES:
        raise HTTPException(status_code=422, detail="Rol no válido.")
    scope = None
    if role == roles_service.ROLE_DIRECTOR:
        scope = roles_service.normalize_scope(body.scope)
        if roles_service.scope_is_empty(scope):
            raise HTTPException(
                status_code=422,
                detail="El director de programa necesita al menos un área o una categoría.",
            )
    try:
        item = await asyncio.to_thread(
            roles_service.upsert, uid, role, scope, body.display_name, str(sess.get("user_id") or ""),
        )
    except Exception as e:  # noqa: BLE001
        _db_error(e, "guardar")
    return {"ok": True, "item": item}


@router.delete("/roles/{user_id}/{role}")
@limiter.limit("30/minute")
async def roles_delete(request: Request, user_id: str, role: str):
    _require_super_admin(request)
    uid = _clean_user_id(user_id)
    if role not in roles_service.VALID_ROLES:
        raise HTTPException(status_code=422, detail="Rol no válido.")
    try:
        deleted = await asyncio.to_thread(roles_service.delete, uid, role)
    except Exception as e:  # noqa: BLE001
        _db_error(e, "eliminar")
    if not deleted:
        raise HTTPException(status_code=404, detail="Esa asignación no existe.")
    return {"ok": True}


@router.get("/roles/areas")
@limiter.limit("30/minute")
async def roles_areas(request: Request):
    """Áreas y categorías presentes en las listas de cursos guardadas (para
    el selector de alcance del director)."""
    _require_super_admin(request)
    data = await asyncio.to_thread(summary_store.load_all_semester_courses)
    areas: Dict[str, set] = {}
    cats: Dict[str, set] = {}
    for sem in (data or {}).values():
        for c in ((sem or {}).get("items") or []):
            if not isinstance(c, dict):
                continue
            cid = str(c.get("id") or "")
            areas.setdefault(roles_service.course_area(c.get("name"), c.get("code")), set()).add(cid)
            cats.setdefault(roles_service.course_category(c.get("name")), set()).add(cid)

    def _rows(d: Dict[str, set]) -> List[Dict[str, Any]]:
        return sorted(({"key": k, "courses": len(v)} for k, v in d.items()), key=lambda r: r["key"])

    return {"semesters": len(data or {}), "areas": _rows(areas), "categories": _rows(cats)}


@router.get("/roles/users")
@limiter.limit("60/minute")
async def roles_user_lookup(request: Request, q: str = Query("", max_length=80)):
    """Usuarios conocidos (han entrado a G.D) por Id, nombre o correo."""
    _require_super_admin(request)
    needle = q.strip().lower()
    if len(needle) < 2:
        return {"items": []}
    users = await asyncio.to_thread(_list_users)
    out = []
    for u in users:
        uid = str(u.get("user_id") or "")
        hay = f"{uid} {u.get('name') or ''} {u.get('email') or ''}".lower()
        if needle in hay:
            out.append({
                "user_id": uid,
                "name": u.get("name") or "",
                "email": u.get("email") or "",
                "role": u.get("role") or "",
            })
        if len(out) >= 20:
            break
    return {"items": out}
