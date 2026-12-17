"""Plan del estudiante: "¿Qué necesito para aprobar?" y "Mi semestre".

Dos capas:

1. Matemática PURA (sin red): `plan_items_from_gradebook`,
   `detect_reliability`, `compute_plan`, `risk_from_pct`,
   `upcoming_items`, `semester_sort_key`. Se prueban con tests unitarios.

2. Lectura de datos (`build_student_course_plan`): arma el plan de UN
   estudiante en UN curso con los helpers cacheados de GemeloService
   (ítems del libro, notas del propio estudiante, carpetas de entrega,
   fecha de inicio del curso y calificación final). Es mucho más liviano
   que build_gemelo (no lee rúbricas ni resultados de aprendizaje), por eso
   "Mi semestre" puede recorrer todos los cursos del estudiante.

Supuesto del cálculo: la nota del curso es el promedio ponderado de las
actividades por su peso en Brightspace (`Weight`). Si el libro calcula la
nota con fórmulas/cortes o los pesos no suman 100 %, ese supuesto no se
cumple y el resultado se marca como `confiabilidad: "aproximada"`.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

from app.services.common_utils import _as_dict
from app.services.grade_filters import _is_graded, averaged_item_ids
from app.services.text_utils import _is_corte_item
from app.services.gemelo.due_dates import _fill_dropbox_due_dates, _due_date_for_grade_item
from app.services.gemelo.caches import (
    _caller_scope,
    _get_course_data_cached,
    get_user_grade_values_cached,
)

logger = logging.getLogger("uvicorn.error")

# Nota mínima aprobatoria en CESA: 6.0/10 = 60 % (igual que PASS_PCT del frontend).
PASS_PCT = 60.0
# Por encima de este promedio requerido el objetivo se considera "difícil".
HARD_PCT = 90.0
# Tolerancia para considerar que los pesos "suman 100 %".
_WEIGHT_SUM_MIN = 95.0
_WEIGHT_SUM_MAX = 105.0
# Ventana de "próximas entregas" en Mi semestre.
UPCOMING_DAYS = 14

_SUBTOTAL_TYPES = {"formula", "calculated"}

STATUS_SECURED = "aprobado_asegurado"
STATUS_REACHABLE = "alcanzable"
STATUS_HARD = "dificil"
STATUS_UNREACHABLE = "no_alcanzable"
STATUS_NO_DATA = "sin_datos"

MSG_FORMULA = (
    "Tu curso calcula la nota con fórmulas o cortes en Brightspace; los pesos "
    "de cada actividad pueden no reflejar ese cálculo. Toma este resultado como "
    "una guía, no como una cifra exacta."
)
MSG_WEIGHT_SUM = (
    "Los pesos de las actividades en Brightspace no suman 100 %; ajustamos las "
    "proporciones, así que el resultado es aproximado."
)
MSG_NO_WEIGHTS = (
    "Las actividades no tienen peso configurado en Brightspace; supusimos que "
    "todas valen lo mismo, así que el resultado es aproximado."
)


# ─────────────────────────────────────────────────────────────────────────────
# Matemática pura
# ─────────────────────────────────────────────────────────────────────────────

def _to_float(v: Any) -> Optional[float]:
    try:
        if v is None or v == "":
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def _is_bonus(it: Dict[str, Any]) -> bool:
    # Mismo criterio que grade_filters.averaged_item_ids
    return bool(it.get("IsBonus")) or "bono" in str(it.get("Name") or "").lower().split()


def plan_items_from_gradebook(
    raw_items: Iterable[Dict[str, Any]],
    values_by_id: Dict[int, Dict[str, Any]],
    due_by_folder: Optional[Dict[int, Optional[datetime]]] = None,
    *,
    now: Optional[datetime] = None,
    course_start: Optional[datetime] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Convierte ítems del libro + notas del estudiante en filas del plan.

    Cuentan las mismas actividades que el promedio del gemelo: sin totales de
    corte, sin bonos, sin ítems excluidos de la nota final y sin subtotales de
    fórmula (ver averaged_item_ids). Devuelve (filas, meta) donde meta trae lo
    que sirve para juzgar la confiabilidad (fórmulas, cortes, bonos).
    """
    now = now or datetime.now(timezone.utc)
    due_by_folder = due_by_folder or {}
    rows = [it for it in (raw_items or []) if isinstance(it, dict) and it.get("Id") is not None]

    has_corte = any(_is_corte_item(it.get("Name")) for it in rows)
    has_formula = any(
        str(it.get("GradeType") or "").lower() in _SUBTOTAL_TYPES for it in rows
    )
    bonus_count = sum(1 for it in rows if _is_bonus(it))

    non_corte = [it for it in rows if not _is_corte_item(it.get("Name"))]
    counted_ids = averaged_item_ids(non_corte)

    out: List[Dict[str, Any]] = []
    for it in non_corte:
        try:
            gid = int(it["Id"])
        except (TypeError, ValueError):
            continue
        if gid not in counted_ids:
            continue
        val = values_by_id.get(gid) or {}
        pn, pd = val.get("PointsNumerator"), val.get("PointsDenominator")
        score: Optional[float] = None
        if _is_graded(pn, pd):
            try:
                score = max(0.0, min(100.0, float(pn) / float(pd) * 100.0))
            except (TypeError, ValueError, ZeroDivisionError):
                score = None
        due = _due_date_for_grade_item(it, due_by_folder)
        # Regla de fechas heredadas: una fecha anterior al inicio del curso
        # viene de un curso importado y no cuenta como vencida ni próxima.
        stale = bool(due and course_start and due < course_start)
        if stale:
            due = None
        out.append({
            "gradeObjectId": gid,
            "name": it.get("Name") or f"Actividad {gid}",
            "weight": max(0.0, _to_float(it.get("Weight")) or 0.0),
            "scorePct": score,
            "dueDate": due,
            "isOverdue": bool(score is None and due is not None and due < now),
        })

    meta = {
        "hasFormula": has_formula,
        "hasCorte": has_corte,
        "bonusCount": bonus_count,
    }
    return out, meta


