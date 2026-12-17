"""Tests de la salud del curso para el profesor (alertas + chequeo de estructura).

Todo con datos falsos: ni red ni base de datos.
"""
from datetime import datetime, timedelta, timezone

import pytest

from app.services import coordinator_summary as cs
from app.services import course_health as ch

NOW = datetime(2026, 10, 6, 12, 0, tzinfo=timezone.utc)
BASE = "https://cesa.brightspace.com"


def iso(dt):
    return dt.isoformat().replace("+00:00", "Z")


def by_id(items):
    return {x["id"]: x for x in items}


# ── Alertas: cortes ──────────────────────────────────────────────────────────
def _summary(cortes=(), backlog=None, final=None):
    return {
        "orgUnitId": 7,
        "generatedAt": iso(NOW),
        "gradeReporting": {"cortes": list(cortes)},
        "gradingBacklog": backlog or {"pending": 0, "oldestPendingDays": None},
        "finalGrade": final or {"available": False},
    }


def _corte(period, pct, due, status=None, total=20):
    return {
        "period": period, "name": f"Corte {period}", "pct": pct,
        "dueDate": iso(due) if due else None,
        "studentsTotal": total, "studentsWithGrade": round(total * pct / 100),
        "status": status or cs.classify_corte_status(pct, due, NOW),
    }


class TestCorteAlerts:
    def test_corte_por_vencer_en_5_dias(self):
        out = ch.build_teacher_alerts(_summary([_corte(2, 40.0, NOW + timedelta(days=5, hours=2))]), ou=7, now=NOW, base_url=BASE)
        a = by_id(out["alerts"])["corte-por-vencer-2"]
        assert a["severity"] == "media"
        assert a["daysLeft"] == 5 and a["pctGraded"] == 40.0
        assert "40 %" in a["message"] and "vence en 5 días" in a["title"]
        assert a["count"] == 12
        assert a["action"]["url"].startswith(BASE) and "ou=7" in a["action"]["url"]

    def test_corte_que_vence_en_2_dias_es_alta(self):
        out = ch.build_teacher_alerts(_summary([_corte(1, 0.0, NOW + timedelta(days=1))]), ou=7, now=NOW)
        assert out["alerts"][0]["severity"] == "alta"

    def test_corte_lejano_o_publicado_no_alerta(self):
        cortes = [
            _corte(1, 95.0, NOW + timedelta(days=3)),     # publicado
            _corte(2, 10.0, NOW + timedelta(days=20)),    # lejos
            _corte(3, 10.0, None),                        # sin fecha
        ]
        out = ch.build_teacher_alerts(_summary(cortes), ou=7, now=NOW)
        assert out["alerts"] == []
        assert out["counts"] == {"alta": 0, "media": 0, "info": 0}

    def test_corte_vencido_sin_reporte(self):
        out = ch.build_teacher_alerts(_summary([_corte(1, 30.0, NOW - timedelta(days=4))]), ou=7, now=NOW)
        a = by_id(out["alerts"])["corte-vencido-1"]
        assert a["severity"] == "alta"
        assert "hace 4 días" in a["message"] and "30 %" in a["message"]
        assert a["items"] == ["14 estudiantes sin nota"]

    def test_seccion_con_error_genera_nota(self):
        s = _summary()
        s["gradeReporting"] = {"error": "x"}
        out = ch.build_teacher_alerts(s, ou=7, now=NOW, classlist=[])
        assert out["alerts"] == []
        assert any("cortes" in n for n in out["notes"])


