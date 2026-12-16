"""Reducción de llamadas a Brightspace: negative caching de outcomes/
alineaciones, ítems ausentes del listado masivo de notas, memo corto de
notas por estudiante, caché de notas finales, dedup en vuelo de
_bs_get_cached y topes de tamaño de los cachés."""
import asyncio

import pytest

from app.api import deps
from app.services.gemelo import caches
from app.services.gemelo_service import GemeloService


class CountingBS:
    """Cliente Brightspace falso que cuenta llamadas por método."""

    def __init__(self, **overrides):
        self.calls = {}
        self.outcome_sets = overrides.get("outcome_sets", [])
        self.outcome_sets_error = overrides.get("outcome_sets_error")
        self.alignments = overrides.get("alignments", [])
        self.items = overrides.get("items", [])
        self.values = overrides.get("values", [])
        self.values_error = overrides.get("values_error")
        self.folders = overrides.get("folders", [])
        self.delay = overrides.get("delay", 0)
        self.final_rows = overrides.get("final_rows", [])
        self.final_error = overrides.get("final_error")
        self.per_user_final = overrides.get("per_user_final", {})

    def _hit(self, name):
        self.calls[name] = self.calls.get(name, 0) + 1

    async def list_outcome_sets(self, ou):
        self._hit("list_outcome_sets")
        await asyncio.sleep(self.delay)
        if self.outcome_sets_error:
            raise self.outcome_sets_error
        return self.outcome_sets

    async def list_alignments(self, ou):
        self._hit("list_alignments")
        await asyncio.sleep(self.delay)
        return self.alignments

    async def list_dropbox_folders(self, ou):
        self._hit("list_dropbox_folders")
        return self.folders

    async def get_dropbox_rubric_assessment(self, orgUnitId, folderId, rubricId, userId):
        self._hit("get_dropbox_rubric_assessment")
        return {}

    async def list_grade_items(self, ou):
        self._hit("list_grade_items")
        return self.items

    async def get_grade_value(self, ou, gid, uid):
        self._hit("get_grade_value")
        raise RuntimeError(f"Brightspace error 404 en /grades/{gid}/values/{uid}")

    async def list_grade_values_for_user(self, ou, uid):
        self._hit("list_grade_values_for_user")
        await asyncio.sleep(self.delay)
        if self.values_error:
            raise self.values_error
        return self.values

    async def list_final_grade_values(self, ou):
        self._hit("list_final_grade_values")
        if self.final_error:
            raise self.final_error
        return self.final_rows

    async def get_final_calculated_grade(self, ou, uid):
        self._hit("get_final_calculated_grade")
        return self.per_user_final.get(uid) or {}


@pytest.fixture(autouse=True)
def _cachés_limpias():
    caches.clear_all_caches()
    deps._BS_CACHE.clear()
    deps._BS_INFLIGHT.clear()
    yield
    caches.clear_all_caches()
    deps._BS_CACHE.clear()
    deps._BS_INFLIGHT.clear()


# ── 1. Outcomes / alineaciones ────────────────────────────────────────────────

async def test_outcomes_vacios_se_cachean_y_misses_concurrentes_se_deduplican():
    bs = CountingBS(outcome_sets=[], alignments=[], delay=0.01)
    svc = GemeloService(bs)

    # 10 builds simultáneos de un curso sin RA → una sola llamada por recurso.
    await asyncio.gather(*[svc._get_outcome_index(5) for _ in range(10)])
    await asyncio.gather(*[svc._get_alignment_index(5) for _ in range(10)])
    # Llamadas posteriores salen del caché negativo.
    assert await svc._get_outcome_index(5) == {}
    assert await svc._get_alignment_index(5) == {}
    assert await svc._get_quiz_alignment_index(5) == {}
    assert bs.calls["list_outcome_sets"] == 1
    assert bs.calls["list_alignments"] == 1


async def test_indices_vacios_expiran_con_ttl_corto():
    bs = CountingBS(outcome_sets=[])
    svc = GemeloService(bs)
    await svc._get_outcome_index(5)
    ts, idx = caches._OUTCOME_SETS_CACHE[5]
    caches._OUTCOME_SETS_CACHE[5] = (ts - caches._EMPTY_RESULT_TTL - 1, idx)
    await svc._get_outcome_index(5)
    assert bs.calls["list_outcome_sets"] == 2


async def test_alineaciones_una_sola_llamada_para_rubricas_y_quizzes():
    bs = CountingBS(alignments=[
        {"ActivityType": "Quiz", "ObjectId": "77", "OutcomeId": "o-1"},
    ])
    svc = GemeloService(bs)
    await svc._get_alignment_index(5)
    await svc._get_quiz_alignment_index(5)
    assert bs.calls["list_alignments"] == 1


