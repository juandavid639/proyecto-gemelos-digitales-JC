"""Reserva (lease) de trabajos de fondo en Postgres, compartida entre tareas ECS.

El servicio corre en varias tareas y el navegador consulta el estado de un
informe de IA cada pocos segundos; cada consulta puede caer en una tarea
distinta. Sin una reserva compartida, cada tarea que no veía el trabajo en su
memoria lanzaba otra generación (y pagaba otra vez la API de IA).

Funciones síncronas: desde código async se llaman con ``asyncio.to_thread``.
Si la BD no responde se degradan al comportamiento de una sola tarea
(``claim`` devuelve True) para que el informe igual se pueda generar.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Dict, Optional

logger = logging.getLogger("uvicorn.error")

LEASE_S = 300  # tope de una generación; vencido, otra tarea puede retomarla


def claim(kind: str, scope_key: str, lease_s: int = LEASE_S) -> bool:
    """True si ESTA tarea obtuvo la reserva (nadie más está generando).
    Atómico: INSERT … ON CONFLICT DO UPDATE solo si la reserva anterior venció
    o terminó en error."""
    try:
        from sqlalchemy import text
        from app.db.session import SessionLocal

        db = SessionLocal()
        try:
            row = db.execute(
                text(
                    """
                    INSERT INTO ai_jobs (kind, scope_key, status, lease_until, error, updated_at)
                    VALUES (:k, :s, 'generating', :lease, NULL, :now)
                    ON CONFLICT (kind, scope_key) DO UPDATE
                       SET status = 'generating', lease_until = EXCLUDED.lease_until,
                           error = NULL, updated_at = EXCLUDED.updated_at
                     WHERE ai_jobs.lease_until < :now OR ai_jobs.status = 'error'
                    RETURNING 1
                    """
                ),
                {"k": kind, "s": scope_key, "now": datetime.utcnow(),
                 "lease": datetime.utcnow() + timedelta(seconds=lease_s)},
            ).first()
            db.commit()
            return row is not None
        finally:
            db.close()
    except Exception as e:  # noqa: BLE001 — sin BD: comportamiento de una tarea
        logger.warning("job_lease.claim %s/%s sin BD (%s)", kind, scope_key, str(e)[:120])
        return True


def state(kind: str, scope_key: str) -> Optional[Dict[str, Any]]:
    """{"status": "generating"|"error", "error", "updated_at"} o None si no hay
    reserva vigente ni error registrado."""
    try:
        from sqlalchemy import text
        from app.db.session import SessionLocal

        db = SessionLocal()
        try:
            row = db.execute(
                text("SELECT status, error, lease_until, updated_at FROM ai_jobs WHERE kind = :k AND scope_key = :s"),
                {"k": kind, "s": scope_key},
            ).first()
        finally:
            db.close()
    except Exception as e:  # noqa: BLE001
        logger.debug("job_lease.state %s/%s sin BD (%s)", kind, scope_key, e)
        return None
    if row is None:
        return None
    status, error, lease_until, updated_at = row
    if status == "generating" and lease_until and lease_until < datetime.utcnow():
        return None  # reserva vencida (la tarea murió): libre
    return {"status": status, "error": error, "updated_at": updated_at}


def finish(kind: str, scope_key: str, error: Optional[str] = None) -> None:
    """Libera la reserva; con error deja el mensaje para todas las tareas."""
    try:
        from sqlalchemy import text
        from app.db.session import SessionLocal

        db = SessionLocal()
        try:
            if error is None:
                db.execute(text("DELETE FROM ai_jobs WHERE kind = :k AND scope_key = :s"), {"k": kind, "s": scope_key})
            else:
                db.execute(
                    text(
                        "UPDATE ai_jobs SET status = 'error', error = :e, lease_until = :now, updated_at = :now "
                        "WHERE kind = :k AND scope_key = :s"
                    ),
                    {"k": kind, "s": scope_key, "e": error[:500], "now": datetime.utcnow()},
                )
            db.commit()
        finally:
            db.close()
    except Exception as e:  # noqa: BLE001
        logger.warning("job_lease.finish %s/%s sin BD (%s)", kind, scope_key, str(e)[:120])
