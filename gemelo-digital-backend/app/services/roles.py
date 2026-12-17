"""Roles institucionales (tabla user_roles) y alcance por área/categoría.

Roles que asigna el superadmin desde el Panel de Administración:

  - lector_coordinacion: ve el panel de coordinación de TODOS los cursos, solo
    con datos guardados (equivale a COORDINATOR_VIEWER_IDS, que sigue
    funcionando: ver app/api/course_auth.py).
  - director_programa: como el lector, pero solo los cursos cuya área (FIN,
    MAT…) y categoría (PREGRADO/POSGRADO…) estén en su alcance.
  - vicerrectoria: solo el tablero institucional agregado (sin datos
    individuales de estudiantes).

Alcance (`scope`): {"areas": ["FIN", …], "categories": ["PREGRADO", …]}.
Una lista vacía no restringe esa dimensión, pero un alcance sin áreas NI
categorías no da acceso a ningún curso (fail-closed).

Los roles de un usuario se cachean ~60 s por proceso; cualquier cambio desde
la API invalida su entrada. Las funciones de BD son síncronas: desde código
async se usa ``get_roles`` (asyncio.to_thread).
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import time
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Tuple

logger = logging.getLogger("uvicorn.error")

ROLE_DIRECTOR = "director_programa"
ROLE_VICERRECTORIA = "vicerrectoria"
ROLE_LECTOR = "lector_coordinacion"
VALID_ROLES = (ROLE_DIRECTOR, ROLE_VICERRECTORIA, ROLE_LECTOR)

ROLES_TTL_S = 60.0
_CACHE_MAX = 2000
_CACHE: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}
_LOCK = threading.Lock()

NO_AREA = "SIN ÁREA"
SCOPE_LIST_MAX = 60


#|---------- Área y categoría de un curso ----------|
# "202710 1ER PREGRADO / POSGRADO CONTABILIDAD (FIN-05633-S01)" → FIN
_AREA_IN_PARENS = re.compile(r"\(\s*([A-Za-z]{2,10})\s*-")
_AREA_IN_CODE = re.compile(r"(?:^|[^A-Za-z])([A-Za-z]{2,10})-\d")
_SEMESTER_PREFIX = re.compile(r"^20\d{2}(?:10|20|30)\s*[-·_]?\s*", re.IGNORECASE)


def course_area(name: Any, code: Any = None) -> str:
    """Área académica del curso: las letras antes del primer guion dentro del
    paréntesis del nombre. Sin paréntesis se intenta con el código
    ("…FIN-05633…"); si tampoco, ``SIN ÁREA``."""
    text = str(name or "")
    m = _AREA_IN_PARENS.search(text)
    if m:
        return m.group(1).upper()
    for candidate in (str(code or ""), text):
        m = _AREA_IN_CODE.search(candidate)
        if m:
            return m.group(1).upper()
    return NO_AREA


def course_category(name: Any) -> str:
    """Categoría del curso (espejo de extractCategory en
    src/pages/coordinator/coordinatorUtils.js)."""
    text = _SEMESTER_PREFIX.sub("", str(name or "").strip())
    upper = text.upper()
    if "PREGRADO" in upper:
        return "PREGRADO"
    if re.search(r"POSGRADO|MAESTR|DOCTORADO", upper):
        return "POSGRADO"
    if "AULA" in upper:
        return "AULA"
    if "DESARROLLO" in upper:
        return "DESARROLLO"
    if "DIPLOMADO" in upper:
        return "DIPLOMADO"
    if "EDUCACI" in upper:
        return "EDUCACIÓN CONTINUA"
    words = [w for w in text.split() if w and not w.isdigit()]
    return words[0].upper() if words else "SIN CATEGORÍA"


def normalize_scope(scope: Any) -> Dict[str, List[str]]:
    """{"areas": [...], "categories": [...]} en mayúsculas, sin duplicados."""
    if isinstance(scope, str):
        try:
            scope = json.loads(scope)
        except (TypeError, ValueError):
            scope = None
    scope = scope if isinstance(scope, dict) else {}

    def _clean(values: Any) -> List[str]:
        if not isinstance(values, (list, tuple, set)):
            return []
        out = []
        for v in values:
            s = str(v or "").strip().upper()[:40]
            if s and s not in out:
                out.append(s)
        return sorted(out)[:SCOPE_LIST_MAX]

    return {"areas": _clean(scope.get("areas")), "categories": _clean(scope.get("categories"))}


def scope_is_empty(scope: Optional[Dict[str, Any]]) -> bool:
    sc = normalize_scope(scope)
    return not sc["areas"] and not sc["categories"]


def course_in_scope(course: Dict[str, Any], scope: Optional[Dict[str, Any]]) -> bool:
    """True si el curso cae en el alcance. Alcance vacío → False."""
    sc = normalize_scope(scope)
    if not sc["areas"] and not sc["categories"]:
        return False
    name = (course or {}).get("name")
    if sc["areas"] and course_area(name, (course or {}).get("code")) not in sc["areas"]:
        return False
    if sc["categories"] and course_category(name) not in sc["categories"]:
        return False
    return True


def merge_scopes(scopes: Iterable[Optional[Dict[str, Any]]]) -> Dict[str, List[str]]:
    areas: set = set()
    cats: set = set()
    for s in scopes:
        sc = normalize_scope(s)
        areas.update(sc["areas"])
        cats.update(sc["categories"])
    return {"areas": sorted(areas), "categories": sorted(cats)}


def scope_key(scope: Optional[Dict[str, Any]]) -> str:
    """Clave estable del alcance (para compartir informes entre iguales)."""
    sc = normalize_scope(scope)
    return "a=" + ",".join(sc["areas"]) + ";c=" + ",".join(sc["categories"])


#|---------- Persistencia ----------|
def _row_dict(row: Any) -> Dict[str, Any]:
    return {
        "user_id": str(row.user_id),
        "role": str(row.role),
        "scope": normalize_scope(row.scope) if row.role == ROLE_DIRECTOR else None,
        "display_name": row.display_name or "",
        "granted_by": row.granted_by or "",
        "created_at": row.created_at.isoformat() + "Z" if row.created_at else None,
        "updated_at": row.updated_at.isoformat() + "Z" if row.updated_at else None,
    }


def _load_from_db(user_id: str) -> List[Dict[str, Any]]:
    """Roles del usuario desde Postgres. Si la BD falla devuelve [] (sin
    privilegios: fail-closed)."""
    try:
        from app.db.models import UserRole
        from app.db.session import SessionLocal

        db = SessionLocal()
        try:
            rows = db.query(UserRole).filter(UserRole.user_id == str(user_id)).all()
            return [
                {"role": r["role"], "scope": r["scope"]}
                for r in (_row_dict(x) for x in rows)
                if r["role"] in VALID_ROLES
            ]
        finally:
            db.close()
    except Exception as e:  # noqa: BLE001
        logger.warning("roles: no se pudieron leer los roles de %s (%s)", user_id, e)
        return []


def clear_cache() -> None:
    with _LOCK:
        _CACHE.clear()


def invalidate(user_id: Any) -> None:
    with _LOCK:
        _CACHE.pop(str(user_id or ""), None)


def _cached(uid: str) -> Optional[List[Dict[str, Any]]]:
    with _LOCK:
        hit = _CACHE.get(uid)
    if hit and (time.monotonic() - hit[0]) < ROLES_TTL_S:
        return [dict(r) for r in hit[1]]
    return None


def _remember(uid: str, roles: List[Dict[str, Any]]) -> None:
    with _LOCK:
        if len(_CACHE) >= _CACHE_MAX:
            _CACHE.clear()
        _CACHE[uid] = (time.monotonic(), [dict(r) for r in roles])


def get_roles_sync(user_id: Any) -> List[Dict[str, Any]]:
    """[{role, scope}] del usuario (caché de 60 s). Síncrona: desde código
    async, llamar antes a ``get_roles`` para no bloquear el event loop."""
    uid = str(user_id or "").strip()
    if not uid:
        return []
    hit = _cached(uid)
    if hit is not None:
        return hit
    roles = _load_from_db(uid)
    _remember(uid, roles)
    return [dict(r) for r in roles]


async def get_roles(user_id: Any) -> List[Dict[str, Any]]:
    """Versión async de get_roles_sync (la BD se consulta en un hilo)."""
    uid = str(user_id or "").strip()
    if not uid:
        return []
    hit = _cached(uid)
    if hit is not None:
        return hit
    return await asyncio.to_thread(get_roles_sync, uid)


def list_all() -> List[Dict[str, Any]]:
    """Todas las asignaciones (para el Panel de Administración)."""
    from app.db.models import UserRole
    from app.db.session import SessionLocal

    db = SessionLocal()
    try:
        rows = db.query(UserRole).order_by(UserRole.role, UserRole.display_name, UserRole.user_id).all()
        return [_row_dict(r) for r in rows]
    finally:
        db.close()


def upsert(
    user_id: str,
    role: str,
    scope: Optional[Dict[str, Any]],
    display_name: Optional[str],
    granted_by: Optional[str],
) -> Dict[str, Any]:
    """Crea o actualiza la asignación (user_id, role)."""
    from app.db.models import UserRole
    from app.db.session import SessionLocal

    if role not in VALID_ROLES:
        raise ValueError(f"Rol no válido: {role}")
    now = datetime.utcnow()
    payload = json.dumps(normalize_scope(scope), ensure_ascii=False) if role == ROLE_DIRECTOR else None
    db = SessionLocal()
    try:
        row = (
            db.query(UserRole)
            .filter(UserRole.user_id == str(user_id), UserRole.role == role)
            .one_or_none()
        )
        if row is None:
            row = UserRole(user_id=str(user_id), role=role, created_at=now)
            db.add(row)
        row.scope = payload
        row.display_name = (display_name or "").strip()[:200] or None
        row.granted_by = str(granted_by or "")[:50] or None
        row.updated_at = now
        db.commit()
        out = _row_dict(row)
    finally:
        db.close()
    invalidate(user_id)
    return out


def delete(user_id: str, role: str) -> bool:
    """Elimina la asignación. False si no existía."""
    from app.db.models import UserRole
    from app.db.session import SessionLocal

    db = SessionLocal()
    try:
        n = (
            db.query(UserRole)
            .filter(UserRole.user_id == str(user_id), UserRole.role == role)
            .delete(synchronize_session=False)
        )
        db.commit()
    finally:
        db.close()
    invalidate(user_id)
    return bool(n)
