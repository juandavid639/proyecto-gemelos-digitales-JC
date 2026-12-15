"""Métricas masivas de gradebook (compute_students_gradebook_metrics) con un
cliente Brightspace falso: cobertura, rendimiento ponderado, vencidos vs.
pendientes (incluida la regla de fechas heredadas) e include/exclude ids."""
from datetime import datetime, timedelta, timezone

import pytest

from app.services.gemelo import caches
from app.services.gemelo.gradebook import GradebookMixin


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%S.000Z")


AHORA = datetime.now(timezone.utc)
PASADO = _iso(AHORA - timedelta(days=10))
FUTURO = _iso(AHORA + timedelta(days=10))
INICIO_CURSO = _iso(AHORA - timedelta(days=100))
ANTES_DEL_CURSO = _iso(AHORA - timedelta(days=400))


class FakeBS:
    def __init__(self, items, values_by_user, course_info=None, folders=None):
        self.items = items
        self.values_by_user = values_by_user
        self.course_info = course_info if course_info is not None else {"StartDate": INICIO_CURSO}
        self.folders = folders or []

    async def list_grade_items(self, ou):
        return self.items

    async def list_grade_values_for_user(self, ou, uid):
        v = self.values_by_user.get(uid)
        if isinstance(v, Exception):
            raise v
        return v or []

    async def list_dropbox_folders(self, ou):
        return self.folders

    async def get_course_info(self, ou):
        return self.course_info


class _Svc(GradebookMixin):
    def __init__(self, bs):
        self.bs = bs


@pytest.fixture(autouse=True)
def _cache_limpia():
    caches._COURSE_DATA_CACHE.clear()
    caches._COURSE_DATA_LOCKS.clear()
    yield
    caches._COURSE_DATA_CACHE.clear()
    caches._COURSE_DATA_LOCKS.clear()


ITEMS = [
    {"Id": 1, "Name": "Taller 1", "Weight": 20},
    {"Id": 2, "Name": "Parcial", "Weight": 30, "DueDate": PASADO},
    {"Id": 3, "Name": "Proyecto", "Weight": 50, "DueDate": FUTURO},
]


async def test_cobertura_rendimiento_y_vencidos():
    bs = FakeBS(ITEMS, {101: [
        {"GradeObjectIdentifier": "1", "PointsNumerator": 8, "PointsDenominator": 10,
         "WeightedNumerator": 16, "WeightedDenominator": 20},
    ]})
    out = await _Svc(bs).compute_students_gradebook_metrics(10, [101], None)
    m = out[101]
    assert m["coveragePct"] == 20.0
    assert m["gradedItemsCount"] == 1
    assert m["totalItemsCount"] == 3
    assert m["coverageCountText"] == "1/3"
    assert m["currentPerformancePct"] == 80.0
    assert m["overdueUnscoredCount"] == 1
    assert m["overdueUnscoredWeightPct"] == 30.0
    assert m["pendingUngradedCount"] == 1
    assert m["pendingUngradedWeightPct"] == 50.0
    # Alias de compatibilidad
    assert m["notSubmittedCount"] == 1
    assert m["notSubmittedWeightPct"] == 30.0


async def test_sin_notas_rendimiento_es_none():
    bs = FakeBS(ITEMS, {101: []})
    m = (await _Svc(bs).compute_students_gradebook_metrics(10, [101], None))[101]
    assert m["currentPerformancePct"] is None
    assert m["coveragePct"] == 0.0
    assert m["coverageCountText"] == "0/3"


async def test_fallback_a_puntos_cuando_no_hay_ponderados():
    bs = FakeBS(ITEMS, {101: [
        {"GradeObjectIdentifier": 1, "PointsNumerator": 10, "PointsDenominator": 10},
        {"GradeObjectIdentifier": 2, "PointsNumerator": 5, "PointsDenominator": 10},
    ]})
    m = (await _Svc(bs).compute_students_gradebook_metrics(10, [101], None))[101]
    # (100*20 + 50*30) / 50 = 70
    assert m["currentPerformancePct"] == 70.0
    assert m["coveragePct"] == 50.0


async def test_fecha_heredada_anterior_al_curso_no_cuenta_como_vencida():
    items = [{"Id": 1, "Name": "Importado", "Weight": 100, "DueDate": ANTES_DEL_CURSO}]
    m = (await _Svc(FakeBS(items, {101: []})).compute_students_gradebook_metrics(10, [101], None))[101]
    assert m["overdueUnscoredCount"] == 0
    assert m["pendingUngradedCount"] == 1


async def test_sin_fecha_de_inicio_usa_regla_clasica():
    items = [{"Id": 1, "Name": "Importado", "Weight": 100, "DueDate": ANTES_DEL_CURSO}]
    bs = FakeBS(items, {101: []}, course_info={})
    m = (await _Svc(bs).compute_students_gradebook_metrics(10, [101], None))[101]
    assert m["overdueUnscoredCount"] == 1


async def test_vencimiento_desde_dropbox_asociado():
    items = [{"Id": 1, "Name": "Entrega", "Weight": 100,
              "AssociatedTool": {"ToolId": 2000, "ToolItemId": 77}}]
    bs = FakeBS(items, {101: []}, folders={"Items": [{"Id": 77, "DueDate": PASADO}]})
    m = (await _Svc(bs).compute_students_gradebook_metrics(10, [101], None))[101]
    assert m["overdueUnscoredCount"] == 1


async def test_include_y_exclude_ids_de_la_politica():
    cfg = {"gradingPolicy": {"includeGradeObjectIds": [1, 2], "excludeGradeObjectIds": [2]}}
    m = (await _Svc(FakeBS(ITEMS, {101: []})).compute_students_gradebook_metrics(10, [101], cfg))[101]
    assert m["totalItemsCount"] == 1


