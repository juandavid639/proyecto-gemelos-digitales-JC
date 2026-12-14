"""Persistencia de la IA en Postgres: valoraciones del asistente y textos
generados (resumen semanal, informe del semestre, borradores de alertas).

Funciones síncronas (desde async: ``asyncio.to_thread``). Nunca lanzan: si la
BD falla registran el error y devuelven None/[]/False.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

logger = logging.getLogger("uvicorn.error")


def _iso(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).isoformat()


#|---------- Valoraciones ----------|
def save_feedback(
    *,
    scope: str,
    org_unit_id: Optional[int],
    user_id: Optional[str],
    question: str,
    answer: str,
    rating: int,
    comment: Optional[str] = None,
    model: Optional[str] = None,
) -> bool:
    try:
        from app.db.models import AssistantFeedback
        from app.db.session import SessionLocal

        db = SessionLocal()
        try:
            db.add(AssistantFeedback(
                scope=scope, org_unit_id=org_unit_id, user_id=user_id or None,
                question=question, answer=answer, rating=int(rating),
                comment=(comment or None), model=model, created_at=datetime.utcnow(),
            ))
            db.commit()
            return True
        finally:
            db.close()
    except Exception as e:  # noqa: BLE001
        logger.warning("ai_store: no se pudo guardar la valoración (%s)", e)
        return False


def list_feedback(days: int = 30, limit: int = 200) -> Dict[str, Any]:
    """Valoraciones recientes y totales (para el panel de administración)."""
    try:
        from app.db.models import AssistantFeedback
        from app.db.session import SessionLocal

        since = datetime.utcnow() - timedelta(days=max(1, int(days)))
        db = SessionLocal()
        try:
            rows = (
                db.query(AssistantFeedback)
                .filter(AssistantFeedback.created_at >= since)
                .order_by(AssistantFeedback.created_at.desc())
                .limit(max(1, min(int(limit), 1000)))
                .all()
            )
            items = [
                {
                    "id": r.id, "scope": r.scope, "orgUnitId": r.org_unit_id, "userId": r.user_id,
                    "question": r.question, "answer": r.answer, "rating": r.rating,
                    "comment": r.comment, "model": r.model, "createdAt": _iso(r.created_at),
                }
                for r in rows
            ]
        finally:
            db.close()
    except Exception as e:  # noqa: BLE001
        logger.warning("ai_store: no se pudieron leer las valoraciones (%s)", e)
        items = []
    return {
        "days": days,
        "total": len(items),
        "positive": sum(1 for i in items if i["rating"] > 0),
        "negative": sum(1 for i in items if i["rating"] < 0),
        "items": items,
    }


#|---------- Textos generados ----------|
def save_document(
    kind: str,
    scope_key: str,
    content: str,
    *,
    meta: Optional[Dict[str, Any]] = None,
    model: Optional[str] = None,
    created_by: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    try:
        from app.db.models import AiDocument
        from app.db.session import SessionLocal

        now = datetime.utcnow()
        db = SessionLocal()
        try:
            row = db.query(AiDocument).filter_by(kind=kind, scope_key=str(scope_key)).one_or_none()
            if row is None:
                row = AiDocument(kind=kind, scope_key=str(scope_key))
                db.add(row)
            row.content = content
            row.meta = json.dumps(meta or {}, ensure_ascii=False, default=str)
            row.model = model
            row.created_by = created_by
            row.generated_at = now
            db.commit()
            return _doc(row)
        finally:
            db.close()
    except Exception as e:  # noqa: BLE001
        logger.warning("ai_store: no se pudo guardar %s/%s (%s)", kind, scope_key, e)
        return None


def get_document(kind: str, scope_key: str) -> Optional[Dict[str, Any]]:
    try:
        from app.db.models import AiDocument
        from app.db.session import SessionLocal

        db = SessionLocal()
        try:
            row = db.query(AiDocument).filter_by(kind=kind, scope_key=str(scope_key)).one_or_none()
            return _doc(row) if row else None
        finally:
            db.close()
    except Exception as e:  # noqa: BLE001
        logger.warning("ai_store: no se pudo leer %s/%s (%s)", kind, scope_key, e)
        return None


def _doc(row) -> Dict[str, Any]:
    try:
        meta = json.loads(row.meta) if row.meta else {}
    except (TypeError, ValueError):
        meta = {}
    return {
        "kind": row.kind, "scopeKey": row.scope_key, "content": row.content, "meta": meta,
        "model": row.model, "createdBy": row.created_by, "generatedAt": _iso(row.generated_at),
    }


def is_fresh(doc: Optional[Dict[str, Any]], max_age_s: float) -> bool:
    if not doc or not doc.get("generatedAt"):
        return False
    try:
        generated = datetime.fromisoformat(doc["generatedAt"])
    except ValueError:
        return False
    return (datetime.now(timezone.utc) - generated).total_seconds() < max_age_s