def detect_reliability(
    items: List[Dict[str, Any]], meta: Optional[Dict[str, Any]] = None
) -> Tuple[str, Optional[str]]:
    """("exacta", None) o ("aproximada", explicación corta para el estudiante)."""
    meta = meta or {}
    total = sum(float(i.get("weight") or 0.0) for i in items)
    if items and total <= 0:
        return "aproximada", MSG_NO_WEIGHTS
    if meta.get("hasFormula") or meta.get("hasCorte"):
        return "aproximada", MSG_FORMULA
    if items and not (_WEIGHT_SUM_MIN <= total <= _WEIGHT_SUM_MAX):
        return "aproximada", MSG_WEIGHT_SUM
    return "exacta", None


def _status_for_needed(needed: float) -> str:
    if needed <= 0:
        return STATUS_SECURED
    if needed > 100:
        return STATUS_UNREACHABLE
    if needed > HARD_PCT:
        return STATUS_HARD
    return STATUS_REACHABLE


def _r1(x: Optional[float]) -> Optional[float]:
    return None if x is None else round(float(x), 1)


def compute_plan(
    items: List[Dict[str, Any]],
    *,
    pass_pct: float = PASS_PCT,
    watch_pct: float = 70.0,
    final_grade_pct: Optional[float] = None,
    final_released: bool = False,
    reliability: Optional[Tuple[str, Optional[str]]] = None,
) -> Dict[str, Any]:
    """Cuánto necesita el estudiante, en promedio, en lo que falta.

    - currentAvgPct: promedio ponderado de lo calificado (0-100).
    - coveragePct / pendingWeightPct: peso calificado / pendiente del curso.
    - neededForPassPct / neededForWatchPct: promedio requerido en lo
      pendiente para llegar a `pass_pct` / `watch_pct` (0 si ya está
      asegurado; puede ser > 100 si no es alcanzable).
    - minFinalPct / maxFinalPct: nota final con 0 / con 100 en lo pendiente.
    """
    reliability = reliability or detect_reliability(items)
    conf, conf_msg = reliability
    weights = [max(0.0, float(i.get("weight") or 0.0)) for i in items]
    if items and sum(weights) <= 0:
        weights = [1.0] * len(items)  # sin pesos: todas valen lo mismo
    total = sum(weights)

    base: Dict[str, Any] = {
        "status": STATUS_NO_DATA,
        "confiabilidad": conf,
        "confiabilidadMotivo": conf_msg,
        "passPct": float(pass_pct),
        "watchPct": float(watch_pct),
        "currentAvgPct": None,
        "coveragePct": 0.0,
        "pendingWeightPct": 0.0,
        "neededForPassPct": None,
        "neededForWatchPct": None,
        "watchStatus": STATUS_NO_DATA,
        "minFinalPct": None,
        "maxFinalPct": None,
        "completo": False,
        "grade": {"pct": None, "source": None},
        "gradedItemsCount": 0,
        "totalItemsCount": len(items),
        "pendingItems": [],
        "overdueCount": 0,
    }
    released_final = _to_float(final_grade_pct) if final_released else None

    if not items or total <= 0:
        if released_final is not None:
            base["grade"] = {"pct": _r1(released_final), "source": "final"}
        return base

    graded_w = 0.0
    earned = 0.0
    graded_n = 0
    pending: List[Dict[str, Any]] = []
    for it, w in zip(items, weights):
        s = it.get("scorePct")
        if s is not None:
            graded_w += w
            earned += w * float(s)
            graded_n += 1
        else:
            due = it.get("dueDate")
            pending.append({
                "gradeObjectId": it.get("gradeObjectId"),
                "name": it.get("name"),
                "weightPct": round(w / total * 100.0, 1),
                "dueDate": due.isoformat() if isinstance(due, datetime) else due,
                "isOverdue": bool(it.get("isOverdue")),
            })

    pending_w = total - graded_w
    current = (earned / graded_w) if graded_w > 0 else None
    coverage = graded_w / total * 100.0
    # Orden: por fecha (las sin fecha al final) y, a igual fecha, más peso primero.
    pending.sort(key=lambda p: (p["dueDate"] is None, p["dueDate"] or "", -p["weightPct"]))

    shown = released_final if released_final is not None else current
    base.update({
        "currentAvgPct": _r1(current),
        "coveragePct": round(coverage, 1),
        "pendingWeightPct": round(100.0 - coverage, 1),
        "gradedItemsCount": graded_n,
        "pendingItems": pending,
        "overdueCount": sum(1 for p in pending if p["isOverdue"]),
        "minFinalPct": _r1(earned / total),
        "maxFinalPct": _r1((earned + 100.0 * pending_w) / total),
        "grade": {
            "pct": _r1(shown),
            "source": None if shown is None else ("final" if released_final is not None else "promedio"),
        },
    })

    if pending_w <= 1e-9:
        # Curso completamente calificado: no hay nada que "necesitar".
        final = shown
        base["completo"] = True
        base["minFinalPct"] = base["maxFinalPct"] = _r1(final)
        if final is None:
            return base
        base["status"] = STATUS_SECURED if final >= pass_pct else STATUS_UNREACHABLE
        base["watchStatus"] = STATUS_SECURED if final >= watch_pct else STATUS_UNREACHABLE
        return base

    def needed(target: float) -> float:
        return (target * total - earned) / pending_w

    n_pass = needed(pass_pct)
    n_watch = needed(watch_pct)
    base["status"] = _status_for_needed(n_pass)
    base["watchStatus"] = _status_for_needed(n_watch)
    base["neededForPassPct"] = round(max(0.0, n_pass), 1)
    base["neededForWatchPct"] = round(max(0.0, n_watch), 1)
    return base


