"""Registro de acceso a datos personales (Ley 1581 de 2012).

Deja constancia de quién consultó datos de qué curso o estudiante y cuándo.
Lo alimenta un middleware (main.py) que reconoce las rutas que sirven datos
de estudiantes; la escritura va a un hilo aparte para no demorar la
respuesta. La retención (app/services/retention.py) borra lo de más de 13
meses.
"""
from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("uvicorn.error")

# (patrón de ruta, acción). Grupos con nombre: ou (curso) y uid (estudiante).
AUDITED_ROUTES: Tuple[Tuple["re.Pattern[str]", str], ...] = tuple(
    (re.compile(p), action) for p, action in (
        (r"^/gemelo/course/(?P<ou>\d+)/student/(?P<uid>\d+)$", "ver_estudiante"),
        (r"^/gemelo/course/(?P<ou>\d+)/students$", "ver_listado_estudiantes"),
        (r"^/gemelo/course/(?P<ou>\d+)/overview$", "ver_resumen_curso"),
        (r"^/gemelo/course/(?P<ou>\d+)/assistant$", "asistente_ia_curso"),
        (r"^/gemelo/student/course/(?P<ou>\d+)/assistant$", "asistente_ia_estudiante"),
        (r"^/gemelo/coordinator/course/(?P<ou>\d+)/summary$", "ver_resumen_coordinacion"),
        (r"^/gemelo/coordinator/summary/batch$", "ver_lote_coordinacion"),
        (r"^/brightspace/course/(?P<ou>\d+)/grades/student/(?P<uid>\d+)(/.*)?$", "ver_notas_estudiante"),
        (r"^/brightspace/course/(?P<ou>\d+)/dropbox/folder/\d+/student/(?P<uid>\d+)/download$", "descargar_entrega"),
        (r"^/brightspace/course/(?P<ou>\d+)/dropbox/folder/\d+/student/(?P<uid>\d+)/feedback$", "ver_retroalimentacion"),
        (r"^/brightspace/course/(?P<ou>\d+)/classlist$", "ver_classlist"),
    )
)

_WRITER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="access-log")


def match(path: str) -> Optional[Tuple[str, Optional[int], Optional[int]]]:
    """(acción, curso, estudiante) si la ruta sirve datos personales."""
    for rx, action in AUDITED_ROUTES:
        m = rx.match(path or "")
        if m:
            gd = m.groupdict()
            ou = int(gd["ou"]) if gd.get("ou") else None
            uid = int(gd["uid"]) if gd.get("uid") else None
            return action, ou, uid
    return None


def _insert(row: Dict[str, Any]) -> None:
    try:
        from app.db.models import AccessLog
        from app.db.session import SessionLocal

        db = SessionLocal()
        try:
            db.add(AccessLog(**row))
            db.commit()
        finally:
            db.close()
    except Exception as e:  # noqa: BLE001 — el registro nunca tumba la petición
        logger.warning("access_log: no se pudo registrar %s (%s)", row.get("action"), str(e)[:120])


def record(*, user_id: Optional[str], user_role: Optional[str], action: str,
           org_unit_id: Optional[int], student_id: Optional[int], path: str, status: int) -> None:
    """Encola el registro (no bloquea)."""
    row = {
        "ts": datetime.utcnow(), "user_id": (user_id or None), "user_role": (user_role or None)[:40] if user_role else None,
        "org_unit_id": org_unit_id, "student_id": student_id, "action": action,
        "path": (path or "")[:255], "status": status,
    }
    try:
        _WRITER.submit(_insert, row)
    except RuntimeError:
        pass  # apagado


def query(*, student_id: Optional[int] = None, user_id: Optional[str] = None,
          org_unit_id: Optional[int] = None, days: int = 30, limit: int = 500) -> List[Dict[str, Any]]:
    """Consulta para el superadmin (más reciente primero). Síncrono."""
    from sqlalchemy import select
    from app.db.models import AccessLog
    from app.db.session import SessionLocal

    db = SessionLocal()
    try:
        q = select(AccessLog).where(AccessLog.ts >= datetime.utcnow() - timedelta(days=max(1, days)))
        if student_id is not None:
            q = q.where(AccessLog.student_id == student_id)
        if user_id:
            q = q.where(AccessLog.user_id == str(user_id))
        if org_unit_id is not None:
            q = q.where(AccessLog.org_unit_id == org_unit_id)
        rows = db.execute(q.order_by(AccessLog.ts.desc()).limit(min(max(1, limit), 2000))).scalars().all()
        return [{
            "ts": r.ts.isoformat() + "Z", "userId": r.user_id, "role": r.user_role, "action": r.action,
            "orgUnitId": r.org_unit_id, "studentId": r.student_id, "status": r.status,
        } for r in rows]
    finally:
        db.close()
