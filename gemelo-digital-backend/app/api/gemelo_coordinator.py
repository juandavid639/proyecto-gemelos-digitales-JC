# app/api/gemelo_coordinator.py
"""Vista de coordinador: resumen de actividad docente por curso.
Se monta bajo el router principal de gemelo (prefix /gemelo).

- GET  /gemelo/coordinator/course/{orgUnitId}/summary  (profesor del curso o superadmin)
- GET  /gemelo/coordinator/courses?semesterId=  cursos de un semestre real
  (estructura organizacional de Brightspace), limitados a los cursos donde el
  usuario es profesor/coordinador; el superadmin ve todos los del semestre.
- GET  /gemelo/coordinator/overview?semesterId=  cursos del semestre + último
  estado guardado de cada uno (página principal; sin llamadas de resumen).
- POST /gemelo/coordinator/summary/batch  {orgUnitIds: [int]} (máx. 60)
  Reemplaza las N llamadas a /overview que hacía el navegador. Los cursos
  que el usuario no puede ver devuelven {"error": "forbidden"}.

Lectores de coordinación (COORDINATOR_VIEWER_IDS o rol lector_coordinacion):
ven los cursos del semestre que guardó el superadmin y el estado guardado de
cada uno, sin consultar Brightspace y sin poder recalcular. Solo pueden leer
resúmenes de cursos que estén en alguna lista guardada.

Directores de programa (rol director_programa): igual que el lector, pero
limitados a los cursos de su alcance (áreas/categorías).

Vicerrectoría (sin otro rol): 403 en todo este panel; solo ve el tablero
institucional agregado (gemelo_institutional.py).
"""
import asyncio
import copy
import time
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from app.rate_limit import limiter
from app.services.gemelo_service import GemeloService
from app.services.coordinator_summary import (
    BATCH_MAX,
    BrightspaceSummarySource,
    build_summaries_batch,
    get_course_summary,
    stored_summaries,
)
from app.api.deps import _auth_headers, _get_whoami_id, _require_token_from_request
from app.services.brightspace.enrollments import (
    _collect_semesters,
    enrollment_role_name,
    fetch_semester_course_offerings,
    merged_own_enrollments,
)
from app.services.role_utils import _is_student_role
from app.api.gemelo_shared import get_service, _http500
from app.api.course_auth import (
    _is_super_admin_session,
    _session_from_request,
    coordinator_scope,
    get_course_access,
    is_coordinator_viewer_session,
    is_vicerrectoria_only_session,
    require_course_staff,
    warm_session_roles,
)
from app.services import coordinator_summary_store as summary_store
from app.services import roles as roles_service

router = APIRouter()


class CoordinatorBatchIn(BaseModel):
    orgUnitIds: List[int]
    # True = ignorar la caché (memoria y Postgres) y recalcular ("Actualizar todo").
    refresh: bool = False
    # True = solo el estado guardado, sin consultar Brightspace.
    cachedOnly: bool = False


def _source_for(request: Request, svc: GemeloService) -> BrightspaceSummarySource:
    token, err = _require_token_from_request(request)
    if err:
        raise HTTPException(
            status_code=401,
            detail="No autenticado. Inicia sesión en /auth/brightspace/login",
        )
    return BrightspaceSummarySource(svc.bs, _auth_headers(token), svc)


def _own_staff_roles(enrollments: List[Dict[str, Any]]) -> Dict[str, str]:
    """{orgUnitId: rolName} de las matrículas propias que NO son de estudiante."""
    out: Dict[str, str] = {}
    for it in enrollments:
        ou = it.get("OrgUnit") or {}
        ou_id = ou.get("Id") or ou.get("id")
        if ou_id is None:
            continue
        role = (
            (it.get("Access") or {}).get("ClasslistRoleName")
            or (it.get("Role") or {}).get("Name")
            or enrollment_role_name((it.get("Role") or {}).get("Id"))
            or ""
        )
        if role and not _is_student_role(role):
            out[str(ou_id)] = role
    return out


#|---------- Cursos del semestre (con caché por usuario) ----------|
COURSES_TTL_S = 900.0   # la lista de cursos de un semestre cambia poco
_COURSES_CACHE_MAX = 300
_COURSES_CACHE: Dict[Tuple[str, int], Tuple[float, Dict[str, Any]]] = {}


