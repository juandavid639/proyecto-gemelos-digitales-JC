"""Salud del curso para el profesor: alertas accionables y chequeo de estructura.

- Alertas (``build_teacher_alerts``): cortes por vencer o vencidos sin
  reporte, entregas sin calificar hace más de 7 días, estudiantes sin acceso
  al curso y calificación final no publicada al terminar el curso. Sale del
  resumen de coordinación (``coordinator_summary``, con su caché en Postgres)
  más el classlist y la información del curso.
- Estructura (``build_structure_check``): revisa el libro de calificaciones
  (nota final, cortes, pesos, fechas, ítems ocultos, bonos) y la alineación
  de resultados de aprendizaje.

Toda la lógica de las reglas es pura (recibe datos ya leídos) para poder
probarla sin red; la lectura pasa por un "source" (``CourseHealthSource`` en
producción, un fake en los tests).
"""
from __future__ import annotations

import asyncio
import copy
import logging
import time
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from app.services.common_utils import _parse_iso_dt
from app.services.coordinator_summary import (
    CORTE_PERIODS,
    CORTE_PUBLISHED_PCT,
    BrightspaceSummarySource,
    _aware,
    _iso,
    _rows,
    _utcnow,
    corte_children,
    get_course_summary,
    pick_corte_items,
    student_ids_from_classlist,
)
from app.services.gemelo.due_dates import _due_date_for_grade_item, _fill_dropbox_due_dates
from app.services.grade_filters import averaged_item_ids
from app.services.role_utils import _display_name, _extract_user_id
from app.services.text_utils import _strip_html, is_single_corte

logger = logging.getLogger("uvicorn.error")

#|---------- Parámetros ----------|
DUE_SOON_DAYS = 7          # corte "por vencer"
STALE_GRADING_DAYS = 7     # entrega sin calificar "atrasada"
INACTIVE_DAYS = 14         # estudiante sin acceso al curso
ITEMS_MAX = 10             # elementos listados por alerta / chequeo
DATE_SLACK_DAYS = 1        # tolerancia al comparar con las fechas del curso
WEIGHT_TOLERANCE = 0.5     # puntos porcentuales
HEALTH_TTL_S = 600.0       # caché de 10 minutos por curso
CACHE_MAX = 500

SEVERITY_ORDER = {"alta": 0, "media": 1, "info": 2}
_LAST_ACCESS_KEYS = ("LastAccessed", "LastAccessDate", "LastAccess", "LastCourseAccess")
_TOOL_DROPBOX = 2000


