"""Retención de datos: limpieza diaria de tablas que crecen sin límite y de
datos personales que no se usan.

Corre en segundo plano desde el arranque de la app (main.lifespan): cada
tarea ECS revisa cada CHECK_EVERY_S, pero la reserva en Postgres (job_lease)
hace que la limpieza se ejecute como máximo una vez al día en total. No
depende del cron de sincronización (que necesita la cuenta de servicio).

Plazos (Ley 1581 de 2012: conservar datos personales solo lo necesario):
- sync_runs / sync_errors: 30 días (registro técnico).
- login_events: 13 meses (estadísticas de uso de un año + margen).
- bug_reports y assistant_feedback: 12 meses.
- ai_jobs con error: 1 día.
- access_log (quién consultó datos de estudiantes): 13 meses.
- usage_quota (cuotas diarias): 7 días.
- students.email: se vacía (no se usa en ninguna parte).
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Dict

logger = logging.getLogger("uvicorn.error")

CHECK_EVERY_S = 6 * 3600
DAILY_LEASE_S = 24 * 3600

# (tabla, columna de fecha, días) — nombres fijos, nunca de entrada de usuario.
RETENTION_RULES = (
    ("sync_runs", "started_at", 30),
    ("sync_errors", "created_at", 30),
    ("login_events", "logged_in_at", 395),
    ("bug_reports", "ts", 365),
    ("assistant_feedback", "created_at", 365),
    ("access_log", "ts", 395),
)


def run_retention() -> Dict[str, int]:
    """Aplica las reglas y devuelve las filas afectadas por tabla. Síncrono."""
    from sqlalchemy import inspect, text
    from app.db.session import SessionLocal, engine

    existing = set(inspect(engine).get_table_names())
    now = datetime.utcnow()
    out: Dict[str, int] = {}
    db = SessionLocal()
    try:
        for table, col, days in RETENTION_RULES:
            if table not in existing:
                continue
            res = db.execute(text(f"DELETE FROM {table} WHERE {col} < :cut"), {"cut": now - timedelta(days=days)})
            out[table] = res.rowcount or 0
        if "sync_runs" in existing:
            # Corridas que quedaron "running" porque la tarea murió a mitad.
            res = db.execute(
                text("UPDATE sync_runs SET status = 'abandoned' WHERE status = 'running' AND started_at < :cut"),
                {"cut": now - timedelta(hours=1)},
            )
            out["sync_runs_abandoned"] = res.rowcount or 0
        if "ai_jobs" in existing:
            res = db.execute(
                text("DELETE FROM ai_jobs WHERE status = 'error' AND updated_at < :cut"),
                {"cut": now - timedelta(days=1)},
            )
            out["ai_jobs"] = res.rowcount or 0
        if "usage_quota" in existing:
            # Contadores diarios: solo sirven el día en curso.
            res = db.execute(
                text("DELETE FROM usage_quota WHERE day < :d"),
                {"d": (now - timedelta(days=7)).strftime("%Y-%m-%d")},
            )
            out["usage_quota"] = res.rowcount or 0
        if "students" in existing:
            res = db.execute(text("UPDATE students SET email = NULL WHERE email IS NOT NULL"))
            out["students_email"] = res.rowcount or 0
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
    return out


def run_if_due() -> bool:
    """Ejecuta la retención si ninguna tarea la corrió en las últimas 24 h.
    La reserva diaria no se libera: vence sola al día siguiente."""
    from app.services import job_lease

    if not job_lease.claim("retention", "daily", DAILY_LEASE_S):
        return False
    try:
        stats = run_retention()
        logger.info("retención de datos aplicada: %s", stats)
    except Exception as e:  # noqa: BLE001
        logger.warning("retención de datos falló: %s", e)
        job_lease.finish("retention", "daily", str(e))
    return True


async def retention_loop() -> None:
    """Bucle de fondo (una por tarea; la reserva evita repetir el trabajo)."""
    await asyncio.sleep(120)  # no competir con el arranque
    while True:
        try:
            await asyncio.to_thread(run_if_due)
        except Exception as e:  # noqa: BLE001
            logger.warning("retention_loop: %s", e)
        await asyncio.sleep(CHECK_EVERY_S)