async def test_error_transitorio_de_outcomes_no_se_cachea_pero_404_si():
    bs = CountingBS(outcome_sets_error=RuntimeError("timeout de red"))
    svc = GemeloService(bs)
    assert await svc._get_outcome_index(5) == {}
    assert await svc._get_outcome_index(5) == {}
    assert bs.calls["list_outcome_sets"] == 2

    bs404 = CountingBS(outcome_sets_error=RuntimeError("Brightspace error 404 en /lo/"))
    svc404 = GemeloService(bs404)
    await svc404._get_outcome_index(6)
    await svc404._get_outcome_index(6)
    assert bs404.calls["list_outcome_sets"] == 1


# ── 2. Ítems ausentes del listado masivo ──────────────────────────────────────

ITEMS = [
    {"Id": 1, "Name": "Taller", "Weight": 40, "GradeType": "Numeric"},
    {"Id": 2, "Name": "Parcial", "Weight": 30, "GradeType": "Numeric"},
    {"Id": 3, "Name": "Proyecto", "Weight": 30, "GradeType": "Numeric"},
]


async def test_items_ausentes_del_listado_masivo_no_generan_llamadas_por_item():
    bs = CountingBS(items=ITEMS, values=[
        {"GradeObjectIdentifier": "1", "PointsNumerator": 8, "PointsDenominator": 10},
    ])
    out = await GemeloService(bs).build_gemelo(987654, 101)
    flags = [f.get("type") for f in out.get("qualityFlags") or []]
    assert "build_gemelo_failed" not in flags, out.get("qualityFlags")
    assert bs.calls.get("get_grade_value", 0) == 0
    missing = {m["gradeObjectId"]: m["reason"] for m in out["gradebook"]["missingValues"]}
    assert missing == {2: "not_released_or_no_value", 3: "not_released_or_no_value"}


async def test_si_falla_el_listado_masivo_se_consulta_item_por_item():
    bs = CountingBS(items=ITEMS, values_error=RuntimeError("Brightspace error 500"))
    out = await GemeloService(bs).build_gemelo(987654, 101)
    assert bs.calls["get_grade_value"] == 3
    missing = {m["gradeObjectId"] for m in out["gradebook"]["missingValues"]}
    assert missing == {1, 2, 3}


# ── 3. Memo corto de notas por estudiante ─────────────────────────────────────

async def test_memo_de_notas_comparte_una_llamada_entre_llamadas_simultaneas():
    bs = CountingBS(values=[{"GradeObjectIdentifier": "1"}], delay=0.01)
    res = await asyncio.gather(*[
        caches.get_user_grade_values_cached(bs, 5, 101) for _ in range(8)
    ])
    assert all(r == [{"GradeObjectIdentifier": "1"}] for r in res)
    await caches.get_user_grade_values_cached(bs, 5, 101)
    assert bs.calls["list_grade_values_for_user"] == 1
    # Otro estudiante → otra llamada.
    await caches.get_user_grade_values_cached(bs, 5, 102)
    assert bs.calls["list_grade_values_for_user"] == 2


async def test_memo_de_notas_no_cachea_errores_ni_se_comparte_entre_llamadores():
    bs = CountingBS(values_error=RuntimeError("Brightspace error 503"))
    for _ in range(2):
        with pytest.raises(RuntimeError):
            await caches.get_user_grade_values_cached(bs, 5, 101)
    assert bs.calls["list_grade_values_for_user"] == 2

    # Dos clientes con credenciales distintas no comparten entrada.
    a, b = CountingBS(values=[{"x": "a"}]), CountingBS(values=[{"x": "b"}])
    a._tokens, b._tokens = {"access_token": "docente"}, {"access_token": "estudiante"}
    assert await caches.get_user_grade_values_cached(a, 5, 101) == [{"x": "a"}]
    assert await caches.get_user_grade_values_cached(b, 5, 101) == [{"x": "b"}]


async def test_metricas_masivas_y_gemelo_comparten_las_notas_del_estudiante():
    bs = CountingBS(items=ITEMS, values=[
        {"GradeObjectIdentifier": "1", "PointsNumerator": 8, "PointsDenominator": 10},
    ])
    svc = GemeloService(bs)
    await svc.compute_students_gradebook_metrics(987654, [101], None)
    await svc.build_gemelo(987654, 101)
    assert bs.calls["list_grade_values_for_user"] == 1


# ── 4. Notas finales ──────────────────────────────────────────────────────────

