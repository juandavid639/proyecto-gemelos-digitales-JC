"""Plan del estudiante ("¿Qué necesito para aprobar?") y "Mi semestre":
matemática pura, armado con un Brightspace falso y los dos endpoints
(solo datos propios, aislamiento de errores por curso, caché por usuario)."""
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.services import student_plan as sp

AHORA = datetime(2026, 10, 1, 12, 0, tzinfo=timezone.utc)


def _it(gid, w, score=None, due=None, overdue=False, name=None):
    return {"gradeObjectId": gid, "name": name or f"Item {gid}", "weight": w,
            "scorePct": score, "dueDate": due, "isOverdue": overdue}


# ─────────────────────────── compute_plan ───────────────────────────

class TestComputePlan:
    def test_alcanzable_calcula_promedio_requerido(self):
        # 65 % calificado con promedio 50 → faltan 35 %: (60*100 - 50*65) / 35
        items = [_it(1, 65, 50.0), _it(2, 35)]
        p = sp.compute_plan(items, watch_pct=70)
        assert p["status"] == "alcanzable"
        assert p["currentAvgPct"] == 50.0
        assert p["coveragePct"] == 65.0
        assert p["pendingWeightPct"] == 35.0
        assert p["neededForPassPct"] == pytest.approx(78.6, abs=0.05)
        assert p["neededForWatchPct"] == pytest.approx(107.1, abs=0.05)
        assert p["watchStatus"] == "no_alcanzable"
        assert p["minFinalPct"] == 32.5 and p["maxFinalPct"] == 67.5
        assert p["grade"] == {"pct": 50.0, "source": "promedio"}

    def test_aprobado_asegurado_aun_con_cero_en_lo_pendiente(self):
        items = [_it(1, 80, 90.0), _it(2, 20)]
        p = sp.compute_plan(items)
        assert p["status"] == "aprobado_asegurado"
        assert p["neededForPassPct"] == 0.0
        assert p["minFinalPct"] == 72.0

    def test_dificil_y_no_alcanzable(self):
        assert sp.compute_plan([_it(1, 50, 25.0), _it(2, 50)])["status"] == "dificil"  # necesita 95
        p = sp.compute_plan([_it(1, 80, 30.0), _it(2, 20)])  # necesita 180
        assert p["status"] == "no_alcanzable"
        assert p["neededForPassPct"] == 180.0
        assert p["maxFinalPct"] == 44.0

    def test_cobertura_cero_necesita_la_nota_minima(self):
        p = sp.compute_plan([_it(1, 40), _it(2, 60)])
        assert p["coveragePct"] == 0.0
        assert p["currentAvgPct"] is None
        assert p["neededForPassPct"] == 60.0
        assert p["status"] == "alcanzable"
        assert p["grade"] == {"pct": None, "source": None}

    def test_cobertura_completa_usa_la_final_publicada(self):
        items = [_it(1, 50, 70.0), _it(2, 50, 50.0)]
        p = sp.compute_plan(items, final_grade_pct=64.0, final_released=True)
        assert p["completo"] is True
        assert p["neededForPassPct"] is None
        assert p["grade"] == {"pct": 64.0, "source": "final"}
        assert p["status"] == "aprobado_asegurado"
        assert p["pendingItems"] == []

    def test_cobertura_completa_reprobada(self):
        p = sp.compute_plan([_it(1, 100, 40.0)])
        assert p["completo"] is True and p["status"] == "no_alcanzable"

    def test_final_no_publicada_no_se_muestra(self):
        p = sp.compute_plan([_it(1, 100, 40.0)], final_grade_pct=90.0, final_released=False)
        assert p["grade"] == {"pct": 40.0, "source": "promedio"}

    def test_pesos_iguales_y_pesos_en_cero(self):
        iguales = sp.compute_plan([_it(1, 25, 80.0), _it(2, 25), _it(3, 25), _it(4, 25)])
        assert iguales["neededForPassPct"] == pytest.approx(53.3, abs=0.05)
        ceros = sp.compute_plan([_it(1, 0, 80.0), _it(2, 0)])
        assert ceros["neededForPassPct"] == 40.0  # se asume que valen lo mismo
        assert ceros["confiabilidad"] == "aproximada"

    def test_sin_items_es_sin_datos(self):
        p = sp.compute_plan([])
        assert p["status"] == "sin_datos"
        assert p["neededForPassPct"] is None

    def test_pendientes_ordenados_por_fecha_y_vencidas(self):
        d1 = AHORA + timedelta(days=3)
        d2 = AHORA - timedelta(days=2)
        items = [_it(1, 30, 80.0), _it(2, 20), _it(3, 30, due=d1), _it(4, 20, due=d2, overdue=True)]
        p = sp.compute_plan(items)
        assert [x["gradeObjectId"] for x in p["pendingItems"]] == [4, 3, 2]
        assert p["overdueCount"] == 1
        assert p["pendingItems"][1]["weightPct"] == 30.0


