"""Fase 2 (concordancia): nota final y umbrales del curso iguales en todas
las páginas — asistente IA y caminos sin bundle cargado."""
from app.services import course_assistant as ca
from app.services import scale_utils


def test_umbrales_por_defecto_si_el_curso_no_tiene_config(monkeypatch):
    import app.config_loader as cl

    def sin_config(ou):
        raise FileNotFoundError(ou)

    monkeypatch.setattr(cl, "load_course_bundle", sin_config)
    assert scale_utils.course_thresholds(123) == {"critical": 50.0, "watch": 70.0}


def test_umbrales_del_curso(monkeypatch):
    import app.config_loader as cl
    monkeypatch.setattr(cl, "load_course_bundle", lambda ou: {"course": {"scale": {"thresholds": {"critical": 60, "watch": 80}}}})
    thr = scale_utils.course_thresholds(1)
    assert thr["critical"] == 60 and thr["watch"] == 80


class _Svc:
    def __init__(self, finals):
        self.finals = finals

    async def final_grades_by_user(self, ou, ids):
        return self.finals


async def test_asistente_recibe_nota_final_y_riesgo_con_umbrales(monkeypatch):
    monkeypatch.setattr(scale_utils, "course_thresholds", lambda ou: {"critical": 50.0, "watch": 70.0})
    estudiantes = [
        {"nombre": "A", "userId": 1, "desempenoPct": 56.6, "riesgo": "medio"},  # final 38.1 → alto
        {"nombre": "B", "userId": 2, "desempenoPct": 61.0, "riesgo": "medio"},  # sin final → promedio
    ]
    out = await ca._with_final_grades(_Svc({1: {"pct": 38.1, "released": False}}), 46555, estudiantes)
    assert out[0]["notaFinalPct"] == 38.1 and out[0]["riesgo"] == "alto"
    assert out[1]["notaFinalPct"] is None and out[1]["riesgo"] == "medio"


async def test_asistente_sin_nota_final_disponible(monkeypatch):
    monkeypatch.setattr(scale_utils, "course_thresholds", lambda ou: {"critical": 50.0, "watch": 70.0})
    out = await ca._with_final_grades(_Svc(None), 1, [{"nombre": "A", "userId": 1, "desempenoPct": 75.0}])
    assert out[0]["notaFinalPct"] is None and out[0]["riesgo"] == "bajo"


# ── Fase 6: riesgo de coordinación por nota final ───────────────────────────
from app.services import coordinator_summary as cs  # noqa: E402


def _fila_final(uid, pct):
    return {"User": {"Identifier": str(uid)}, "GradeValue": {"PointsNumerator": pct, "PointsDenominator": 100}}


def test_coordinacion_usa_la_nota_final_para_el_riesgo():
    final = cs.summarize_final_grades(
        [_fila_final(1, 38.1), _fila_final(2, 66.0), _fila_final(3, 80.0)], {1, 2, 3, 4},
        names={1: "PARDO.BLANCO, JUAN", 2: "B"},
    )
    summary = {
        "finalGrade": final,
        "risk": {"studentsCount": 4, "avgCurrentPerformancePct": 62.0, "riskDistribution": {"alto": 0, "medio": 1, "bajo": 3},
                 "studentsAtRisk": [{"userId": 2, "displayName": "B", "risk": "medio", "currentPerformancePct": 61}]},
    }
    cs.apply_final_grade_risk(summary)
    risk = summary["risk"]
    assert risk["basis"] == "notaFinal"
    assert risk["riskDistribution"] == {"alto": 1, "medio": 1, "bajo": 1, "pending": 1}
    assert [(s["userId"], s["risk"], s["displayName"]) for s in risk["studentsAtRisk"]] == [
        (1, "alto", "PARDO.BLANCO, JUAN"), (2, "medio", "B")]
    assert "atRisk" not in summary["finalGrade"]  # no se guarda duplicado
    assert risk["avgCurrentPerformancePct"] == 62.0  # el promedio se conserva como dato aparte


def test_sin_nota_final_queda_el_riesgo_por_promedio():
    risk = {"riskDistribution": {"alto": 2}, "studentsAtRisk": [{"userId": 9}]}
    summary = {"finalGrade": {"available": False}, "risk": dict(risk)}
    cs.apply_final_grade_risk(summary)
    assert summary["risk"] == risk
