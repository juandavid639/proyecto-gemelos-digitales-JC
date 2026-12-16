"""Cachés en memoria compartidas por GemeloService (objetos únicos a nivel módulo).

IMPORTANTE: estos dicts deben seguir siendo objetos únicos; los demás módulos
los importan por nombre y los mutan in-place (nunca reasignarlos).

Son cachés POR PROCESO: en ECS cada tarea tiene las suyas, así que solo
ahorran llamadas dentro de una misma tarea (no es un caché distribuido)."""
from __future__ import annotations

import asyncio
import hashlib
import time
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

# Cache TTL en memoria por orgUnitId del índice de outcomes (el build corre
# por-estudiante, así evitamos golpear Brightspace N veces por snapshot).
# Entradas: (monotonic_ts, índice). Un índice VACÍO también se cachea, pero
# con TTL corto (_EMPTY_RESULT_TTL): los cursos sin RA refetcheaban en cada
# build_gemelo (2N llamadas extra por snapshot).
_OUTCOME_SETS_CACHE: Dict[int, Tuple[float, Dict[str, Dict[str, str]]]] = {}
_OUTCOME_SETS_TTL = 600  # 10 min

# Índice de alineaciones (criterio de rúbrica → outcomeId) por curso.
# Puente entre CriteriaOutcome (sin OutcomeId) y outcomeSets, vía el
# endpoint bulk /lo/alignments/. Cacheado igual que outcomeSets.
_ALIGN_CACHE: Dict[int, Tuple[float, Dict[str, List[str]]]] = {}
_ALIGN_TTL = 600  # 10 min

# Índice de alineaciones quiz→outcomeId por curso (para RA evaluados por quiz).
# Se deriva del MISMO payload de /lo/alignments/ que _ALIGN_CACHE (una sola
# llamada llena ambos).
_QUIZ_ALIGN_CACHE: Dict[int, Tuple[float, Dict[str, List[str]]]] = {}
_QUIZ_ALIGN_TTL = 600  # 10 min

# TTL de los resultados vacíos / "no existe" (negative caching).
_EMPTY_RESULT_TTL = 120  # 2 min

# Cache genérico por curso para datos que NO varían por estudiante
# (dropbox folders, grade items, grade categories). Sin esto, build_gemelo()
# refetchea estos recursos N veces por snapshot (N = estudiantes del curso).
# El lock por key evita el stampede: con concurrency=8 en /ra/dashboard los
# primeros 8 builds dispararían el mismo fetch en paralelo.
# Entradas: (time.time() del fetch, data, ttl_segundos). El orden de inserción
# es el orden de antigüedad (se hace pop antes de re-insertar), lo que permite
# desalojar las más viejas cuando se supera _COURSE_DATA_MAX.
_COURSE_DATA_CACHE: Dict[Tuple[str, int], Tuple[float, Any, float]] = {}
_COURSE_DATA_LOCKS: Dict[Tuple[str, int], asyncio.Lock] = {}
_COURSE_DATA_TTL = 300  # 5 min
_COURSE_DATA_MAX = 2000  # tope de entradas (antes crecía sin límite)

# Locks por (tipo, orgUnitId) para deduplicar misses concurrentes de los
# índices de outcomes/alineaciones (ver outcomes.py).
_INDEX_LOCKS: Dict[Tuple[str, int], asyncio.Lock] = {}

# Memo corto de /grades/values/{userId}/ por (alcance del llamador, curso,
# estudiante). Overview, /students y /ra/dashboard construidos a la vez
# comparten UNA llamada por estudiante. Solo se cachean respuestas exitosas;
# las excepciones se propagan (se comparten solo entre llamadas simultáneas,
# nunca se guardan).
_USER_GRADE_VALUES_CACHE: Dict[Tuple[str, int, int], Tuple[float, Any]] = {}
_USER_GRADE_VALUES_INFLIGHT: Dict[Tuple[str, int, int], "asyncio.Future[Any]"] = {}
_USER_GRADE_VALUES_TTL = 60  # 1 min
_USER_GRADE_VALUES_MAX = 5000