def clear_courses_cache() -> None:
    _COURSES_CACHE.clear()
    _SAVED_INDEX.clear()


#|---------- Lectores y directores: solo cursos de las listas guardadas ----------|
SAVED_INDEX_TTL_S = 60.0
_SAVED_INDEX: Dict[str, Tuple[float, Dict[str, Dict[str, Any]]]] = {}


async def _saved_courses_index() -> Dict[str, Dict[str, Any]]:
    """{orgUnitId: curso} de TODAS las listas de semestre guardadas (caché
    de 60 s; se invalida cuando el superadmin guarda una lista)."""
    now_m = time.monotonic()
    hit = _SAVED_INDEX.get("all")
    if hit and (now_m - hit[0]) < SAVED_INDEX_TTL_S:
        return hit[1]
    data = await asyncio.to_thread(summary_store.load_all_semester_courses)
    idx: Dict[str, Dict[str, Any]] = {}
    for sem in (data or {}).values():
        for c in ((sem or {}).get("items") or []):
            if isinstance(c, dict) and str(c.get("id") or "").isdigit():
                idx[str(int(c["id"]))] = c
    _SAVED_INDEX["all"] = (now_m, idx)
    return idx


async def _viewer_can_read(ou: int, scope: Optional[Dict[str, Any]]) -> bool:
    """El lector solo lee cursos que existan en alguna lista guardada; el
    director, además, dentro de su alcance."""
    course = (await _saved_courses_index()).get(str(int(ou)))
    if course is None:
        return False
    return scope is None or roles_service.course_in_scope(course, scope)


async def _session_ctx(request: Request) -> Tuple[Dict[str, Any], bool, Optional[Dict[str, Any]]]:
    """(sesión, es_lector_o_director, alcance). Vicerrectoría → 403."""
    sess = _session_from_request(request) or {}
    await warm_session_roles(sess)
    if is_vicerrectoria_only_session(sess):
        raise HTTPException(
            status_code=403,
            detail="Tu rol tiene acceso solo al tablero institucional agregado.",
        )
    viewer = is_coordinator_viewer_session(sess)
    return sess, viewer, (coordinator_scope(sess) if viewer else None)


_FORBIDDEN_VIEWER = "Este curso no está en los períodos guardados de tu alcance."