#|---------- Utilidades ----------|
def _days_between(a: datetime, b: datetime) -> int:
    """Días completos de a hasta b (b - a), negativo si b es anterior."""
    return int((_aware(b) - _aware(a)).total_seconds() // 86400)


def _fmt_date(dt: Optional[datetime]) -> str:
    return _aware(dt).strftime("%d/%m/%Y") if dt else ""


def _plural(n: int, one: str, many: str) -> str:
    return one if n == 1 else many


def _bs_url(base_url: str, path: str) -> Optional[str]:
    base = (base_url or "").rstrip("/")
    return f"{base}{path}" if base else None


def _actions(base_url: str, ou: int) -> Dict[str, Dict[str, Any]]:
    """Dónde corregir cada cosa en Brightspace (texto + enlace directo)."""
    return {
        "grades_enter": {
            "label": "Ir a Calificaciones",
            "where": "Brightspace › Calificaciones › Ingresar calificaciones",
            "url": _bs_url(base_url, f"/d2l/lms/grades/admin/enter/user_list_view.d2l?ou={ou}"),
        },
        "grades_manage": {
            "label": "Administrar calificaciones",
            "where": "Brightspace › Calificaciones › Administrar calificaciones",
            "url": _bs_url(base_url, f"/d2l/lms/grades/admin/manage/gradeslist.d2l?ou={ou}"),
        },
        "grades_final": {
            "label": "Publicar calificación final",
            "where": "Brightspace › Calificaciones › Ingresar calificaciones › Calificación final calculada › Publicar",
            "url": _bs_url(base_url, f"/d2l/lms/grades/admin/enter/user_list_view.d2l?ou={ou}"),
        },
        "dropbox": {
            "label": "Ir a Asignaciones",
            "where": "Brightspace › Asignaciones (carpetas de entrega)",
            "url": _bs_url(base_url, f"/d2l/lms/dropbox/admin/folders_manage.d2l?ou={ou}"),
        },
        "classlist": {
            "label": "Ir a Lista de clase",
            "where": "Brightspace › Lista de clase (enviar correo a los estudiantes)",
            "url": _bs_url(base_url, f"/d2l/lms/classlist/classlist.d2l?ou={ou}"),
        },
        "course_dates": {
            "label": "Revisar fechas",
            "where": "Brightspace › Asignaciones / Calificaciones › editar fecha de entrega de cada actividad",
            "url": _bs_url(base_url, f"/d2l/lms/dropbox/admin/folders_manage.d2l?ou={ou}"),
        },
        "outcomes": {
            "label": "Alinear resultados",
            "where": "Brightspace › Rúbricas / Cuestionarios › editar › Resultados de aprendizaje",
            "url": _bs_url(base_url, f"/d2l/lp/rubrics/list.d2l?ou={ou}"),
        },
    }


#|---------- Alertas del profesor ----------|
def _alert(
    id_: str, severity: str, title: str, message: str, count: int,
    items: Iterable[str], action: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    items = [str(x) for x in items if x]
    return {
        "id": id_,
        "severity": severity,
        "title": title,
        "message": message,
        "count": int(count),
        "items": items[:ITEMS_MAX],
        "moreItems": max(0, len(items) - ITEMS_MAX),
        "action": action,
    }


def _corte_alerts(grade_reporting: Any, now: datetime, actions) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if not isinstance(grade_reporting, dict) or "error" in grade_reporting:
        return out
    for c in grade_reporting.get("cortes") or []:
        if not isinstance(c, dict) or c.get("status") in (None, "error", "publicado"):
            continue
        period = c.get("period")
        name = c.get("name") or f"Corte {period}"
        pct = float(c.get("pct") or 0.0)
        total = int(c.get("studentsTotal") or 0)
        graded = int(c.get("studentsWithGrade") or 0)
        missing = max(0, total - graded)
        due = _aware(_parse_iso_dt(c.get("dueDate")))
        if c.get("status") == "vencido_sin_reporte":
            if due:
                late = max(0, _days_between(due, now))
                when = f"Venció el {_fmt_date(due)}" + (f" (hace {late} {_plural(late, 'día', 'días')})" if late else "")
            else:
                when = "Ya venció"
            out.append(_alert(
                f"corte-vencido-{period}", "alta",
                f"{name}: vencido sin reporte",
                f"{when} y solo el {pct:g} % de los estudiantes tiene nota "
                f"(se considera reportado desde el {CORTE_PUBLISHED_PCT:g} %).",
                missing or 1,
                [f"{missing} {_plural(missing, 'estudiante', 'estudiantes')} sin nota"] if total else [],
                actions["grades_enter"],
            ))
            continue
        if due is None or pct >= CORTE_PUBLISHED_PCT:
            continue
        left_s = (due - _aware(now)).total_seconds()
        if left_s < 0 or left_s > DUE_SOON_DAYS * 86400:
            continue
        days_left = int(left_s // 86400)
        when = "hoy" if days_left == 0 else f"en {days_left} {_plural(days_left, 'día', 'días')}"
        out.append(_alert(
            f"corte-por-vencer-{period}", "alta" if days_left <= 2 else "media",
            f"{name}: vence {when}",
            f"La fecha de cierre es el {_fmt_date(due)} y hasta ahora el {pct:g} % de los estudiantes tiene nota.",
            missing or 1,
            [f"{missing} {_plural(missing, 'estudiante', 'estudiantes')} sin nota"] if total else [],
            actions["grades_enter"],
        ) | {"daysLeft": days_left, "pctGraded": pct})
    return out


def _grading_alert(backlog: Any, actions) -> Optional[Dict[str, Any]]:
    if not isinstance(backlog, dict) or "error" in backlog:
        return None
    oldest = backlog.get("oldestPendingDays")
    if not backlog.get("pending") or oldest is None or oldest <= STALE_GRADING_DAYS:
        return None
    folders = [f for f in (backlog.get("folders") or []) if isinstance(f, dict)]
    if "stalePending" in backlog:
        count = int(backlog.get("stalePending") or 0)
        stale_folders = [f for f in folders if f.get("stale")]
        items = [f"{f.get('name')} ({f.get('stale')} · {f.get('oldestPendingDays')} días)" for f in stale_folders]
    else:
        # Resumen guardado antes del detalle por carpeta: total pendiente.
        count = int(backlog.get("pending") or 0)
        items = []
    if count <= 0:
        return None
    return _alert(
        "entregas-sin-calificar", "alta" if oldest > 2 * STALE_GRADING_DAYS else "media",
        f"{count} {_plural(count, 'entrega', 'entregas')} sin calificar hace más de {STALE_GRADING_DAYS} días",
        f"La entrega pendiente más antigua espera calificación desde hace {oldest} días. "
        "Calificar a tiempo ayuda a que los estudiantes corrijan antes del siguiente corte.",
        count, items, actions["dropbox"],
    ) | {"oldestPendingDays": oldest}


def _last_access_of(row: Dict[str, Any]) -> Tuple[bool, Optional[datetime]]:
    """(tiene el campo, fecha). Un campo presente y vacío = nunca ha ingresado."""
    present = False
    for k in _LAST_ACCESS_KEYS:
        if k in row:
            present = True
            dt = _aware(_parse_iso_dt(row.get(k)))
            if dt:
                return True, dt
    return present, None


def inactive_students(classlist: Iterable[Dict[str, Any]], now: datetime, days: int = INACTIVE_DAYS) -> Optional[List[Dict[str, Any]]]:
    """Estudiantes sin acceso al curso hace más de `days` días (o nunca).
    None si el classlist no trae último acceso (no se puede evaluar)."""
    rows = [r for r in classlist if isinstance(r, dict)]
    students = student_ids_from_classlist(rows)
    if not any(_last_access_of(r)[0] for r in rows):
        return None
    out = []
    for r in rows:
        uid = _extract_user_id(r)
        if uid is None or uid not in students:
            continue
        present, dt = _last_access_of(r)
        if not present:
            continue
        if dt is None:
            out.append({"userId": uid, "name": _display_name(r), "days": None})
        else:
            d = _days_between(dt, now)
            if d > days:
                out.append({"userId": uid, "name": _display_name(r), "days": d})
    out.sort(key=lambda s: (s["days"] is not None, -(s["days"] or 0), str(s["name"]).lower()))
    return out


def _inactive_alert(classlist, course_start, course_end, now, actions) -> Optional[Dict[str, Any]]:
    if classlist is None:
        return None
    # Antes de que el curso lleve INACTIVE_DAYS o después de que termine no aplica.
    if course_start and _days_between(course_start, now) <= INACTIVE_DAYS:
        return None
    if course_end and course_end < _aware(now):
        return None
    inactive = inactive_students(classlist, now)
    if not inactive:
        return None
    n = len(inactive)
    items = [
        f"{s['name']} (nunca ha ingresado)" if s["days"] is None else f"{s['name']} (hace {s['days']} días)"
        for s in inactive
    ]
    return _alert(
        "estudiantes-sin-acceso", "media",
        f"{n} {_plural(n, 'estudiante', 'estudiantes')} sin ingresar al curso hace más de {INACTIVE_DAYS} días",
        "Un mensaje corto del profesor suele reactivar a quienes se están desconectando del curso.",
        n, items, actions["classlist"],
    ) | {"students": inactive[:50]}


def _final_grade_alert(final: Any, course_end, now, actions) -> Optional[Dict[str, Any]]:
    if not isinstance(final, dict) or "error" in final or not final.get("available"):
        return None
    if not course_end or course_end >= _aware(now):
        return None
    with_grade = int(final.get("studentsWithGrade") or 0)
    released = int(final.get("released") or 0)
    if with_grade <= 0 or released >= with_grade:
        return None
    missing = with_grade - released
    return _alert(
        "final-no-publicada", "info",
        "Calificación final calculada sin publicar",
        f"El curso terminó el {_fmt_date(course_end)} y {missing} de {with_grade} "
        f"{_plural(with_grade, 'estudiante', 'estudiantes')} aún no ven su calificación final.",
        missing, [], actions["grades_final"],
    )


def build_teacher_alerts(
    summary: Dict[str, Any],
    *,
    ou: int,
    now: datetime,
    classlist: Optional[List[Dict[str, Any]]] = None,
    course_info: Optional[Dict[str, Any]] = None,
    base_url: str = "",
) -> Dict[str, Any]:
    """Alertas priorizadas (alta → media → info) a partir del resumen del curso."""
    now = _aware(now)
    actions = _actions(base_url, ou)
    info = course_info or {}
    start = _aware(_parse_iso_dt(info.get("StartDate")))
    end = _aware(_parse_iso_dt(info.get("EndDate")))
    summary = summary or {}

    alerts: List[Dict[str, Any]] = []
    alerts += _corte_alerts(summary.get("gradeReporting"), now, actions)
    for a in (
        _grading_alert(summary.get("gradingBacklog"), actions),
        _inactive_alert(classlist, start, end, now, actions),
        _final_grade_alert(summary.get("finalGrade"), end, now, actions),
    ):
        if a:
            alerts.append(a)
    alerts.sort(key=lambda a: SEVERITY_ORDER.get(a["severity"], 9))

    notes = []
    for key, label in (
        ("gradeReporting", "reporte de cortes"),
        ("gradingBacklog", "entregas sin calificar"),
        ("finalGrade", "calificación final"),
    ):
        sec = summary.get(key)
        if isinstance(sec, dict) and "error" in sec:
            notes.append(f"No se pudo revisar: {label}.")
    if classlist is None:
        notes.append("No se pudo revisar el último acceso de los estudiantes.")

    counts = {s: sum(1 for a in alerts if a["severity"] == s) for s in SEVERITY_ORDER}
    return {
        "orgUnitId": ou,
        "generatedAt": _iso(now),
        "summaryGeneratedAt": summary.get("generatedAt"),
        "alerts": alerts,
        "counts": counts,
        "notes": notes,
    }


#|---------- Chequeo de estructura ----------|
def _check(
    id_: str, title: str, status: str, message: str, suggestion: str = "",
    items: Iterable[str] = (), action: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    items = [str(x) for x in items if x]
    return {
        "id": id_,
        "title": title,
        "status": status,          # ok | advertencia | error | info
        "message": message,
        "suggestion": suggestion,
        "items": items[:ITEMS_MAX],
        "moreItems": max(0, len(items) - ITEMS_MAX),
        "action": action,
    }


def _is_bonus(it: Dict[str, Any]) -> bool:
    return bool(it.get("IsBonus")) or "bono" in _strip_html(it.get("Name")).lower().split()


def _name(x: Dict[str, Any]) -> str:
    return _strip_html(x.get("Name")) or f"Ítem {x.get('Id')}"


def _num(v: Any) -> Optional[float]:
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def normalize_grading_system(setup: Any) -> Optional[str]:
    """'Weighted' | 'Points' | 'Formula' desde grades/setup/ (None si no se sabe)."""
    if not isinstance(setup, dict):
        return None
    raw = str(setup.get("GradingSystem") or "").strip().lower()
    return {"weighted": "Weighted", "points": "Points", "formula": "Formula"}.get(raw)


def check_weights(grading_system: Optional[str], grade_items: List[Dict[str, Any]], categories: List[Dict[str, Any]], action) -> Dict[str, Any]:
    """Pesos que suman 100 — SOLO en libros ponderados. Un libro por fórmula o
    por puntos (p. ej. 46555, fórmula con todos los ítems en peso 10) no se
    evalúa por pesos; sin saber el sistema tampoco se marca."""
    title = "Pesos del libro de calificaciones"
    if grading_system == "Formula":
        return _check("pesos", title, "ok", "El libro se calcula por fórmula: la suma de pesos no aplica.")
    if grading_system == "Points":
        return _check("pesos", title, "ok", "El libro se calcula por puntos: la suma de pesos no aplica.")
    if grading_system != "Weighted":
        return _check("pesos", title, "info", "No se pudo determinar el sistema de calificación del libro; no se revisaron los pesos.")

    def counts(it: Dict[str, Any]) -> bool:
        return (
            not _is_bonus(it)
            and not it.get("ExcludeFromFinalGradeCalculation")
            and str(it.get("GradeType") or "").lower() != "text"
        )

    cats = {c.get("Id"): c for c in categories if isinstance(c, dict) and c.get("Id") is not None}
    top = 0.0
    for c in cats.values():
        if not c.get("ExcludeFromFinalGrade"):
            top += _num(c.get("Weight")) or 0.0
    for it in grade_items:
        if counts(it) and it.get("CategoryId") in (None, 0):
            top += _num(it.get("Weight")) or 0.0
    problems = []
    if abs(top - 100.0) > WEIGHT_TOLERANCE:
        problems.append(f"Total del curso: {top:g} %")
    for cid, c in cats.items():
        # Solo categorías con distribución manual (0); por puntos o en partes iguales la hace Brightspace.
        if c.get("WeightDistributionType") not in (0, "0", "Manually", "Manual"):
            continue
        children = [it for it in grade_items if counts(it) and it.get("CategoryId") == cid]
        if not children:
            continue
        s = sum(_num(it.get("Weight")) or 0.0 for it in children)
        if abs(s - 100.0) > WEIGHT_TOLERANCE:
            problems.append(f"{_name(c)}: sus ítems suman {s:g} %")
    if not problems:
        return _check("pesos", title, "ok", "Los pesos suman 100 %.")
    return _check(
        "pesos", title, "error",
        "El libro es ponderado y los pesos no suman 100 %: la nota final no se calcula como esperas.",
        "Ajusta los pesos de categorías e ítems en Calificaciones › Administrar calificaciones hasta que sumen 100 %.",
        problems, action,
    )


def _folder_grade_item_id(f: Dict[str, Any]) -> Optional[int]:
    gid = (f.get("Assessment") or {}).get("GradeItemId") if isinstance(f.get("Assessment"), dict) else None
    gid = gid or f.get("GradeItemId")
    try:
        return int(gid) if gid is not None else None
    except (TypeError, ValueError):
        return None


def _folder_due(f: Dict[str, Any]) -> Optional[datetime]:
    return _aware(_parse_iso_dt(f.get("DueDate") or (f.get("Availability") or {}).get("EndDate")))


def build_structure_check(
    *,
    ou: int,
    now: datetime,
    grade_items: List[Dict[str, Any]],
    categories: List[Dict[str, Any]],
    folders: List[Dict[str, Any]],
    course_info: Optional[Dict[str, Any]] = None,
    grading_system: Optional[str] = None,
    final_grade_available: Optional[bool] = None,
    outcomes: Optional[Dict[str, Any]] = None,
    base_url: str = "",
) -> Dict[str, Any]:
    """Chequeos de estructura del curso con estado y sugerencia."""
    now = _aware(now)
    actions = _actions(base_url, ou)
    items = [it for it in grade_items if isinstance(it, dict) and it.get("Id") is not None]
    cats = [c for c in categories if isinstance(c, dict) and c.get("Id") is not None]
    visible_folders = [f for f in folders if isinstance(f, dict) and f.get("Id") is not None and f.get("IsHidden") is not True]
    due_by_folder: Dict[int, Optional[datetime]] = {}
    try:
        _fill_dropbox_due_dates(visible_folders, due_by_folder)
    except Exception:  # noqa: BLE001
        pass
    info = course_info or {}
    start = _aware(_parse_iso_dt(info.get("StartDate")))
    end = _aware(_parse_iso_dt(info.get("EndDate")))
    checks: List[Dict[str, Any]] = []

    # 1) Calificación final calculada
    t = "Calificación final calculada"
    if final_grade_available is True:
        checks.append(_check("nota-final", t, "ok", "El curso tiene un ítem de calificación final calculada."))
    elif final_grade_available is False:
        checks.append(_check(
            "nota-final", t, "error",
            "No se encontró la calificación final calculada: los estudiantes no ven su nota acumulada.",
            "Configura el libro con el asistente de configuración (Calificaciones › Configurar asistente) para que muestre la calificación final calculada.",
            action=actions["grades_manage"],
        ))
    else:
        checks.append(_check("nota-final", t, "info", "No se pudo verificar la calificación final calculada."))

    # 2) Cortes detectados
    cortes = pick_corte_items(items, cats)
    single = len(cortes) == 1 and is_single_corte(next(iter(cortes.values())).get("Name"))
    t = "Cortes del curso"
    if not cortes:
        checks.append(_check(
            "cortes", t, "advertencia",
            "No se detectaron cortes en el libro de calificaciones.",
            "Agrupa las actividades en categorías llamadas \"Corte 1\", \"Corte 2\" y \"Corte 3\" (o \"Corte Único\").",
            action=actions["grades_manage"],
        ))
    elif single or len(cortes) == len(CORTE_PERIODS):
        names = [_name(c) for _, c in sorted(cortes.items())]
        checks.append(_check("cortes", t, "ok", f"Se detectaron {len(cortes)} {_plural(len(cortes), 'corte', 'cortes')}: {', '.join(names)}."))
    else:
        missing = [f"Corte {p}" for p in CORTE_PERIODS if p not in cortes]
        checks.append(_check(
            "cortes", t, "advertencia",
            f"Se detectaron {len(cortes)} de {len(CORTE_PERIODS)} cortes.",
            "Crea las categorías faltantes con el nombre del corte, o usa \"Corte Único\" si el curso tiene uno solo.",
            missing, actions["grades_manage"],
        ))

    # 3) Cada corte con fecha de cierre / actividad con entrega
    corte_ids = {int(c["Id"]) for c in cortes.values() if c.get("_kind") == "item"}
    if cortes:
        without = []
        for p, c in sorted(cortes.items()):
            members = corte_children(c, items) if c.get("_kind") == "category" else [c]
            dues = [d for d in (_due_date_for_grade_item(m, due_by_folder) for m in members) if d]
            linked = any((m.get("AssociatedTool") or {}).get("ToolId") == _TOOL_DROPBOX for m in members)
            if not dues and not linked:
                without.append(_name(c))
        checks.append(_check(
            "cortes-fechas", "Fechas de los cortes",
            "advertencia" if without else "ok",
            ("Estos cortes no tienen fecha de cierre ni una actividad con entrega asociada: no se puede avisar cuándo vencen."
             if without else "Todos los cortes tienen fecha de cierre o una actividad con entrega."),
            "Asocia las actividades del corte a una carpeta de Asignaciones con fecha de entrega." if without else "",
            without, actions["dropbox"] if without else None,
        ))

    # 4) Actividades calificables sin fecha de entrega
    no_due = [
        _strip_html(f.get("Name")) or f"Asignación {f.get('Id')}"
        for f in visible_folders
        if _folder_grade_item_id(f) is not None and _folder_due(f) is None
    ]
    checks.append(_check(
        "sin-fecha", "Actividades calificables sin fecha de entrega",
        "advertencia" if no_due else "ok",
        (f"{len(no_due)} {_plural(len(no_due), 'asignación calificable no tiene', 'asignaciones calificables no tienen')} fecha de entrega."
         if no_due else "Todas las asignaciones calificables tienen fecha de entrega."),
        "Define la fecha de entrega para que aparezcan en el calendario y en las alertas." if no_due else "",
        no_due, actions["dropbox"] if no_due else None,
    ))

    # 5) Fechas fuera del período del curso (importadas de un período anterior)
    if start and end:
        lo, hi = start - timedelta(days=DATE_SLACK_DAYS), end + timedelta(days=DATE_SLACK_DAYS)
        outside = []
        for f in visible_folders:
            d = _folder_due(f)
            if d and not (lo <= d <= hi):
                outside.append(f"{_strip_html(f.get('Name')) or 'Asignación'} ({_fmt_date(d)})")
        for it in items:
            d = _aware(_parse_iso_dt(it.get("DueDate") or it.get("EndDate")))
            if d and not (lo <= d <= hi):
                outside.append(f"{_name(it)} ({_fmt_date(d)})")
        checks.append(_check(
            "fechas-fuera", "Fechas dentro del período del curso",
            "advertencia" if outside else "ok",
            (f"Hay fechas fuera del período del curso ({_fmt_date(start)} – {_fmt_date(end)}); "
             "suele pasar al copiar el curso de un período anterior." if outside
             else "Todas las fechas de entrega están dentro del período del curso."),
            "Actualiza las fechas (Herramientas del curso › Gestionar fechas permite moverlas en bloque)." if outside else "",
            outside, actions["course_dates"] if outside else None,
        ))
    else:
        checks.append(_check("fechas-fuera", "Fechas dentro del período del curso", "info",
                             "El curso no tiene fechas de inicio y fin configuradas; no se revisaron."))

    # 6) Ítems ocultos dentro de los cortes
    hidden = []
    for p, c in sorted(cortes.items()):
        if c.get("_kind") == "category":
            hidden += [f"{_name(it)} ({_name(c)})" for it in items if it.get("CategoryId") == c.get("Id") and it.get("IsHidden") is True]
        elif c.get("IsHidden") is True:
            hidden.append(_name(c))
    if cortes:
        checks.append(_check(
            "ocultos", "Ítems ocultos en los cortes",
            "advertencia" if hidden else "ok",
            (f"{len(hidden)} {_plural(len(hidden), 'ítem está oculto', 'ítems están ocultos')} para los estudiantes dentro de los cortes."
             if hidden else "No hay ítems ocultos dentro de los cortes."),
            "Si ya calificaste estos ítems, hazlos visibles para que los estudiantes vean su nota." if hidden else "",
            hidden, actions["grades_manage"] if hidden else None,
        ))

    # 7) Bonos (informativo)
    bonus = [_name(it) for it in items if _is_bonus(it)]
    if bonus:
        checks.append(_check(
            "bonos", "Bonos", "info",
            f"Se detectaron {len(bonus)} {_plural(len(bonus), 'ítem de bono', 'ítems de bono')}; no cuentan en el promedio ni en la cobertura del gemelo.",
            items=bonus,
        ))

    # 8) Pesos
    checks.append(check_weights(grading_system, items, cats, actions["grades_manage"]))

    # 9) Resultados de aprendizaje alineados
    checks.append(check_outcomes(outcomes, actions["outcomes"]))

    scored = [c for c in checks if c["status"] in ("ok", "advertencia", "error")]
    ok = sum(1 for c in scored if c["status"] == "ok")
    counts = {s: sum(1 for c in checks if c["status"] == s) for s in ("ok", "advertencia", "error", "info")}
    # Se cuentan solo los ítems promediables (sin bonos ni subtotales) para el resumen.
    averaged = averaged_item_ids(items) - corte_ids
    return {
        "orgUnitId": ou,
        "generatedAt": _iso(now),
        "gradingSystem": grading_system,
        "score": round(ok * 100.0 / len(scored)) if scored else None,
        "counts": counts,
        "gradeItemsTotal": len(items),
        "gradedItems": len(averaged),
        "checks": checks,
    }


def check_outcomes(outcomes: Optional[Dict[str, Any]], action) -> Dict[str, Any]:
    """RA del curso alineados a rúbricas o cuestionarios. `outcomes`:
    {"outcomes": {id: {...}}, "aligned": [ids]} o None si no se pudo leer."""
    t = "Resultados de aprendizaje alineados"
    if not isinstance(outcomes, dict):
        return _check("ra", t, "info", "No se pudo revisar la alineación de resultados de aprendizaje.")
    all_ids = {str(k).lower() for k in (outcomes.get("outcomes") or {})}
    if not all_ids:
        return _check("ra", t, "info", "El curso no tiene resultados de aprendizaje (RA) registrados.")
    aligned = {str(x).lower() for x in (outcomes.get("aligned") or [])} & all_ids
    meta = outcomes.get("outcomes") or {}
    missing = [
        (meta.get(k) or {}).get("code") or (meta.get(k) or {}).get("title") or k
        for k in meta if str(k).lower() not in aligned
    ]
    if not aligned:
        return _check(
            "ra", t, "advertencia",
            "Ningún resultado de aprendizaje está alineado a una rúbrica o cuestionario (o no hay permiso para leer las alineaciones).",
            "Alinea cada RA a un criterio de rúbrica o a preguntas de cuestionario para medir su logro.",
            missing, action,
        )
    if missing:
        return _check(
            "ra", t, "advertencia",
            f"{len(aligned)} de {len(all_ids)} resultados de aprendizaje están alineados.",
            "Alinea los RA restantes a un criterio de rúbrica o a preguntas de cuestionario.",
            missing, action,
        )
    return _check("ra", t, "ok", f"Los {len(all_ids)} resultados de aprendizaje están alineados.")


#|---------- Source de producción ----------|
class CourseHealthSource(BrightspaceSummarySource):
    """Lecturas extra sobre el source del resumen de coordinación."""

    async def course_info(self, ou: int):
        return await self.bs.get_course_info(ou)

    async def grade_setup(self, ou: int):
        base = f"{self.bs.base_url}/d2l/api/le/{self.bs.grade_version}/{ou}/grades"
        return await self.bs._request_json("GET", f"{base}/setup/")

    async def outcomes(self, ou: int):
        idx = await self.svc._get_outcome_index(ou)
        rub, quiz = await self.svc._get_alignment_indexes(ou)
        aligned = set()
        for m in (rub or {}, quiz or {}):
            for ids in m.values():
                aligned.update(str(x) for x in (ids or []))
        return {"outcomes": idx or {}, "aligned": sorted(aligned)}

    @property
    def base_url(self) -> str:
        return getattr(self.bs, "base_url", "") or ""


#|---------- Caché por curso ----------|
_ALERTS_CACHE: Dict[int, Tuple[float, Dict[str, Any]]] = {}
_STRUCTURE_CACHE: Dict[int, Tuple[float, Dict[str, Any]]] = {}


def clear_health_cache() -> None:
    _ALERTS_CACHE.clear()
    _STRUCTURE_CACHE.clear()


def _cache_get(cache, key: int, now_m: float) -> Optional[Dict[str, Any]]:
    hit = cache.get(key)
    if hit and (now_m - hit[0]) < HEALTH_TTL_S:
        out = copy.deepcopy(hit[1])
        out["fromCache"] = True
        return out
    return None


def _cache_put(cache, key: int, value: Dict[str, Any], now_m: float) -> None:
    if len(cache) >= CACHE_MAX:
        cache.clear()
    cache[key] = (now_m, copy.deepcopy(value))


async def _safe(coro, default=None):
    try:
        return await coro
    except Exception as e:  # noqa: BLE001 — cada lectura es opcional
        logger.warning("course_health lectura fallo: %s", e)
        return default


async def _summary_for(src, ou: int, *, refresh: bool = False) -> Dict[str, Any]:
    """Resumen de coordinación: primero el guardado (sin Brightspace); si no
    hay o está vencido, se calcula."""
    if not refresh:
        cached = await get_course_summary(src, ou, cached_only=True)
        if not cached.get("pending") and not cached.get("stale"):
            return cached
    return await get_course_summary(src, ou, refresh=refresh)


async def get_teacher_alerts(
    src, ou: int, *, refresh: bool = False, clock: Callable[[], float] = time.monotonic,
) -> Dict[str, Any]:
    key, now_m = int(ou), clock()
    if not refresh:
        hit = _cache_get(_ALERTS_CACHE, key, now_m)
        if hit:
            return hit
    summary, classlist, info = await asyncio.gather(
        _summary_for(src, key, refresh=refresh),
        _safe(src.classlist(key)),
        _safe(src.course_info(key), {}),
    )
    out = build_teacher_alerts(
        summary, ou=key, now=_utcnow(),
        classlist=_rows(classlist) if classlist is not None else None,
        course_info=info or {}, base_url=getattr(src, "base_url", ""),
    )
    out["fromCache"] = False
    _cache_put(_ALERTS_CACHE, key, out, now_m)
    return out


async def _final_grade_available(src, ou: int) -> Optional[bool]:
    cached = await _safe(get_course_summary(src, ou, cached_only=True), {})
    final = (cached or {}).get("finalGrade")
    if isinstance(final, dict) and "available" in final:
        return bool(final["available"])
    try:
        await src.final_grade_values(ou)
        return True
    except Exception as e:  # noqa: BLE001
        from app.services.coordinator_summary import _http_status_of
        if _http_status_of(e) == 404:
            return False
        logger.warning("structure_check ou=%s final grade: %s", ou, e)
        return None


async def get_structure_check(
    src, ou: int, *, refresh: bool = False, clock: Callable[[], float] = time.monotonic,
) -> Dict[str, Any]:
    key, now_m = int(ou), clock()
    if not refresh:
        hit = _cache_get(_STRUCTURE_CACHE, key, now_m)
        if hit:
            return hit
    # El libro de calificaciones es obligatorio: si falla, se propaga.
    grade_items = _rows(await src.grade_items(key))
    categories, folders, info, setup, final_ok, outcomes = await asyncio.gather(
        _safe(src.grade_categories(key), []),
        _safe(src.dropbox_folders(key), []),
        _safe(src.course_info(key), {}),
        _safe(src.grade_setup(key)),
        _final_grade_available(src, key),
        _safe(src.outcomes(key)),
    )
    out = build_structure_check(
        ou=key, now=_utcnow(), grade_items=grade_items,
        categories=_rows(categories), folders=_rows(folders),
        course_info=info or {}, grading_system=normalize_grading_system(setup),
        final_grade_available=final_ok, outcomes=outcomes,
        base_url=getattr(src, "base_url", ""),
    )
    out["fromCache"] = False
    _cache_put(_STRUCTURE_CACHE, key, out, now_m)
    return out
