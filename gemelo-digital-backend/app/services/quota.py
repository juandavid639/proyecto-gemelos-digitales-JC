"""Cuotas diarias por usuario guardadas en Postgres (compartidas entre todas
las tareas ECS). Los límites por minuto siguen en slowapi (por tarea); estos
topes diarios protegen el costo (IA, voz) aunque haya 20 tareas.

Día en hora de Colombia. Si la BD no responde se permite la petición (la
cuota es un freno de costo, no de seguridad).
"""
from __future__ import annotations

import hashlib
import logging
from datetime import datetime, timedelta, timezone
from typing import Callable

from fastapi import HTTPException, Request

logger = logging.getLogger("uvicorn.error")

_BOGOTA = timezone(timedelta(hours=-5), "America/Bogota")

# kind → tope diario por usuario
DAILY_LIMITS = {
    "ia_curso": 150,        # asistente del profesor
    "ia_estudiante": 60,    # asistente del estudiante
    "voz_tts": 400,
    "voz_stt": 300,
}


def user_key(request: Request) -> str:
    """Usuario de la sesión (user_id); sin él, hash de la sesión o la IP."""
    try:
        from app.api.gemelo_admin import _session_from_request
        sess = _session_from_request(request) or {}
        uid = str(sess.get("user_id") or "")
        if uid:
            return f"u:{uid}"
    except Exception:  # noqa: BLE001
        pass
    from app.rate_limit import session_key
    return session_key(request)[:64]


def consume(key: str, kind: str, limit: int) -> bool:
    """Suma 1 al contador del día y devuelve si sigue dentro del tope.
    Atómico (INSERT … ON CONFLICT … RETURNING). Síncrono."""
    day = datetime.now(_BOGOTA).strftime("%Y-%m-%d")
    try:
        from sqlalchemy import text
        from app.db.session import SessionLocal

        db = SessionLocal()
        try:
            n = db.execute(
                text(
                    "INSERT INTO usage_quota (user_key, day, kind, count) VALUES (:k, :d, :t, 1) "
                    "ON CONFLICT (user_key, day, kind) DO UPDATE SET count = usage_quota.count + 1 "
                    "RETURNING count"
                ),
                {"k": hashlib.sha256(key.encode()).hexdigest()[:64], "d": day, "t": kind},
            ).scalar()
            db.commit()
        finally:
            db.close()
    except Exception as e:  # noqa: BLE001
        logger.warning("quota: sin BD, se permite %s (%s)", kind, str(e)[:120])
        return True
    return int(n or 0) <= int(limit)


def daily_quota(kind: str) -> Callable:
    """Dependency de FastAPI: 429 si el usuario superó su tope diario de `kind`."""
    limit = DAILY_LIMITS[kind]

    async def _dep(request: Request) -> None:
        import asyncio
        if not await asyncio.to_thread(consume, user_key(request), kind, limit):
            raise HTTPException(
                status_code=429,
                detail=f"Alcanzaste el límite diario de uso ({limit}). Vuelve a intentarlo mañana.",
            )

    return _dep