# ─────────────────── ítems del libro y confiabilidad ───────────────────

class TestItemsYConfiabilidad:
    def test_bonos_cortes_y_excluidos_no_cuentan(self):
        raw = [
            {"Id": 1, "Name": "Taller", "Weight": 50, "GradeType": "Numeric"},
            {"Id": 2, "Name": "Parcial", "Weight": 50, "GradeType": "Numeric"},
            {"Id": 3, "Name": "Bono primer corte", "Weight": 10, "MaxPoints": 0.2},
            {"Id": 4, "Name": "Excluido", "Weight": 10, "ExcludeFromFinalGradeCalculation": True},
        ]
        values = {1: {"PointsNumerator": 8, "PointsDenominator": 10},
                  3: {"PointsNumerator": 0.2, "PointsDenominator": 0.2}}
        items, meta = sp.plan_items_from_gradebook(raw, values, now=AHORA)
        assert [i["gradeObjectId"] for i in items] == [1, 2]
        assert items[0]["scorePct"] == 80.0 and items[1]["scorePct"] is None
        assert meta["bonusCount"] == 1
        assert sp.detect_reliability(items, meta) == ("exacta", None)

    def test_libro_con_formulas_es_aproximado(self):
        raw = [
            {"Id": 1, "Name": "Primer parcial: teoría", "GradeType": "Numeric", "Weight": 10},
            {"Id": 2, "Name": "Primer parcial: práctica", "GradeType": "Numeric", "Weight": 10},
            {"Id": 3, "Name": "Primer parcial- 0.2", "GradeType": "Formula", "Weight": 10},
        ]
        items, meta = sp.plan_items_from_gradebook(raw, {}, now=AHORA)
        assert [i["gradeObjectId"] for i in items] == [1, 2]
        conf, msg = sp.detect_reliability(items, meta)
        assert conf == "aproximada" and "fórmulas" in msg

    def test_pesos_que_no_suman_100_son_aproximados(self):
        items = [_it(i, 10) for i in range(6)]  # todos con peso 10 → suman 60
        assert sp.detect_reliability(items, {})[0] == "aproximada"
        assert sp.detect_reliability([_it(1, 40), _it(2, 60)], {})[0] == "exacta"

    def test_fechas_heredadas_no_cuentan_como_vencidas(self):
        inicio = AHORA - timedelta(days=60)
        raw = [
            {"Id": 1, "Name": "Importada", "Weight": 50, "DueDate": "2020-01-01T00:00:00.000Z"},
            {"Id": 2, "Name": "Vencida", "Weight": 50,
             "DueDate": (AHORA - timedelta(days=1)).isoformat()},
        ]
        items, _ = sp.plan_items_from_gradebook(raw, {}, now=AHORA, course_start=inicio)
        assert items[0]["dueDate"] is None and items[0]["isOverdue"] is False
        assert items[1]["isOverdue"] is True


# ─────────────────────── helpers de Mi semestre ───────────────────────