def risk_from_pct(pct: Optional[float], thresholds: Dict[str, Any]) -> str:
    """Mismo mapeo que computeRiskFromPct del frontend: alto/medio/bajo/pending."""
    p = _to_float(pct)
    if p is None:
        return "pending"
    crit = _to_float((thresholds or {}).get("critical"))
    watch = _to_float((thresholds or {}).get("watch"))
    crit = 50.0 if crit is None else crit
    watch = 70.0 if watch is None else watch
    if p < crit:
        return "alto"
    if p < watch:
        return "medio"
    return "bajo"


def upcoming_items(
    pending_items: List[Dict[str, Any]],
    *,
    now: Optional[datetime] = None,
    days: int = UPCOMING_DAYS,
) -> List[Dict[str, Any]]:
    """Pendientes (sin nota) que vencen entre ahora y `days` días, por fecha."""
    now = now or datetime.now(timezone.utc)
    limit = now + timedelta(days=days)
    out = []
    for p in pending_items or []:
        raw = p.get("dueDate")
        if not raw or p.get("isOverdue"):
            continue
        try:
            d = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        except ValueError:
            continue
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        if now <= d <= limit:
            out.append(p)
    out.sort(key=lambda p: str(p.get("dueDate")))
    return out


_RISK_ORDER = {"alto": 0, "medio": 1, "pending": 2, "bajo": 3}
_STATUS_ORDER = {
    STATUS_UNREACHABLE: 0, STATUS_HARD: 1, STATUS_REACHABLE: 2,
    STATUS_NO_DATA: 3, STATUS_SECURED: 4,
}