def _fresh_course_data(key: Tuple[str, int]) -> Tuple[bool, Any]:
    hit = _COURSE_DATA_CACHE.get(key)
    if hit and (time.time() - hit[0]) < hit[2]:
        return True, hit[1]
    return False, None


def _evict_course_data() -> None:
    """Mantiene _COURSE_DATA_CACHE bajo _COURSE_DATA_MAX: primero descarta
    los expirados y, si aún sobra, los más antiguos. También poda los locks
    huérfanos (sin entrada y sin nadie esperándolos)."""
    if len(_COURSE_DATA_CACHE) > _COURSE_DATA_MAX:
        now = time.time()
        for k, (ts, _data, ttl) in list(_COURSE_DATA_CACHE.items()):
            if (now - ts) >= ttl:
                _COURSE_DATA_CACHE.pop(k, None)
        while len(_COURSE_DATA_CACHE) > _COURSE_DATA_MAX:
            _COURSE_DATA_CACHE.pop(next(iter(_COURSE_DATA_CACHE)), None)
    if len(_COURSE_DATA_LOCKS) > _COURSE_DATA_MAX:
        for k, lock in list(_COURSE_DATA_LOCKS.items()):
            if k not in _COURSE_DATA_CACHE and not lock.locked():
                _COURSE_DATA_LOCKS.pop(k, None)


async def _get_course_data_cached(
    kind: str,
    orgUnitId: int,
    fetch: Callable[[], Awaitable[Any]],
    ttl: Optional[float] = None,
    empty_ttl: Optional[float] = None,
) -> Any:
    """Devuelve `fetch()` cacheado por (kind, orgUnitId) con TTL y dedup.

    `ttl` sobreescribe el TTL por defecto (_COURSE_DATA_TTL). Si se pasa
    `empty_ttl`, un resultado vacío/None se cachea con ese TTL (negative
    caching). Las excepciones de `fetch` nunca se cachean."""
    key = (kind, int(orgUnitId))
    found, data = _fresh_course_data(key)
    if found:
        return data
    lock = _COURSE_DATA_LOCKS.setdefault(key, asyncio.Lock())
    async with lock:
        found, data = _fresh_course_data(key)
        if found:
            return data
        data = await fetch()
        eff_ttl = float(ttl if ttl is not None else _COURSE_DATA_TTL)
        if empty_ttl is not None and not data:
            eff_ttl = float(empty_ttl)
        _COURSE_DATA_CACHE.pop(key, None)
        _COURSE_DATA_CACHE[key] = (time.time(), data, eff_ttl)
        _evict_course_data()
        return data


def _index_lock(kind: str, orgUnitId: int) -> asyncio.Lock:
    """Lock por (kind, curso) para los índices de RA. Acotado: si crece mucho
    se podan los locks libres."""
    key = (kind, int(orgUnitId))
    lock = _INDEX_LOCKS.get(key)
    if lock is None:
        if len(_INDEX_LOCKS) > _COURSE_DATA_MAX:
            for k, lk in list(_INDEX_LOCKS.items()):
                if not lk.locked():
                    _INDEX_LOCKS.pop(k, None)
        lock = _INDEX_LOCKS.setdefault(key, asyncio.Lock())
    return lock


def _is_absent_error(err: BaseException, codes: Tuple[int, ...] = (404,)) -> bool:
    """True si el error de Brightspace es un "no existe" definitivo (p. ej.
    404). Mismo criterio de texto que _is_404 en student_twin."""
    msg = str(err or "")
    for code in codes:
        if (
            f"Brightspace error {code}" in msg
            or f" {code} " in msg
            or msg.strip().startswith(str(code))
        ):
            return True
    return False