# ── Alertas: entregas sin calificar ──────────────────────────────────────────
class TestGradingAlert:
    def _backlog(self):
        status = {"items": [
            {"ok": True, "id": 1, "name": "Taller 1", "pendingGrading": [
                {"submittedAt": iso(NOW - timedelta(days=10))},
                {"submittedAt": iso(NOW - timedelta(days=2))},
            ]},
            {"ok": True, "id": 2, "name": "Ensayo", "pendingGrading": [
                {"submittedAt": iso(NOW - timedelta(days=20))},
            ]},
            {"ok": True, "id": 3, "name": "Quiz", "pendingGrading": [
                {"submittedAt": iso(NOW - timedelta(days=1))},
            ]},
        ]}
        return cs.grading_backlog_from_status(status, NOW)

    def test_backlog_detalle_por_carpeta(self):
        b = self._backlog()
        assert b["pending"] == 4 and b["stalePending"] == 2 and b["oldestPendingDays"] == 20
        assert [f["name"] for f in b["folders"]] == ["Ensayo", "Taller 1", "Quiz"]
        assert b["folders"][1]["stale"] == 1

    def test_alerta_con_carpetas(self):
        out = ch.build_teacher_alerts(_summary(backlog=self._backlog()), ou=7, now=NOW)
        a = by_id(out["alerts"])["entregas-sin-calificar"]
        assert a["count"] == 2 and a["severity"] == "alta"  # la más antigua: 20 días
        assert a["items"] == ["Ensayo (1 · 20 días)", "Taller 1 (1 · 10 días)"]
        assert a["oldestPendingDays"] == 20

    def test_resumen_guardado_sin_detalle(self):
        out = ch.build_teacher_alerts(_summary(backlog={"pending": 5, "oldestPendingDays": 9}), ou=7, now=NOW)
        a = by_id(out["alerts"])["entregas-sin-calificar"]
        assert a["count"] == 5 and a["severity"] == "media" and a["items"] == []

    def test_pendientes_recientes_no_alertan(self):
        out = ch.build_teacher_alerts(_summary(backlog={"pending": 3, "oldestPendingDays": 5}), ou=7, now=NOW)
        assert out["alerts"] == []


# ── Alertas: estudiantes sin acceso ──────────────────────────────────────────
INFO_ACTIVO = {"StartDate": iso(NOW - timedelta(days=60)), "EndDate": iso(NOW + timedelta(days=60))}


class TestInactiveStudents:
    def _classlist(self):
        return [
            {"Identifier": "1", "DisplayName": "Ana", "RoleName": "Estudiante", "LastAccessed": iso(NOW - timedelta(days=20))},
            {"Identifier": "2", "DisplayName": "Beto", "RoleName": "Estudiante", "LastAccessed": iso(NOW - timedelta(days=2))},
            {"Identifier": "3", "DisplayName": "Caro", "RoleName": "Estudiante", "LastAccessed": None},
            {"Identifier": "9", "DisplayName": "Profe", "RoleName": "Instructor", "LastAccessed": iso(NOW - timedelta(days=90))},
        ]

    def test_solo_estudiantes_inactivos(self):
        out = ch.build_teacher_alerts(_summary(), ou=7, now=NOW, classlist=self._classlist(), course_info=INFO_ACTIVO)
        a = by_id(out["alerts"])["estudiantes-sin-acceso"]
        assert a["count"] == 2 and a["severity"] == "media"
        assert a["items"] == ["Caro (nunca ha ingresado)", "Ana (hace 20 días)"]
        assert {s["userId"] for s in a["students"]} == {1, 3}

    def test_sin_campo_de_acceso_se_omite(self):
        rows = [{"Identifier": "1", "DisplayName": "Ana", "RoleName": "Estudiante"}]
        assert ch.inactive_students(rows, NOW) is None
        out = ch.build_teacher_alerts(_summary(), ou=7, now=NOW, classlist=rows, course_info=INFO_ACTIVO)
        assert out["alerts"] == []

    def test_curso_recien_iniciado_o_terminado_no_alerta(self):
        recien = {"StartDate": iso(NOW - timedelta(days=5))}
        terminado = {"StartDate": iso(NOW - timedelta(days=120)), "EndDate": iso(NOW - timedelta(days=3))}
        for info in (recien, terminado):
            out = ch.build_teacher_alerts(_summary(), ou=7, now=NOW, classlist=self._classlist(), course_info=info)
            assert "estudiantes-sin-acceso" not in by_id(out["alerts"])


