"""Cursos del coordinador por semestre real de Brightspace (los nombres de
los cursos actuales no traen el código del período)."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import gemelo_coordinator as gc

SEMESTRES = [
    {"Identifier": "45558", "Code": "202620", "Name": "202620 2DO PREGRADO / POSGRADO"},
    {"Identifier": "40081", "Code": "202610", "Name": "202610 1ER PREGRADO / POSGRADO"},
]
OFERTAS = [
    {"id": "29120", "name": "Analítica", "code": "A1", "semesterCode": "202620", "semesterName": "202620 2DO"},
    {"id": "30001", "name": "Finanzas", "code": "F1", "semesterCode": "202620", "semesterName": "202620 2DO"},
    {"id": "30002", "name": "Mercadeo", "code": "M1", "semesterCode": "202620", "semesterName": "202620 2DO"},
]
MATRICULAS = [
    {"OrgUnit": {"Id": 29120}, "Access": {"ClasslistRoleName": "Coordinador Administrativo"}},
    {"OrgUnit": {"Id": 30001}, "Access": {"ClasslistRoleName": "Estudiante EF"}},
    {"OrgUnit": {"Id": 99999}, "Role": {"Id": 109}},
]


@pytest.fixture
def client(monkeypatch):
    async def fake_collect(headers, out):
        out.extend(SEMESTRES)

    async def fake_offerings(headers, sem):
        return [o for o in OFERTAS if sem["Code"] == "202620"]

    async def fake_whoami(headers):
        return "777", None

    async def fake_merged(headers, uid, err, limit):
        return [], [], MATRICULAS

    monkeypatch.setattr(gc, "_require_token_from_request", lambda r: ("tok", None))
    monkeypatch.setattr(gc, "_collect_semesters", fake_collect)
    monkeypatch.setattr(gc, "fetch_semester_course_offerings", fake_offerings)
    monkeypatch.setattr(gc, "_get_whoami_id", fake_whoami)
    monkeypatch.setattr(gc, "merged_own_enrollments", fake_merged)
    # Lista de cursos por semestre en memoria (sin Postgres).
    guardados = {}
    monkeypatch.setattr(gc.summary_store, "save_semester_courses", lambda sid, data: guardados.__setitem__(int(sid), data))
    monkeypatch.setattr(gc.summary_store, "load_semester_courses", lambda sid: guardados.get(int(sid)))
    monkeypatch.setattr(gc.summary_store, "load_all_semester_courses", lambda: dict(guardados))
    app = FastAPI()
    app.include_router(gc.router)
    return TestClient(app)


def test_roles_de_staff_excluyen_estudiantes():
    staff = gc._own_staff_roles(MATRICULAS)
    assert staff == {"29120": "Coordinador Administrativo", "99999": "Instructor"}


def test_coordinador_solo_ve_sus_cursos_del_semestre(client, monkeypatch):
    monkeypatch.setattr(gc, "_session_from_request", lambda r: {"user_id": "777", "role": None})
    r = client.get("/coordinator/courses?semesterId=45558")
    assert r.status_code == 200
    body = r.json()
    assert body["semester"] == {"id": 45558, "code": "202620", "name": "202620 2DO PREGRADO / POSGRADO"}
    assert [c["id"] for c in body["items"]] == ["29120"]
    assert body["items"][0]["roleName"] == "Coordinador Administrativo"


def test_superadmin_ve_todos_los_cursos_del_semestre(client, monkeypatch):
    monkeypatch.setattr(gc, "_session_from_request", lambda r: {"user_id": "1", "role": "Super Administrator"})
    r = client.get("/coordinator/courses?semesterId=45558")
    assert r.status_code == 200
    assert r.json()["count"] == 3


def test_coordinador_sin_acceso_a_la_estructura_usa_la_lista_guardada(client, monkeypatch):
    # El superadmin guarda la lista completa del semestre…
    monkeypatch.setattr(gc, "_session_from_request", lambda r: {"user_id": "1", "role": "Super Administrator"})
    assert client.get("/coordinator/courses?semesterId=45558").json()["count"] == 3

    # …y un coordinador al que Brightspace no le lista el semestre ve solo
    # los cursos donde tiene matrícula de staff.
    async def sin_estructura(headers, sem):
        return []

    monkeypatch.setattr(gc, "fetch_semester_course_offerings", sin_estructura)
    monkeypatch.setattr(gc, "_session_from_request", lambda r: {"user_id": "777", "role": None})
    r = client.get("/coordinator/courses?semesterId=45558&refresh=true")
    assert r.status_code == 200
    assert [(c["id"], c["roleName"]) for c in r.json()["items"]] == [("29120", "Coordinador Administrativo")]


def test_semestre_inexistente_es_404(client, monkeypatch):
    monkeypatch.setattr(gc, "_session_from_request", lambda r: {"user_id": "777"})
    r = client.get("/coordinator/courses?semesterId=1")
    assert r.status_code == 404


def test_lista_de_cursos_se_cachea_por_usuario(client, monkeypatch):
    calls = []
    orig = gc.fetch_semester_course_offerings

    async def counting(headers, sem):
        calls.append(sem["Code"])
        return await orig(headers, sem)

    monkeypatch.setattr(gc, "fetch_semester_course_offerings", counting)
    monkeypatch.setattr(gc, "_session_from_request", lambda r: {"user_id": "777"})
    client.get("/coordinator/courses?semesterId=45558")
    client.get("/coordinator/courses?semesterId=45558")
    assert len(calls) == 1
    client.get("/coordinator/courses?semesterId=45558&refresh=true")
    assert len(calls) == 2


def test_overview_devuelve_cursos_y_estado_guardado(client, monkeypatch):
    monkeypatch.setattr(gc, "_session_from_request", lambda r: {"user_id": "777"})

    async def fake_stored(ids):
        return {str(i): {"orgUnitId": i, "pending": True} for i in ids}

    monkeypatch.setattr(gc, "stored_summaries", fake_stored)
    r = client.get("/coordinator/overview?semesterId=45558")
    assert r.status_code == 200
    body = r.json()
    assert [c["id"] for c in body["items"]] == ["29120"]
    assert body["summaries"] == {"29120": {"orgUnitId": 29120, "pending": True}}


#|---------- Lector de coordinación (COORDINATOR_VIEWER_IDS) ----------|
VIEWER = {"user_id": "9630", "role": None}


@pytest.fixture
def viewer_ids(monkeypatch):
    from app.api import course_auth
    monkeypatch.setattr(course_auth, "_COORDINATOR_VIEWER_IDS", {"9630"})


def test_lector_sin_lista_guardada_recibe_409(client, monkeypatch, viewer_ids):
    monkeypatch.setattr(gc, "_session_from_request", lambda r: VIEWER)
    r = client.get("/coordinator/courses?semesterId=45558")
    assert r.status_code == 409


def test_lector_ve_la_lista_que_guardo_el_superadmin_sin_brightspace(client, monkeypatch, viewer_ids):
    monkeypatch.setattr(gc, "_session_from_request", lambda r: {"user_id": "1", "role": "Super Administrator"})
    assert client.get("/coordinator/courses?semesterId=45558").json()["count"] == 3

    async def prohibido(*a, **k):
        raise AssertionError("el lector no debe consultar Brightspace")

    monkeypatch.setattr(gc, "_collect_semesters", prohibido)
    monkeypatch.setattr(gc, "fetch_semester_course_offerings", prohibido)
    monkeypatch.setattr(gc, "merged_own_enrollments", prohibido)
    monkeypatch.setattr(gc, "_session_from_request", lambda r: VIEWER)
    r = client.get("/coordinator/courses?semesterId=45558")
    assert r.status_code == 200
    assert [c["id"] for c in r.json()["items"]] == ["29120", "30001", "30002"]


def _guardar_lista_como_superadmin(client, monkeypatch):
    monkeypatch.setattr(gc, "_session_from_request", lambda r: {"user_id": "1", "role": "Super Administrator"})
    assert client.get("/coordinator/courses?semesterId=45558").json()["count"] == 3


def test_lector_en_lote_solo_recibe_lo_guardado(client, monkeypatch, viewer_ids):
    _guardar_lista_como_superadmin(client, monkeypatch)
    llamadas = []

    async def fake_summary(src, ou, **kw):
        llamadas.append((src, kw))
        return {"orgUnitId": ou, "pending": True}

    monkeypatch.setattr(gc, "_session_from_request", lambda r: VIEWER)
    monkeypatch.setattr(gc, "get_course_summary", fake_summary)
    client.app.dependency_overrides[gc.get_service] = lambda: None
    r = client.post("/coordinator/summary/batch", json={"orgUnitIds": [29120, 30001], "refresh": True})
    assert r.status_code == 200
    assert llamadas and all(src is None and kw == {"cached_only": True} for src, kw in llamadas)


def test_lector_en_resumen_de_curso_solo_recibe_lo_guardado(client, monkeypatch, viewer_ids):
    _guardar_lista_como_superadmin(client, monkeypatch)
    llamadas = []

    async def fake_summary(src, ou, **kw):
        llamadas.append((src, kw))
        return {"orgUnitId": ou, "pending": True}

    monkeypatch.setattr(gc, "_session_from_request", lambda r: VIEWER)
    monkeypatch.setattr(gc, "get_course_summary", fake_summary)
    client.app.dependency_overrides[gc.get_service] = lambda: None
    r = client.get("/coordinator/course/30002/summary?refresh=true")
    assert r.status_code == 200
    assert llamadas == [(None, {"cached_only": True})]


def test_superadmin_no_es_lector_aunque_este_en_la_lista(viewer_ids):
    from app.api.course_auth import is_coordinator_viewer_session
    assert is_coordinator_viewer_session({"user_id": "9630"})
    assert not is_coordinator_viewer_session({"user_id": "9630", "role": "Administrator"})
    assert not is_coordinator_viewer_session({"user_id": "777"})