def semester_sort_key(c: Dict[str, Any]) -> tuple:
    """Urgencia en Mi semestre: vencidas y riesgo primero; errores al final."""
    if c.get("error"):
        return (2, 0, 0, 0, "")
    overdue = int(c.get("overdueCount") or 0)
    nxt = (c.get("upcoming") or [{}])[0].get("dueDate") or "9999"
    return (
        0 if overdue > 0 or c.get("risk") == "alto" else 1,
        _RISK_ORDER.get(c.get("risk"), 2),
        _STATUS_ORDER.get((c.get("plan") or {}).get("status"), 3),
        -overdue,
        str(nxt),
    )


# ─────────────────────────────────────────────────────────────────────────────
# Lectura de datos (Brightspace vía helpers cacheados)
# ─────────────────────────────────────────────────────────────────────────────

def _thresholds_for(orgUnitId: int) -> Tuple[Dict[str, float], Dict[str, Any]]:
    from app.config_loader import load_course_bundle
    from app.services.scale_utils import _get_thresholds

    try:
        bundle = load_course_bundle(orgUnitId)
    except Exception:  # noqa: BLE001 — sin config: umbrales institucionales
        bundle = {}
    course_cfg = bundle.get("course") if isinstance(bundle, dict) else None
    cfg = bundle.get("rubricsModel") if isinstance(bundle, dict) else None
    thr = _get_thresholds(course_cfg, cfg) or {}
    out = {
        "critical": _to_float(thr.get("critical")) or 50.0,
        "watch": _to_float(thr.get("watch")) or 70.0,
    }
    return out, _as_dict(course_cfg)


async def _own_final_grade(svc: Any, orgUnitId: int, userId: int) -> Dict[str, Any]:
    """{"pct", "released"} de la calificación final calculada del propio
    estudiante. Primero el helper compartido (listado del curso) y, si no
    trae nada (con token de estudiante el listado suele fallar), la del
    propio usuario, cacheada por llamador."""
    try:
        finals = await svc.final_grades_by_user(orgUnitId, [int(userId)])
        fg = (finals or {}).get(int(userId)) or {}
        if fg.get("pct") is not None:
            return fg
    except Exception as e:  # noqa: BLE001 — opcional
        logger.debug("plan: final grades ou=%s no disponibles: %s", orgUnitId, e)

    one_fn = getattr(svc.bs, "get_final_calculated_grade", None)
    if not callable(one_fn):
        return {}
    from app.services.coordinator_summary import grade_pct

    async def _fetch() -> Dict[str, Any]:
        try:
            gv = await one_fn(orgUnitId, int(userId))
        except Exception:  # noqa: BLE001 — sin calificación final
            gv = None
        gv = gv if isinstance(gv, dict) else {}
        return {"pct": grade_pct(gv), "released": bool(gv.get("ReleasedDate"))}

    try:
        return await _get_course_data_cached(
            f"own_final:{_caller_scope(svc.bs)}:{int(userId)}", orgUnitId, _fetch, ttl=300,
        )
    except Exception:  # noqa: BLE001
        return {}