# ── Alertas: calificación final ──────────────────────────────────────────────
class TestFinalGradeAlert:
    FINAL = {"available": True, "studentsWithGrade": 20, "released": 5}

    def test_curso_terminado_con_final_sin_publicar(self):
        info = {"EndDate": iso(NOW - timedelta(days=3))}
        out = ch.build_teacher_alerts(_summary(final=self.FINAL), ou=7, now=NOW, course_info=info, classlist=[])
        a = by_id(out["alerts"])["final-no-publicada"]
        assert a["severity"] == "info" and a["count"] == 15

    def test_curso_en_curso_no_alerta(self):
        out = ch.build_teacher_alerts(_summary(final=self.FINAL), ou=7, now=NOW, course_info=INFO_ACTIVO)
        assert "final-no-publicada" not in by_id(out["alerts"])

    def test_orden_por_severidad(self):
        s = _summary(
            cortes=[_corte(2, 40.0, NOW + timedelta(days=5)), _corte(1, 30.0, NOW - timedelta(days=4))],
            final=self.FINAL,
        )
        out = ch.build_teacher_alerts(s, ou=7, now=NOW, course_info={"EndDate": iso(NOW - timedelta(days=1))})
        assert [a["severity"] for a in out["alerts"]] == ["alta", "media", "info"]


# ── Chequeo de estructura ────────────────────────────────────────────────────
COURSE = {"StartDate": iso(NOW - timedelta(days=60)), "EndDate": iso(NOW + timedelta(days=60))}


def _structure(**kw):
    base = dict(ou=7, now=NOW, grade_items=[], categories=[], folders=[], course_info=COURSE,
                grading_system="Weighted", final_grade_available=True, outcomes=None)
    base.update(kw)
    return ch.build_structure_check(**base)


def _weighted_book():
    cats = [
        {"Id": 1, "Name": "Corte 1", "Weight": 30, "WeightDistributionType": 0},
        {"Id": 2, "Name": "Corte 2", "Weight": 30, "WeightDistributionType": 0},
        {"Id": 3, "Name": "Corte 3", "Weight": 40, "WeightDistributionType": 0},
    ]
    items = []
    n = 10
    for cid in (1, 2, 3):
        for k in range(2):
            n += 1
            items.append({
                "Id": n, "Name": f"Actividad {n}", "CategoryId": cid, "Weight": 50,
                "GradeType": "Numeric",
                "AssociatedTool": {"ToolId": 2000, "ToolItemId": 100 + n},
            })
    folders = [
        {"Id": 100 + it["Id"], "Name": it["Name"], "DueDate": iso(NOW + timedelta(days=it["Id"])),
         "Assessment": {"GradeItemId": it["Id"]}}
        for it in items
    ]
    return cats, items, folders