async def _semester_courses_for(request: Request, semesterId: int, *, refresh: bool = False) -> Dict[str, Any]:
    """Cursos de un semestre según la estructura de Brightspace (los nombres
    de los cursos actuales no traen el código del período). Un coordinador o
    profesor solo recibe los cursos donde tiene una matrícula de staff; el
    superadmin recibe todos los del semestre. Se cachea 15 min por usuario."""
    token, err = _require_token_from_request(request)
    if err:
        raise HTTPException(status_code=401, detail="No autenticado. Inicia sesión en /auth/brightspace/login")
    headers = _auth_headers(token)
    sess, viewer, scope = await _session_ctx(request)
    if viewer:
        stored = await asyncio.to_thread(summary_store.load_semester_courses, semesterId)
        if stored is None:
            raise HTTPException(
                status_code=409,
                detail="Aún no hay datos guardados de este período. Se guardan cuando el administrador lo consulta.",
            )
        if scope is not None:
            # Director de programa: solo los cursos de su alcance.
            items = [c for c in (stored.get("items") or []) if roles_service.course_in_scope(c, scope)]
            stored = {**stored, "items": items, "count": len(items)}
        return stored
    is_super = _is_super_admin_session(sess)
    uid = str(sess.get("user_id") or "")
    if not uid and not is_super:
        uid2, _ = await _get_whoami_id(headers)
        uid = str(uid2 or "")
    cache_key = ("super" if is_super else uid, int(semesterId))
    now_m = time.monotonic()
    hit = _COURSES_CACHE.get(cache_key) if cache_key[0] else None
    if hit and not refresh and (now_m - hit[0]) < COURSES_TTL_S:
        return copy.deepcopy(hit[1])

    semesters: List[Dict[str, Any]] = []
    await _collect_semesters(headers, semesters)
    sem = next(
        (s for s in semesters if str(s.get("Identifier") or s.get("Id") or "") == str(semesterId)),
        None,
    )
    if sem is None:
        raise HTTPException(status_code=404, detail="Semestre no encontrado")
    offerings = await fetch_semester_course_offerings(headers, sem)

    if is_super:
        items = [{**o, "roleName": "Super Administrator"} for o in offerings]
    else:
        if not offerings:
            # Brightspace no le deja leer la estructura del semestre a este
            # usuario: se usa la lista que guardó el superadmin. El alcance lo
            # siguen definiendo SUS matrículas de staff (filtro de abajo).
            saved = await asyncio.to_thread(summary_store.load_semester_courses, int(semesterId))
            offerings = [
                {k: v for k, v in c.items() if k != "roleName"}
                for c in ((saved or {}).get("items") or [])
            ]
        auth_user_id, err_uid = await _get_whoami_id(headers)
        _, _, merged = await merged_own_enrollments(headers, auth_user_id, err_uid, limit=5000)
        staff = _own_staff_roles(merged)
        items = [{**o, "roleName": staff[str(o["id"])]} for o in offerings if str(o["id"]) in staff]

    items.sort(key=lambda c: str(c.get("name") or "").lower())
    result = {
        "semester": {
            "id": semesterId,
            "code": str(sem.get("Code") or ""),
            "name": str(sem.get("Name") or ""),
        },
        "count": len(items),
        "items": items,
    }
    if cache_key[0]:
        if len(_COURSES_CACHE) >= _COURSES_CACHE_MAX:
            _COURSES_CACHE.clear()
        _COURSES_CACHE[cache_key] = (now_m, copy.deepcopy(result))
    if is_super and items:
        # La lista completa del semestre alimenta a los lectores de coordinación
        # (vacía = Brightspace falló: no se pisa la lista buena).
        await asyncio.to_thread(summary_store.save_semester_courses, int(semesterId), result)
        _SAVED_INDEX.clear()
    return result


@router.get("/coordinator/courses")
@limiter.limit("30/minute")
async def coordinator_semester_courses(
    request: Request,
    semesterId: int = Query(..., description="Id de la unidad organizativa del semestre"),
    refresh: bool = Query(False, description="Ignora la caché de 15 minutos."),
):
    """Cursos del semestre donde el usuario es staff (todos si es superadmin)."""
    try:
        return await _semester_courses_for(request, semesterId, refresh=refresh)
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        _http500(e, "coordinator_semester_courses", semesterId=semesterId)


@router.get("/coordinator/overview")
@limiter.limit("30/minute")
async def coordinator_overview(
    request: Request,
    semesterId: int = Query(..., description="Id de la unidad organizativa del semestre"),
    refresh: bool = Query(False, description="Recarga la lista de cursos del semestre."),
):
    """Global del semestre para la página principal: cursos del usuario y el
    último estado GUARDADO de cada uno (no consulta resúmenes en Brightspace).
    Los cursos sin resumen guardado vienen como {"pending": true}; el
    navegador los calcula aparte con /coordinator/summary/batch."""
    try:
        data = await _semester_courses_for(request, semesterId, refresh=refresh)
        ids = [int(c["id"]) for c in data["items"] if str(c.get("id") or "").isdigit()]
        data["summaries"] = await stored_summaries(ids)
        return data
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        _http500(e, "coordinator_overview", semesterId=semesterId)


@router.get("/coordinator/course/{orgUnitId}/summary")
@limiter.limit("60/minute")
async def coordinator_course_summary(
    request: Request,
    orgUnitId: int,
    refresh: bool = Query(False, description="Ignora la caché de 10 minutos."),
    svc: GemeloService = Depends(get_service),
):
    """Resumen de actividad docente del curso: profesores, reporte de notas
    por corte, contenido, actividades, backlog de calificación y riesgo.
    Cada sección falla de forma aislada ({"error": "..."}).
    Un lector de coordinación recibe solo el estado guardado (y solo de
    cursos de las listas guardadas; el director, dentro de su alcance)."""
    _sess, viewer, scope = await _session_ctx(request)
    if viewer:
        if not await _viewer_can_read(orgUnitId, scope):
            raise HTTPException(status_code=403, detail=_FORBIDDEN_VIEWER)
        return await get_course_summary(None, orgUnitId, cached_only=True)
    await require_course_staff(request, orgUnitId)
    src = _source_for(request, svc)
    try:
        return await get_course_summary(src, orgUnitId, refresh=refresh)
    except Exception as e:
        _http500(e, "coordinator_course_summary", orgUnitId=orgUnitId)