class TestSemestreHelpers:
    def test_riesgo_con_umbrales_del_curso(self):
        thr = {"critical": 55, "watch": 75}
        assert sp.risk_from_pct(None, thr) == "pending"
        assert sp.risk_from_pct(54.9, thr) == "alto"
        assert sp.risk_from_pct(70, thr) == "medio"
        assert sp.risk_from_pct(80, thr) == "bajo"

    def test_proximas_entregas_14_dias(self):
        pend = [
            {"gradeObjectId": 1, "dueDate": (AHORA + timedelta(days=20)).isoformat(), "isOverdue": False},
            {"gradeObjectId": 2, "dueDate": (AHORA + timedelta(days=5)).isoformat(), "isOverdue": False},
            {"gradeObjectId": 3, "dueDate": (AHORA + timedelta(days=1)).isoformat(), "isOverdue": False},
            {"gradeObjectId": 4, "dueDate": None, "isOverdue": False},
            {"gradeObjectId": 5, "dueDate": (AHORA - timedelta(days=1)).isoformat(), "isOverdue": True},
        ]
        assert [p["gradeObjectId"] for p in sp.upcoming_items(pend, now=AHORA)] == [3, 2]

    def test_orden_por_urgencia(self):
        cursos = [
            {"orgUnitId": 1, "risk": "bajo", "overdueCount": 0, "plan": {"status": "aprobado_asegurado"}},
            {"orgUnitId": 2, "error": True},
            {"orgUnitId": 3, "risk": "medio", "overdueCount": 2, "plan": {"status": "alcanzable"}},
            {"orgUnitId": 4, "risk": "alto", "overdueCount": 0, "plan": {"status": "dificil"}},
            {"orgUnitId": 5, "risk": "medio", "overdueCount": 0, "plan": {"status": "alcanzable"}},
        ]
        assert [c["orgUnitId"] for c in sorted(cursos, key=sp.semester_sort_key)] == [4, 3, 5, 1, 2]

    def test_matriculas_solo_estudiante_activas(self):
        items = [
            {"OrgUnit": {"Id": 1, "Name": "Finanzas"}, "Access": {"ClasslistRoleName": "Estudiante EF", "IsActive": True}},
            {"OrgUnit": {"Id": 2, "Name": "Dicto"}, "Access": {"ClasslistRoleName": "Instructor", "IsActive": True}},
            {"OrgUnit": {"Id": 3, "Name": "Inactivo"}, "Access": {"ClasslistRoleName": "Estudiante EF", "IsActive": False}},
            {"OrgUnit": {"Id": 1, "Name": "Duplicado"}, "Access": {"ClasslistRoleName": "Estudiante EF"}},
            {"OrgUnit": {"Id": 4, "Name": "Sin acceso"}, "Access": {"ClasslistRoleName": "Student", "CanAccess": False}},
        ]
        out = sp.student_enrollment_candidates(items)
        assert [c["orgUnitId"] for c in out] == [1]

    def test_periodo_actual(self):
        iso = lambda d: (AHORA + timedelta(days=d)).isoformat()  # noqa: E731
        assert sp.is_current_term(iso(-30), iso(60), now=AHORA)
        assert not sp.is_current_term(iso(-200), iso(-1), now=AHORA)        # terminado
        assert not sp.is_current_term(iso(40), iso(150), now=AHORA)         # futuro
        assert not sp.is_current_term(iso(-400), None, now=AHORA)           # viejo sin fin
        assert not sp.is_current_term(None, None, False, now=AHORA)         # inactivo
        assert sp.is_current_term(None, None, now=AHORA)                    # sin fechas


# ──────────────────── armado con Brightspace falso ────────────────────

class FakeBS:
    def __init__(self, items, values, final=None, fail_items=False, course_info=None):
        self.items = items
        self.values = values
        self.final = final
        self.fail_items = fail_items
        self.course_info = course_info or {"StartDate": "2026-08-01T00:00:00.000Z"}
        self.values_calls = []

    async def list_grade_items(self, ou):
        if self.fail_items:
            raise RuntimeError("Brightspace error 500")
        return self.items

    async def list_grade_values_for_user(self, ou, uid):
        self.values_calls.append(uid)
        return self.values

    async def list_dropbox_folders(self, ou):
        return []

    async def get_course_info(self, ou):
        return self.course_info

    async def get_final_calculated_grade(self, ou, uid):
        if self.final is None:
            raise RuntimeError("Brightspace error 404")
        return self.final


class FakeSvc:
    def __init__(self, bs):
        self.bs = bs

    async def final_grades_by_user(self, ou, ids):
        return None

    async def _course_start_date(self, ou):
        return datetime(2026, 8, 1, tzinfo=timezone.utc)


ITEMS = [
    {"Id": 1, "Name": "Taller", "Weight": 40, "GradeType": "Numeric"},
    {"Id": 2, "Name": "Proyecto", "Weight": 60, "GradeType": "Numeric",
     "DueDate": "2026-10-05T00:00:00.000Z"},
]
VALUES = [{"GradeObjectIdentifier": "1", "PointsNumerator": 4, "PointsDenominator": 5}]


async def test_build_plan_con_bs_falso():
    svc = FakeSvc(FakeBS(ITEMS, VALUES))
    p = await sp.build_student_course_plan(svc, 77, 501, now=AHORA)
    assert p["orgUnitId"] == 77
    assert p["currentAvgPct"] == 80.0
    assert p["coveragePct"] == 40.0
    assert p["neededForPassPct"] == pytest.approx(46.7, abs=0.05)
    assert p["pendingItems"][0]["name"] == "Proyecto"
    assert p["pendingItems"][0]["weightPct"] == 60.0
    assert p["confiabilidad"] == "exacta"
    assert p["thresholds"] == {"critical": 50.0, "watch": 70.0}
    assert p["finalGradePct"] is None
    assert svc.bs.values_calls == [501]


async def test_build_plan_final_publicada_del_propio_estudiante():
    final = {"PointsNumerator": 7.5, "PointsDenominator": 10, "ReleasedDate": "2026-09-30T00:00:00Z"}
    svc = FakeSvc(FakeBS(ITEMS, VALUES, final=final))
    p = await sp.build_student_course_plan(svc, 78, 501, now=AHORA)
    assert p["finalGradeReleased"] is True
    assert p["grade"] == {"pct": 75.0, "source": "final"}