class TestStructureCheck:
    def test_libro_bien_armado_todo_ok(self):
        cats, items, folders = _weighted_book()
        out = _structure(grade_items=items, categories=cats, folders=folders,
                         outcomes={"outcomes": {"A": {"code": "RA1"}}, "aligned": ["a"]})
        checks = by_id(out["checks"])
        bad = [c for c in out["checks"] if c["status"] not in ("ok", "info")]
        assert bad == []
        assert out["score"] == 100
        assert checks["cortes"]["status"] == "ok"
        assert checks["pesos"]["status"] == "ok"
        assert checks["ra"]["status"] == "ok"
        assert "bonos" not in checks

    def test_pesos_que_no_suman_100(self):
        cats, items, folders = _weighted_book()
        cats[2]["Weight"] = 30
        items[0]["Weight"] = 40
        out = _structure(grade_items=items, categories=cats, folders=folders)
        c = by_id(out["checks"])["pesos"]
        assert c["status"] == "error"
        assert "Total del curso: 90 %" in c["items"]
        assert "Corte 1: sus ítems suman 90 %" in c["items"]
        assert out["score"] < 100

    def test_formula_46555_no_se_marca_por_pesos(self):
        # 46555: libro por fórmula, todos los ítems con peso 10 (suman 60).
        items = [{"Id": i, "Name": f"Item {i}", "Weight": 10, "GradeType": "Numeric"} for i in range(1, 7)]
        items.append({"Id": 50, "Name": "Corte 1", "GradeType": "Formula", "Weight": 10})
        out = _structure(grade_items=items, grading_system="Formula")
        assert by_id(out["checks"])["pesos"]["status"] == "ok"
        # Sin saber el sistema tampoco se marca.
        out = _structure(grade_items=items, grading_system=None)
        assert by_id(out["checks"])["pesos"]["status"] == "info"

    def test_normalize_grading_system(self):
        assert ch.normalize_grading_system({"GradingSystem": "Formula"}) == "Formula"
        assert ch.normalize_grading_system({"GradingSystem": "weighted"}) == "Weighted"
        assert ch.normalize_grading_system(None) is None

    def test_sin_nota_final_es_error(self):
        out = _structure(final_grade_available=False)
        c = by_id(out["checks"])["nota-final"]
        assert c["status"] == "error" and c["suggestion"]

    def test_sin_cortes_y_cortes_incompletos(self):
        out = _structure(grade_items=[{"Id": 1, "Name": "Taller"}])
        assert by_id(out["checks"])["cortes"]["status"] == "advertencia"
        cats = [{"Id": 1, "Name": "Corte 1"}, {"Id": 2, "Name": "Corte 2"}]
        out = _structure(categories=cats)
        c = by_id(out["checks"])["cortes"]
        assert c["status"] == "advertencia" and c["items"] == ["Corte 3"]

    def test_corte_unico_ok(self):
        out = _structure(categories=[{"Id": 1, "Name": "Corte Único"}])
        assert by_id(out["checks"])["cortes"]["status"] == "ok"

    def test_corte_sin_fecha(self):
        cats = [{"Id": 1, "Name": "Corte Único"}]
        items = [{"Id": 5, "Name": "Taller", "CategoryId": 1}]
        c = by_id(_structure(categories=cats, grade_items=items)["checks"])["cortes-fechas"]
        assert c["status"] == "advertencia" and c["items"] == ["Corte Único"]

    def test_asignacion_sin_fecha_y_fechas_fuera_del_periodo(self):
        folders = [
            {"Id": 1, "Name": "Sin fecha", "Assessment": {"GradeItemId": 9}},
            {"Id": 2, "Name": "Vieja", "DueDate": iso(NOW - timedelta(days=200)), "GradeItemId": 10},
            {"Id": 3, "Name": "Oculta", "IsHidden": True, "GradeItemId": 11},
            {"Id": 4, "Name": "No calificable"},
        ]
        checks = by_id(_structure(folders=folders)["checks"])
        assert checks["sin-fecha"]["items"] == ["Sin fecha"]
        assert checks["fechas-fuera"]["status"] == "advertencia"
        assert checks["fechas-fuera"]["items"][0].startswith("Vieja (")

    def test_sin_fechas_de_curso_es_info(self):
        assert by_id(_structure(course_info={})["checks"])["fechas-fuera"]["status"] == "info"

    def test_ocultos_y_bonos(self):
        cats = [{"Id": 1, "Name": "Corte Único"}]
        items = [
            {"Id": 5, "Name": "Taller", "CategoryId": 1, "IsHidden": True},
            {"Id": 6, "Name": "Bono participación", "CategoryId": 1},
            {"Id": 7, "Name": "Extra", "IsBonus": True},
        ]
        checks = by_id(_structure(categories=cats, grade_items=items)["checks"])
        assert checks["ocultos"]["items"] == ["Taller (Corte Único)"]
        assert checks["bonos"]["status"] == "info"
        assert checks["bonos"]["items"] == ["Bono participación", "Extra"]

    def test_bonos_no_cuentan_en_pesos(self):
        cats, items, folders = _weighted_book()
        items.append({"Id": 99, "Name": "Bono", "CategoryId": 1, "Weight": 10, "IsBonus": True})
        out = _structure(grade_items=items, categories=cats, folders=folders)
        assert by_id(out["checks"])["pesos"]["status"] == "ok"

    def test_ra_parcialmente_alineados(self):
        outcomes = {"outcomes": {"a": {"code": "RA1"}, "b": {"code": "RA2"}}, "aligned": ["A"]}
        c = by_id(_structure(outcomes=outcomes)["checks"])["ra"]
        assert c["status"] == "advertencia" and c["items"] == ["RA2"]
        c = by_id(_structure(outcomes={"outcomes": {}, "aligned": []})["checks"])["ra"]
        assert c["status"] == "info"

    def test_info_no_cuenta_en_el_puntaje(self):
        out = _structure(final_grade_available=None, grading_system=None, course_info={})
        # Solo cuenta "cortes" (advertencia, sin cortes) y "sin-fecha" (ok).
        assert out["score"] == 50
        assert out["counts"]["info"] >= 3