async def test_fallback_de_notas_finales_se_cachea():
    bs = CountingBS(
        final_rows=[{"User": {"Identifier": "7"}, "GradeValue": None}],
        per_user_final={7: {"PointsNumerator": 6.74, "PointsDenominator": 10}},
    )
    svc = GemeloService(bs)
    out1 = await svc.final_grades_by_user(1, [8, 7])
    out1[7]["pct"] = -1  # mutar la copia no corrompe el caché
    out2 = await svc.final_grades_by_user(1, [7, 8])
    assert out2[7]["pct"] == pytest.approx(67.4)
    assert bs.calls["get_final_calculated_grade"] == 2  # 2 estudiantes, una vez
    assert bs.calls["list_final_grade_values"] == 1


async def test_curso_sin_nota_final_se_cachea_y_error_transitorio_no():
    bs = CountingBS(final_error=RuntimeError("Brightspace error 404 en /final/"))
    svc = GemeloService(bs)
    assert await svc.final_grades_by_user(1, [7]) is None
    assert await svc.final_grades_by_user(1, [7]) is None
    assert bs.calls["list_final_grade_values"] == 1

    bs2 = CountingBS(final_error=RuntimeError("Brightspace error 503"))
    svc2 = GemeloService(bs2)
    assert await svc2.final_grades_by_user(2, [7]) is None
    assert await svc2.final_grades_by_user(2, [7]) is None
    assert bs2.calls["list_final_grade_values"] == 2


# ── 5. Tope del caché por curso ───────────────────────────────────────────────

async def test_cache_por_curso_desaloja_al_superar_el_tope(monkeypatch):
    monkeypatch.setattr(caches, "_COURSE_DATA_MAX", 5)

    async def fetch():
        return [1]

    for ou in range(12):
        await caches._get_course_data_cached("grade_items", ou, fetch)
    assert len(caches._COURSE_DATA_CACHE) == 5
    # Se conservan las más recientes.
    assert ("grade_items", 11) in caches._COURSE_DATA_CACHE
    assert ("grade_items", 0) not in caches._COURSE_DATA_CACHE
    assert len(caches._COURSE_DATA_LOCKS) <= 6


async def test_cache_por_curso_ttl_vacio_corto():
    calls = []

    async def fetch():
        calls.append(1)
        return []

    await caches._get_course_data_cached("k", 1, fetch, ttl=600, empty_ttl=120)
    ts, data, ttl = caches._COURSE_DATA_CACHE[("k", 1)]
    assert ttl == 120
    await caches._get_course_data_cached("k", 1, fetch, ttl=600, empty_ttl=120)
    assert len(calls) == 1


# ── 6. _bs_get_cached: dedup en vuelo y desalojo ──────────────────────────────

async def test_bs_get_cached_dedup_de_peticiones_simultaneas(monkeypatch):
    calls = []

    async def fake_get(url, headers, params=None, timeout=30):
        calls.append(url)
        await asyncio.sleep(0.01)
        return 200, {"Items": [1]}

    monkeypatch.setattr(deps, "_bs_get", fake_get)
    h = {"Authorization": "Bearer t1"}
    res = await asyncio.gather(*[deps._bs_get_cached("https://x/api", h) for _ in range(6)])
    assert len(calls) == 1
    assert all(r == (200, {"Items": [1]}) for r in res)
    res[0][1]["Items"].append(9)  # cada llamador recibe su propia copia
    assert res[1][1] == {"Items": [1]}
    assert deps._BS_INFLIGHT == {}


async def test_bs_get_cached_errores_simultaneos_se_comparten_pero_no_se_cachean(monkeypatch):
    calls = []

    async def fake_get(url, headers, params=None, timeout=30):
        calls.append(url)
        await asyncio.sleep(0.01)
        return 502, {"error": "bad gateway"}

    monkeypatch.setattr(deps, "_bs_get", fake_get)
    h = {"Authorization": "Bearer t1"}
    await asyncio.gather(*[deps._bs_get_cached("https://x/api", h) for _ in range(3)])
    assert len(calls) == 1
    await deps._bs_get_cached("https://x/api", h)
    assert len(calls) == 2


async def test_bs_get_cached_desaloja_los_mas_antiguos_sin_vaciar(monkeypatch):
    async def fake_get(url, headers, params=None, timeout=30):
        return 200, {"u": url}

    monkeypatch.setattr(deps, "_bs_get", fake_get)
    monkeypatch.setattr(deps, "_BS_CACHE_MAX", 4)
    h = {"Authorization": "Bearer t1"}
    for i in range(10):
        await deps._bs_get_cached(f"https://x/{i}", h)
    assert len(deps._BS_CACHE) == 4
    assert deps._bs_cache_key("https://x/9", h, None) in deps._BS_CACHE
    assert deps._bs_cache_key("https://x/0", h, None) not in deps._BS_CACHE