# ───────────────────────────── endpoints ─────────────────────────────

@pytest.fixture
def app_plan(monkeypatch):
    from app.api import gemelo_student_plan as gsp
    from app.api.course_auth import require_course_member
    from app.rate_limit import limiter

    gsp.clear_semester_cache()
    state = {"bs_by_course": {}, "enrollments": []}

    class RoutingBS:
        """Cada curso responde con su propio FakeBS."""
        def __getattr__(self, name):
            async def call(ou, *a, **k):
                return await getattr(state["bs_by_course"][ou], name)(ou, *a, **k)
            return call

    class Svc(FakeSvc):
        pass

    app = FastAPI()
    app.state.limiter = limiter
    app.include_router(gsp.router, prefix="/gemelo")
    rbs = RoutingBS()  # misma identidad de llamador en todas las peticiones
    app.dependency_overrides[gsp.get_service] = lambda: Svc(rbs)
    app.dependency_overrides[require_course_member] = lambda: {"userId": "501", "isMember": True}

    monkeypatch.setattr(gsp, "_require_token_from_request", lambda r: ("tok", None))
    monkeypatch.setattr(gsp, "_session_from_request", lambda r: {"user_id": "501"})

    async def fake_enrollments(headers, limit=500):
        state["calls"] = state.get("calls", 0) + 1
        return state["enrollments"]

    monkeypatch.setattr(gsp, "_fetch_my_enrollments", fake_enrollments)
    yield app, state
    gsp.clear_semester_cache()


def test_endpoint_plan_usa_el_usuario_de_la_sesion(app_plan):
    app, state = app_plan
    state["bs_by_course"][77] = FakeBS(ITEMS, VALUES)
    r = TestClient(app).get("/gemelo/student/course/77/plan")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "alcanzable"
    assert state["bs_by_course"][77].values_calls == [501]


def _enr(ou, name, role="Estudiante EF"):
    return {"OrgUnit": {"Id": ou, "Name": name}, "Access": {"ClasslistRoleName": role, "IsActive": True}}


def test_endpoint_semestre_aisla_errores_y_cachea(app_plan):
    app, state = app_plan
    hoy = datetime.now(timezone.utc)
    vigente = {"StartDate": (hoy - timedelta(days=30)).isoformat(),
               "EndDate": (hoy + timedelta(days=60)).isoformat()}
    terminado = {"StartDate": (hoy - timedelta(days=200)).isoformat(),
                 "EndDate": (hoy - timedelta(days=10)).isoformat()}
    state["enrollments"] = [
        _enr(1, "Bien"), _enr(2, "Falla"), _enr(3, "Viejo"), _enr(4, "Dicto", "Instructor"),
        _enr(5, "En riesgo"),
    ]
    state["bs_by_course"] = {
        1: FakeBS([{"Id": 1, "Name": "A", "Weight": 100}],
                  [{"GradeObjectIdentifier": "1", "PointsNumerator": 9, "PointsDenominator": 10}],
                  course_info=vigente),
        2: FakeBS([], [], fail_items=True, course_info=vigente),
        3: FakeBS([], [], course_info=terminado),
        5: FakeBS([{"Id": 1, "Name": "A", "Weight": 50}, {"Id": 2, "Name": "B", "Weight": 50}],
                  [{"GradeObjectIdentifier": "1", "PointsNumerator": 2.5, "PointsDenominator": 10}],
                  course_info=vigente),
    }
    client = TestClient(app)
    body = client.get("/gemelo/student/semester").json()
    ids = [c["orgUnitId"] for c in body["courses"]]
    assert ids == [5, 1, 2]  # riesgo primero, el que falla al final; sin terminados ni docente
    por_id = {c["orgUnitId"]: c for c in body["courses"]}
    assert por_id[2]["error"] is True
    assert por_id[5]["risk"] == "alto"
    assert por_id[5]["plan"]["status"] == "dificil"
    assert por_id[1]["grade"] == {"pct": 90.0, "source": "promedio"}
    assert body["errorsCount"] == 1
    # Con errores no se cachea; sin errores sí.
    client.get("/gemelo/student/semester")
    assert state["calls"] == 2
    state["enrollments"] = [_enr(1, "Bien")]
    client.get("/gemelo/student/semester")
    second = client.get("/gemelo/student/semester").json()
    assert state["calls"] == 3 and second["cached"] is True
    client.get("/gemelo/student/semester?refresh=true")
    assert state["calls"] == 4