@router.post("/coordinator/summary/batch")
@limiter.limit("20/minute")
async def coordinator_summary_batch(
    request: Request,
    body: CoordinatorBatchIn,
    svc: GemeloService = Depends(get_service),
):
    """Resúmenes de hasta 60 cursos (concurrencia 4)."""
    ids = list(dict.fromkeys(int(x) for x in (body.orgUnitIds or [])))
    if not ids:
        raise HTTPException(status_code=400, detail="orgUnitIds no puede estar vacío.")
    if len(ids) > BATCH_MAX:
        raise HTTPException(
            status_code=400,
            detail=f"Máximo {BATCH_MAX} cursos por solicitud.",
        )
    _sess, viewer, scope = await _session_ctx(request)
    if viewer:
        # Solo lo guardado: el lector nunca dispara cálculos contra Brightspace,
        # y solo de cursos de las listas guardadas (director: en su alcance).
        async def _authorize(ou: int) -> bool:
            return await _viewer_can_read(ou, scope)

        async def _summarize(ou: int) -> Dict[str, Any]:
            return await get_course_summary(None, ou, cached_only=True)
    else:
        src = _source_for(request, svc)

        async def _authorize(ou: int) -> bool:
            access = await get_course_access(request, ou)
            return bool(access.get("isInstructor"))

        async def _summarize(ou: int) -> Dict[str, Any]:
            return await get_course_summary(src, ou, refresh=body.refresh, cached_only=body.cachedOnly)

    try:
        return await build_summaries_batch(ids, authorize=_authorize, summarize=_summarize)
    except Exception as e:
        _http500(e, "coordinator_summary_batch", count=len(ids))


#|---------- Informe IA del semestre ----------|
class CoordinatorReportIn(BaseModel):
    semesterId: int
    refresh: bool = False


@router.post("/coordinator/report")
@limiter.limit("6/minute")
async def coordinator_ai_report(request: Request, body: CoordinatorReportIn):
    """Informe del semestre redactado por la IA con el estado GUARDADO de los
    cursos del usuario (qué profesores necesitan apoyo y por qué). Se guarda
    6 h por usuario y semestre; `refresh` lo regenera."""
    from app.config import settings
    from app.services import ai_reports
    from app.services.course_assistant import error_message

    if not settings.anthropic_api_key:
        raise HTTPException(status_code=503, detail="La IA no está configurada (falta ANTHROPIC_API_KEY).")
    try:
        data = await _semester_courses_for(request, body.semesterId)
        ids = [int(c["id"]) for c in data["items"] if str(c.get("id") or "").isdigit()]
        summaries = await stored_summaries(ids)
        sess, viewer, scope = await _session_ctx(request)
        # El lector ve los mismos cursos que el superadmin: comparte su informe
        # y no puede regenerarlo (cada informe consume la API de IA). El
        # director recibe el informe de SUS cursos, desde lo guardado, con
        # clave por alcance (la comparten los directores con el mismo
        # alcance); el límite de uno por semana lo aplica ai_reports.
        if viewer and scope is not None:
            user_key = "dir:" + roles_service.scope_key(scope)
        elif viewer or _is_super_admin_session(sess):
            user_key = "super"
        else:
            user_key = str(sess.get("user_id") or "")
        report = await ai_reports.semester_report(
            dict(data["semester"]), data["items"], summaries,
            scope_key=f"{body.semesterId}:{user_key}", refresh=body.refresh and not (viewer and scope is None),
            user_id=str(sess.get("user_id") or ""),
        )
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=error_message(e))
    if report.get("error") == "sin_datos":
        raise HTTPException(
            status_code=409,
            detail="Aún no hay datos guardados de los cursos de este período. Calcúlalos primero en el panel.",
        )
    return report