def _caller_scope(bs: Any) -> str:
    """Identidad (hasheada) del llamador detrás de un cliente Brightspace.

    Lo que devuelve Brightspace depende del token (un estudiante solo ve sus
    notas publicadas; el docente ve también las no publicadas), así que los
    cachés de datos por estudiante se separan por llamador: nunca se sirve a
    un usuario lo que se leyó con los permisos de otro. Prioridad igual a
    _resolve_token: tokens explícitos > session id del request. Para clientes
    sin credenciales resolubles (tests, fakes) se usa la identidad del objeto.
    """
    raw = ""
    tokens = getattr(bs, "_tokens", None)
    if isinstance(tokens, dict) and tokens.get("access_token"):
        raw = "tok:" + str(tokens.get("access_token"))
    else:
        request = getattr(bs, "_request", None)
        if request is not None:
            try:
                from app.services.brightspace_client import _extract_session_id_any
                sid = _extract_session_id_any(request)
            except Exception:  # noqa: BLE001
                sid = None
            if sid:
                raw = "sid:" + str(sid)
    if not raw:
        raw = f"obj:{id(bs)}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _consume_task_exception(task: "asyncio.Future[Any]") -> None:
    # Evita "Task exception was never retrieved" si todos los que esperaban
    # la tarea compartida fueron cancelados.
    if not task.cancelled():
        task.exception()


def _evict_user_grade_values() -> None:
    if len(_USER_GRADE_VALUES_CACHE) <= _USER_GRADE_VALUES_MAX:
        return
    now = time.monotonic()
    for k, (ts, _data) in list(_USER_GRADE_VALUES_CACHE.items()):
        if (now - ts) >= _USER_GRADE_VALUES_TTL:
            _USER_GRADE_VALUES_CACHE.pop(k, None)
    while len(_USER_GRADE_VALUES_CACHE) > _USER_GRADE_VALUES_MAX:
        _USER_GRADE_VALUES_CACHE.pop(next(iter(_USER_GRADE_VALUES_CACHE)), None)


async def get_user_grade_values_cached(bs: Any, orgUnitId: int, userId: int) -> Any:
    """`bs.list_grade_values_for_user(ou, uid)` con memo corto (60 s).

    - Clave (alcance del llamador, ou, uid): no se comparte entre usuarios
      con permisos distintos.
    - Dedup en vuelo: llamadas simultáneas con la misma clave comparten UNA
      petición a Brightspace (la tarea va protegida con shield, así que
      cancelar a un llamador no cancela a los demás).
    - Solo se cachean resultados exitosos; las excepciones se propagan.
    - El resultado es compartido: los llamadores solo deben leerlo.
    """
    key = (_caller_scope(bs), int(orgUnitId), int(userId))
    hit = _USER_GRADE_VALUES_CACHE.get(key)
    if hit and (time.monotonic() - hit[0]) < _USER_GRADE_VALUES_TTL:
        return hit[1]

    task = _USER_GRADE_VALUES_INFLIGHT.get(key)
    if task is None:
        async def _run() -> Any:
            try:
                data = await bs.list_grade_values_for_user(orgUnitId, userId)
                _USER_GRADE_VALUES_CACHE.pop(key, None)
                _USER_GRADE_VALUES_CACHE[key] = (time.monotonic(), data)
                _evict_user_grade_values()
                return data
            finally:
                if _USER_GRADE_VALUES_INFLIGHT.get(key) is task:
                    _USER_GRADE_VALUES_INFLIGHT.pop(key, None)

        task = asyncio.ensure_future(_run())
        task.add_done_callback(_consume_task_exception)
        _USER_GRADE_VALUES_INFLIGHT[key] = task
    return await asyncio.shield(task)


def clear_all_caches() -> None:
    """Vacía todos los cachés de este módulo (tests / invalidación manual)."""
    _OUTCOME_SETS_CACHE.clear()
    _ALIGN_CACHE.clear()
    _QUIZ_ALIGN_CACHE.clear()
    _COURSE_DATA_CACHE.clear()
    _COURSE_DATA_LOCKS.clear()
    _INDEX_LOCKS.clear()
    _USER_GRADE_VALUES_CACHE.clear()
    _USER_GRADE_VALUES_INFLIGHT.clear()
