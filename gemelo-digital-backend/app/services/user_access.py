"""Control de acceso de usuarios por el administrador.

Modelo: acceso abierto para toda la comunidad CESA; el superadmin puede
BLOQUEAR (indefinido) o SUSPENDER hasta una fecha a usuarios puntuales.
- Al iniciar sesión: un usuario bloqueado no recibe sesión.
- En cada petición (middleware en main.py): si lo bloquean con la sesión
  abierta, la sesión se cierra en su siguiente petición.
La lista se relee de Postgres cada REFRESH_S en cada tarea ECS, así que un
bloqueo vale en todas en menos de medio minuto. Una suspensión vencida deja
de aplicar sola.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime
from typing import Any, Dict, List, Optional

logger = logging.getLogger("uvicorn.error")

REFRESH_S = 30.0
STATUSES = ("blocked", "suspended")

_LOCK = threading.Lock()
_CACHE: Dict[str, Dict[str, Any]] = {}
_LOADED_AT = -1e9


def _load() -> Dict[str, Dict[str, Any]]:
    from sqlalchemy import select
    from app.db.models import UserAccess
    from app.db.session import SessionLocal

    db = SessionLocal()
    try:
        rows = db.execute(select(UserAccess)).scalars().all()
        return {str(r.user_id): {"status": r.status, "until": r.until} for r in rows}
    finally:
        db.close()


def invalidate() -> None:
    global _LOADED_AT
    with _LOCK:
        _LOADED_AT = -1e9


def block_status(user_id: Any, *, now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    """{"status", "until"} si el usuario está bloqueado o suspendido AHORA;
    None si puede entrar. Si la BD no responde se usa la última lista leída
    (y si nunca se leyó, se deja entrar: el control no debe tumbar la app)."""
    global _CACHE, _LOADED_AT
    uid = str(user_id or "")
    if not uid:
        return None
    if time.monotonic() - _LOADED_AT > REFRESH_S:
        try:
            data = _load()
            with _LOCK:
                _CACHE, _LOADED_AT = data, time.monotonic()
        except Exception as e:  # noqa: BLE001
            logger.warning("user_access: no se pudo leer la lista (%s)", str(e)[:120])
            with _LOCK:
                _LOADED_AT = time.monotonic()  # no reintentar en cada petición
    entry = _CACHE.get(uid)
    if not entry:
        return None
    now = now or datetime.utcnow()
    if entry["status"] == "suspended" and entry.get("until") and entry["until"] <= now:
        return None  # suspensión vencida
    return entry


def set_access(user_id: str, status: str, until: Optional[datetime], *, by: str,
               display_name: Optional[str] = None) -> Dict[str, Any]:
    from app.db.models import UserAccess
    from app.db.session import SessionLocal

    if status not in STATUSES:
        raise ValueError("estado inválido")
    db = SessionLocal()
    try:
        row = db.get(UserAccess, str(user_id))
        if row is None:
            row = UserAccess(user_id=str(user_id))
            db.add(row)
        row.status = status
        row.until = until if status == "suspended" else None
        row.updated_by = str(by)
        row.updated_at = datetime.utcnow()
        if display_name:
            row.display_name = display_name[:200]
        db.commit()
        out = _row(row)
    finally:
        db.close()
    invalidate()
    return out


def clear_access(user_id: str) -> bool:
    from app.db.models import UserAccess
    from app.db.session import SessionLocal

    db = SessionLocal()
    try:
        n = db.query(UserAccess).filter(UserAccess.user_id == str(user_id)).delete()
        db.commit()
    finally:
        db.close()
    invalidate()
    return bool(n)


def list_access() -> List[Dict[str, Any]]:
    from sqlalchemy import select
    from app.db.models import UserAccess
    from app.db.session import SessionLocal

    db = SessionLocal()
    try:
        rows = db.execute(select(UserAccess).order_by(UserAccess.updated_at.desc())).scalars().all()
        return [_row(r) for r in rows]
    finally:
        db.close()


def _row(r) -> Dict[str, Any]:
    expired = r.status == "suspended" and r.until is not None and r.until <= datetime.utcnow()
    return {
        "user_id": r.user_id,
        "status": "active" if expired else r.status,
        "until": r.until.isoformat() + "Z" if r.until else None,
        "display_name": r.display_name,
        "updated_by": r.updated_by,
        "updated_at": r.updated_at.isoformat() + "Z" if r.updated_at else None,
    }