# ── Orquestación con caché ───────────────────────────────────────────────────
class FakeSource:
    base_url = BASE

    def __init__(self):
        self.calls = {"items": 0, "classlist": 0}

    async def classlist(self, ou):
        self.calls["classlist"] += 1
        return [{"Identifier": "1", "DisplayName": "Ana", "RoleName": "Estudiante"}]

    async def course_info(self, ou):
        return {}

    async def grade_items(self, ou):
        self.calls["items"] += 1
        return [{"Id": 1, "Name": "Corte Único", "GradeType": "Formula"}]

    async def grade_categories(self, ou):
        return []

    async def dropbox_folders(self, ou):
        raise RuntimeError("403")

    async def grade_setup(self, ou):
        return {"GradingSystem": "Formula"}

    async def outcomes(self, ou):
        raise RuntimeError("sin scope")


@pytest.fixture(autouse=True)
def _clean_cache():
    ch.clear_health_cache()
    yield
    ch.clear_health_cache()


async def test_alertas_usan_resumen_guardado_y_cachean(monkeypatch):
    calls = []

    async def fake_summary(src, ou, *, refresh=False, cached_only=False):
        calls.append(("cached" if cached_only else "compute"))
        if cached_only:
            return {"orgUnitId": ou, "pending": True}
        return _summary([_corte(1, 10.0, NOW - timedelta(days=1))])

    monkeypatch.setattr(ch, "get_course_summary", fake_summary)
    src = FakeSource()
    a = await ch.get_teacher_alerts(src, 7)
    assert calls == ["cached", "compute"]
    assert a["fromCache"] is False and a["alerts"][0]["id"] == "corte-vencido-1"
    b = await ch.get_teacher_alerts(src, 7)
    assert b["fromCache"] is True and src.calls["classlist"] == 1


async def test_estructura_tolera_lecturas_fallidas_y_cachea(monkeypatch):
    async def fake_summary(src, ou, *, refresh=False, cached_only=False):
        return {"orgUnitId": ou, "finalGrade": {"available": True}}

    monkeypatch.setattr(ch, "get_course_summary", fake_summary)
    src = FakeSource()
    out = await ch.get_structure_check(src, 7)
    checks = by_id(out["checks"])
    assert out["gradingSystem"] == "Formula"
    assert checks["nota-final"]["status"] == "ok"
    assert checks["pesos"]["status"] == "ok"
    assert checks["ra"]["status"] == "info"
    again = await ch.get_structure_check(src, 7)
    assert again["fromCache"] is True and src.calls["items"] == 1
    await ch.get_structure_check(src, 7, refresh=True)
    assert src.calls["items"] == 2
