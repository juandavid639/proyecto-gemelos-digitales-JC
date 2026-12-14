"""Persistencia en Postgres del último resumen de actividad docente por curso.

Funciones síncronas: desde código async se llaman con ``asyncio.to_thread``.
Nunca lanzan: si la BD no está disponible, registran el fallo y devuelven
``None``/``{}`` para que la vista siga funcionando contra Brightspace.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, Optional, Tuple

logger = logging.getLogger("uvicorn.error")

# IN (...) acotado para no armar consultas enormes con semestres grandes.
_LOAD_CHUNK = 500


def _naive_utc(dt: datetime) -> datetime:
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _aware_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def save(org_unit_id: int, summary: Dict[str, Any], generated_at: datetime) -> None:
    """Inserta o reemplaza el resumen guardado del curso."""
    try:
        from app.db.models import CoordinatorCourseSummary
        from app.db.session import SessionLocal

        payload = json.dumps(summary, ensure_ascii=False, default=str)
        now = datetime.utcnow()
        db = SessionLocal()
        try:
            row = db.get(CoordinatorCourseSummary, int(org_unit_id))
            if row is None:
                row = CoordinatorCourseSummary(org_unit_id=int(org_unit_id))
                db.add(row)
            row.summary = payload
            row.generated_at = _naive_utc(generated_at)
            row.updated_at = now
            db.commit()
        finally:
            db.close()
    except Exception as e:  # noqa: BLE001
        logger.warning("coordinator store: no se pudo guardar ou=%s (%s)", org_unit_id, e)


def load_many(org_unit_ids: Iterable[int]) -> Dict[int, Tuple[Dict[str, Any], datetime]]:
    """{orgUnitId: (resumen, generated_at UTC)} de los cursos con resumen guardado."""
    ids = list(dict.fromkeys(int(x) for x in org_unit_ids))
    if not ids:
        return {}
    out: Dict[int, Tuple[Dict[str, Any], datetime]] = {}
    try:
        from app.db.models import CoordinatorCourseSummary
        from app.db.session import SessionLocal

        db = SessionLocal()
        try:
            for i in range(0, len(ids), _LOAD_CHUNK):
                part = ids[i:i + _LOAD_CHUNK]
                rows = (
                    db.query(CoordinatorCourseSummary)
                    .filter(CoordinatorCourseSummary.org_unit_id.in_(part))
                    .all()
                )
                for row in rows:
                    try:
                        out[int(row.org_unit_id)] = (json.loads(row.summary), _aware_utc(row.generated_at))
                    except (TypeError, ValueError):
                        continue
        finally:
            db.close()
    except Exception as e:  # noqa: BLE001
        logger.warning("coordinator store: no se pudo leer %s cursos (%s)", len(ids), e)
        return {}
    return out


def load(org_unit_id: int) -> Optional[Tuple[Dict[str, Any], datetime]]:
    return load_many([org_unit_id]).get(int(org_unit_id))