async def build_student_course_plan(
    svc: Any, orgUnitId: int, userId: int, *, now: Optional[datetime] = None
) -> Dict[str, Any]:
    """Plan "¿Qué necesito para aprobar?" del estudiante `userId` en el curso.

    `svc` es un GemeloService construido con el token del propio estudiante.
    Lanza excepción si no se pueden leer los ítems del libro (el llamador
    decide: 500 en el endpoint por curso, error aislado en Mi semestre)."""
    now = now or datetime.now(timezone.utc)
    bs = svc.bs
    thresholds, course_dict = _thresholds_for(orgUnitId)

    # Caché por LLAMADOR (no la compartida "grade_items" del curso): esa puede
    # venir del token de un profesor e incluir actividades ocultas al estudiante.
    raw_items = await _get_course_data_cached(
        f"grade_items_own:{_caller_scope(bs)}", orgUnitId,
        lambda: bs.list_grade_items(orgUnitId),
    )
    if isinstance(raw_items, dict):
        raw_items = raw_items.get("Items") or raw_items.get("items") or []
    raw_items = [it for it in (raw_items or []) if isinstance(it, dict) and it.get("Id") is not None]

    gp = course_dict.get("gradingPolicy") if isinstance(course_dict.get("gradingPolicy"), dict) else {}
    include_ids = set(gp.get("includeGradeObjectIds") or [])
    exclude_ids = set(gp.get("excludeGradeObjectIds") or [])
    if include_ids:
        raw_items = [it for it in raw_items if int(it["Id"]) in include_ids]
    if exclude_ids:
        raw_items = [it for it in raw_items if int(it["Id"]) not in exclude_ids]

    values_by_id: Dict[int, Dict[str, Any]] = {}
    for gv in await get_user_grade_values_cached(bs, orgUnitId, userId) or []:
        if not isinstance(gv, dict):
            continue
        try:
            values_by_id[int(gv.get("GradeObjectIdentifier"))] = gv
        except (TypeError, ValueError):
            continue

    due_by_folder: Dict[int, Optional[datetime]] = {}
    list_dropbox = getattr(bs, "list_dropbox_folders", None)
    if callable(list_dropbox):
        try:
            folders = await _get_course_data_cached(
                "dropbox_folders", orgUnitId, lambda: list_dropbox(orgUnitId)
            )
            _fill_dropbox_due_dates(folders, due_by_folder)
        except Exception as e:  # noqa: BLE001 — sin fechas de carpetas
            logger.debug("plan: dropbox ou=%s falló: %s", orgUnitId, e)

    course_start = None
    start_fn = getattr(svc, "_course_start_date", None)
    if callable(start_fn):
        try:
            course_start = await start_fn(orgUnitId)
        except Exception:  # noqa: BLE001
            course_start = None

    items, meta = plan_items_from_gradebook(
        raw_items, values_by_id, due_by_folder, now=now, course_start=course_start,
    )
    reliability = detect_reliability(items, meta)
    final = await _own_final_grade(svc, orgUnitId, userId)

    plan = compute_plan(
        items,
        pass_pct=PASS_PCT,
        watch_pct=thresholds["watch"],
        final_grade_pct=final.get("pct"),
        final_released=bool(final.get("released")),
        reliability=reliability,
    )
    plan.update({
        "orgUnitId": int(orgUnitId),
        "thresholds": thresholds,
        "finalGradeReleased": bool(final.get("released")),
        "finalGradePct": _r1(final.get("pct")) if final.get("released") else None,
        "bonusItemsCount": int(meta.get("bonusCount") or 0),
        "generatedAt": now.isoformat(),
    })
    return plan


# ─────────────────────────────────────────────────────────────────────────────
# Mi semestre: qué matrículas cuentan
# ─────────────────────────────────────────────────────────────────────────────

# Un curso sin fecha de fin que empezó hace más de esto ya no es del semestre.
_STALE_COURSE_DAYS = 200
# Cursos que empiezan pronto (p. ej. intersemestrales) se muestran desde ya.
_FUTURE_GRACE_DAYS = 7


def _parse_dt(raw: Any) -> Optional[datetime]:
    if not raw:
        return None
    try:
        d = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def student_enrollment_candidates(items: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Matrículas de /myenrollments/ donde el usuario es ESTUDIANTE y que
    siguen activas/accesibles. Sin duplicados por curso."""
    from app.api.course_auth import classify_role_name

    out: List[Dict[str, Any]] = []
    seen = set()
    for it in items or []:
        if not isinstance(it, dict):
            continue
        ou = it.get("OrgUnit") or {}
        access = it.get("Access") or {}
        try:
            ou_id = int(ou.get("Id"))
        except (TypeError, ValueError):
            continue
        if ou_id in seen:
            continue
        role = access.get("ClasslistRoleName") or (it.get("Role") or {}).get("Name") or ""
        if classify_role_name(role) != "student":
            continue
        if access.get("IsActive") is False or access.get("CanAccess") is False:
            continue
        seen.add(ou_id)
        out.append({
            "orgUnitId": ou_id,
            "name": ou.get("Name") or f"Curso {ou_id}",
            "code": ou.get("Code") or "",
            "startDate": access.get("StartDate") or ou.get("StartDate"),
            "endDate": access.get("EndDate") or ou.get("EndDate"),
        })
    return out


def is_current_term(
    start: Any, end: Any, is_active: Any = True, *, now: Optional[datetime] = None
) -> bool:
    """True si el curso pertenece al periodo en curso (activo, no terminado,
    no futuro y no "eterno" de semestres anteriores)."""
    now = now or datetime.now(timezone.utc)
    if is_active is False:
        return False
    s, e = _parse_dt(start), _parse_dt(end)
    if e is not None and e < now:
        return False
    if s is not None and s > now + timedelta(days=_FUTURE_GRACE_DAYS):
        return False
    if e is None and s is not None and s < now - timedelta(days=_STALE_COURSE_DAYS):
        return False
    return True