async def test_un_estudiante_con_error_no_tumba_a_los_demas():
    bs = FakeBS(ITEMS, {101: RuntimeError("boom"), 102: []})
    out = await _Svc(bs).compute_students_gradebook_metrics(10, [101, 102], None)
    assert set(out) == {102}


async def test_sin_metodos_del_cliente_devuelve_vacio():
    class Vacio:
        pass
    assert await _Svc(Vacio()).compute_students_gradebook_metrics(10, [1], None) == {}


async def test_pesos_en_cero_no_dividen_por_cero():
    items = [{"Id": 1, "Name": "Sin peso", "Weight": 0}]
    bs = FakeBS(items, {101: [{"GradeObjectIdentifier": 1, "PointsNumerator": 3, "PointsDenominator": 4}]})
    m = (await _Svc(bs).compute_students_gradebook_metrics(10, [101], None))[101]
    assert m["coveragePct"] == 0.0
    assert m["currentPerformancePct"] is None


async def test_items_corte_excluidos_de_las_metricas_masivas():
    items = [
        {"Id": 1, "Name": "Taller 1", "Weight": 50},
        {"Id": 2, "Name": "Corte 1", "Weight": 50},
    ]
    bs = FakeBS(items, {101: [
        {"GradeObjectIdentifier": 1, "PointsNumerator": 10, "PointsDenominator": 10,
         "WeightedNumerator": 50, "WeightedDenominator": 50},
        {"GradeObjectIdentifier": 2, "PointsNumerator": 5, "PointsDenominator": 10,
         "WeightedNumerator": 25, "WeightedDenominator": 50},
    ]})
    m = (await _Svc(bs).compute_students_gradebook_metrics(10, [101], None))[101]
    assert m["totalItemsCount"] == 1
    assert m["currentPerformancePct"] == 100.0


#|---------- Promedio de lo calificado y nota final (curso 46555) ----------|
from app.services.grade_filters import averaged_item_ids  # noqa: E402

# Libro por fórmulas como el de 46555: ítems a mano, subtotales de fórmula,
# bono de 0.2 puntos y el total de corte; todos con Weight 10.
LIBRO_FORMULAS = [
    {"Id": 1, "Name": "Primer parcial: teoría", "GradeType": "Numeric", "Weight": 10},
    {"Id": 2, "Name": "Primer parcial: práctica", "GradeType": "Numeric", "Weight": 10},
    {"Id": 3, "Name": "Primer parcial- 0.2", "GradeType": "Formula", "Weight": 10},
    {"Id": 4, "Name": "Bono primer corte", "GradeType": "Numeric", "Weight": 10, "MaxPoints": 0.2},
    {"Id": 5, "Name": "Corte 1 - 0.30 (Final)", "GradeType": "Formula", "Weight": 10},
]


def test_promedio_sin_subtotales_de_formula_ni_bonos():
    assert averaged_item_ids(LIBRO_FORMULAS) == {1, 2}


def test_libro_solo_de_formulas_conserva_sus_items():
    solo = [{"Id": 1, "Name": "Nota 1", "GradeType": "Formula"}, {"Id": 2, "Name": "Nota 2", "GradeType": "Calculated"}]
    assert averaged_item_ids(solo) == {1, 2}


def _val(gid, num, den):
    return {"GradeObjectIdentifier": str(gid), "PointsNumerator": num, "PointsDenominator": den}


async def test_bono_y_subtotal_ya_no_inflan_el_promedio():
    vals = {7: [_val(1, 6, 10), _val(2, 4, 10), _val(3, 1, 2), _val(4, 0.2, 0.2), _val(5, 5, 10)]}
    out = await _Svc(FakeBS(LIBRO_FORMULAS, vals)).compute_students_gradebook_metrics(1, [7], {})
    # Solo teoría (60 %) y práctica (40 %): antes el bono contaba 100 % y el subtotal 50 %.
    assert out[7]["currentPerformancePct"] == 50.0
    assert out[7]["totalItemsCount"] == 2


class FinalBS(FakeBS):
    def __init__(self, rows=None, per_user=None, fail=None):
        super().__init__([], {})
        self.rows, self.per_user, self.fail = rows or [], per_user or {}, fail

    async def list_final_grade_values(self, ou):
        if self.fail:
            raise self.fail
        return self.rows

    async def get_final_calculated_grade(self, ou, uid):
        return self.per_user.get(uid) or {}


def _final_row(uid, num, released=False):
    gv = {"PointsNumerator": num, "PointsDenominator": 100}
    if released:
        gv["ReleasedDate"] = "2026-12-01T00:00:00.000Z"
    return {"User": {"Identifier": str(uid)}, "GradeValue": gv}


async def test_nota_final_por_estudiante():
    bs = FinalBS(rows=[_final_row(7, 38.1, released=True), _final_row(8, 77.4), _final_row(99, 50)])
    out = await _Svc(bs).final_grades_by_user(1, [7, 8])
    assert out == {7: {"pct": 38.1, "released": True}, 8: {"pct": 77.4, "released": False}}


async def test_nota_final_cae_a_la_calculada_por_estudiante():
    bs = FinalBS(rows=[{"User": {"Identifier": "7"}, "GradeValue": None}],
                 per_user={7: {"PointsNumerator": 6.74, "PointsDenominator": 10}})
    out = await _Svc(bs).final_grades_by_user(1, [7])
    assert out[7]["pct"] == pytest.approx(67.4)


async def test_curso_sin_nota_final_devuelve_none():
    assert await _Svc(FinalBS(fail=RuntimeError("404"))).final_grades_by_user(1, [7]) is None
