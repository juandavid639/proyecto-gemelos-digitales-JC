"""Tablero institucional: agregados por área, categoría y total del semestre.

Se calcula SOLO con datos guardados (lista de cursos del semestre que guardó
el superadmin + resúmenes de coordinación en Postgres); nunca consulta
Brightspace. La salida no lleva nombres de estudiantes ni de profesores:
solo conteos, promedios y porcentajes.

Funciones puras (sin BD) para que la matemática se pueda probar sin red.
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional

from app.services.roles import course_area, course_category

DISTRIBUTION_KEYS = ("critico", "observacion", "solido")
FRESHNESS_NOTE = (
    "Datos guardados; se actualizan cuando coordinación consulta el período."
)


def _num(v: Any) -> Optional[float]:
    try:
        if v is None or isinstance(v, bool):
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def _section(summary: Dict[str, Any], name: str) -> Optional[Dict[str, Any]]:
    sec = summary.get(name)
    if isinstance(sec, dict) and "error" not in sec:
        return sec
    return None


def course_metrics(course: Dict[str, Any], summary: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Métricas numéricas de UN curso a partir de su resumen guardado."""
    out: Dict[str, Any] = {
        "area": course_area(course.get("name"), course.get("code")),
        "category": course_category(course.get("name")),
        "hasData": False,
        "students": 0,
        "studentsWithGrade": 0,
        "gradeSum": 0.0,           # avgPct * studentsWithGrade (para el promedio ponderado)
        "distribution": {k: 0 for k in DISTRIBUTION_KEYS},
        "atRisk": 0,
        "cortesTotal": 0,
        "cortesPublished": 0,
        "cortesOverdue": 0,
        "backlogPending": 0,
        "backlogStale": 0,
        "withoutFinalGrade": False,
        "generatedAt": None,
    }
    if not isinstance(summary, dict) or summary.get("pending") or summary.get("error"):
        return out
    out["hasData"] = True
    out["generatedAt"] = summary.get("generatedAt") or None

    final = _section(summary, "finalGrade")
    risk = _section(summary, "risk")

    students = None
    if final and final.get("available"):
        students = _num(final.get("studentsTotal"))
        n = int(_num(final.get("studentsWithGrade")) or 0)
        avg = _num(final.get("avgPct"))
        if n > 0 and avg is not None:
            out["studentsWithGrade"] = n
            out["gradeSum"] = avg * n
        dist = final.get("distribution") or {}
        for k in DISTRIBUTION_KEYS:
            out["distribution"][k] = int(_num(dist.get(k)) or 0)
    elif final is not None and final.get("available") is False:
        out["withoutFinalGrade"] = True
    if students is None and risk:
        students = _num(risk.get("studentsCount"))
    out["students"] = int(students or 0)

    if risk:
        dist = risk.get("riskDistribution") or {}
        out["atRisk"] = int(_num(dist.get("alto")) or 0) + int(_num(dist.get("medio")) or 0)

    rep = _section(summary, "gradeReporting")
    if rep:
        for c in rep.get("cortes") or []:
            if not isinstance(c, dict) or c.get("status") in (None, "error"):
                continue
            out["cortesTotal"] += 1
            if c.get("status") == "publicado":
                out["cortesPublished"] += 1
            elif c.get("status") == "vencido_sin_reporte":
                out["cortesOverdue"] += 1

    backlog = _section(summary, "gradingBacklog")
    if backlog:
        out["backlogPending"] = int(_num(backlog.get("pending")) or 0)
        out["backlogStale"] = int(_num(backlog.get("stalePending")) or 0)
    return out


def _pct(part: float, total: float) -> Optional[float]:
    return round(part * 100.0 / total, 1) if total else None


def _empty_acc() -> Dict[str, Any]:
    return {
        "courses": 0, "coursesWithData": 0, "students": 0, "studentsWithGrade": 0,
        "gradeSum": 0.0, "distribution": {k: 0 for k in DISTRIBUTION_KEYS},
        "atRisk": 0, "cortesTotal": 0, "cortesPublished": 0, "cortesOverdue": 0,
        "backlogPending": 0, "backlogStale": 0, "coursesWithBacklog": 0,
        "withoutFinalGrade": 0, "oldest": None, "newest": None,
    }


def _add(acc: Dict[str, Any], m: Dict[str, Any]) -> None:
    acc["courses"] += 1
    if not m["hasData"]:
        return
    acc["coursesWithData"] += 1
    for k in ("students", "studentsWithGrade", "gradeSum", "atRisk", "cortesTotal",
              "cortesPublished", "cortesOverdue", "backlogPending", "backlogStale"):
        acc[k] += m[k]
    for k in DISTRIBUTION_KEYS:
        acc["distribution"][k] += m["distribution"][k]
    if m["backlogPending"] > 0:
        acc["coursesWithBacklog"] += 1
    if m["withoutFinalGrade"]:
        acc["withoutFinalGrade"] += 1
    ts = m.get("generatedAt")
    if ts:
        if acc["oldest"] is None or ts < acc["oldest"]:
            acc["oldest"] = ts
        if acc["newest"] is None or ts > acc["newest"]:
            acc["newest"] = ts


def _finish(key: Optional[str], acc: Dict[str, Any]) -> Dict[str, Any]:
    n_grade = acc["studentsWithGrade"]
    out: Dict[str, Any] = {
        "courses": acc["courses"],
        "coursesWithData": acc["coursesWithData"],
        "pending": acc["courses"] - acc["coursesWithData"],
        "students": acc["students"],
        "studentsWithGrade": n_grade,
        "avgFinalPct": round(acc["gradeSum"] / n_grade, 1) if n_grade else None,
        "distribution": dict(acc["distribution"]),
        "atRisk": acc["atRisk"],
        "atRiskPct": _pct(acc["atRisk"], acc["students"]),
        "cortes": {
            "total": acc["cortesTotal"],
            "published": acc["cortesPublished"],
            "overdue": acc["cortesOverdue"],
            "publishedPct": _pct(acc["cortesPublished"], acc["cortesTotal"]),
            "overduePct": _pct(acc["cortesOverdue"], acc["cortesTotal"]),
        },
        "gradingBacklog": {
            "pending": acc["backlogPending"],
            "stale": acc["backlogStale"],
            "coursesWithPending": acc["coursesWithBacklog"],
        },
        "withoutFinalGrade": acc["withoutFinalGrade"],
        "freshness": {"oldest": acc["oldest"], "newest": acc["newest"]},
    }
    if key is not None:
        out = {"key": key, **out}
    return out


def aggregate(
    courses: Iterable[Dict[str, Any]],
    summaries: Dict[str, Dict[str, Any]],
) -> Dict[str, Any]:
    """{"total": grupo, "byArea": [grupo…], "byCategory": [grupo…]}.
    `summaries`: {orgUnitId(str): resumen guardado o {"pending": True}}."""
    total = _empty_acc()
    by_area: Dict[str, Dict[str, Any]] = {}
    by_cat: Dict[str, Dict[str, Any]] = {}
    for c in courses:
        if not isinstance(c, dict):
            continue
        m = course_metrics(c, (summaries or {}).get(str(c.get("id"))))
        _add(total, m)
        _add(by_area.setdefault(m["area"], _empty_acc()), m)
        _add(by_cat.setdefault(m["category"], _empty_acc()), m)

    def _groups(d: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
        rows = [_finish(k, acc) for k, acc in d.items()]
        rows.sort(key=lambda g: (-g["courses"], g["key"]))
        return rows

    return {
        "total": _finish(None, total),
        "byArea": _groups(by_area),
        "byCategory": _groups(by_cat),
    }
