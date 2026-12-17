"""Roles institucionales (director de programa, vicerrectoría, lector) y
tablero institucional agregado."""
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import course_auth
from app.api import gemelo_admin
from app.api import gemelo_coordinator as gc
from app.api import gemelo_institutional as gi
from app.api import gemelo_roles as gr
from app.services import coordinator_summary_store as store
from app.services import institutional
from app.services import roles

SEM = 45558
CURSOS = [
    {"id": "101", "name": "202710 1ER PREGRADO / POSGRADO CONTABILIDAD (FIN-05633-S01)", "code": "C1"},
    {"id": "102", "name": "202710 MAESTRÍA EN FINANZAS (FIN-07000-S01)", "code": "C2"},
    {"id": "103", "name": "202710 1ER PREGRADO MATEMÁTICAS (MAT-01000-S02)", "code": "C3"},
]
LISTA = {"semester": {"id": SEM, "code": "202710", "name": "202710 1ER"}, "count": 3, "items": CURSOS}

SUPER = {"user_id": "1", "role": "Super Administrator"}
DIRECTOR = {"user_id": "500", "role": None}
VICE = {"user_id": "600", "role": None}
LECTOR_DB = {"user_id": "700", "role": None}
PROFESOR = {"user_id": "777", "role": None}

ROLES_DB = {
    "500": [{"role": roles.ROLE_DIRECTOR, "scope": {"areas": ["FIN"], "categories": ["PREGRADO"]}}],
    "600": [{"role": roles.ROLE_VICERRECTORIA, "scope": None}],
    "700": [{"role": roles.ROLE_LECTOR, "scope": None}],
}


def _resumen(ou, *, students=20, with_grade=10, avg=60.0, dist=(2, 3, 5), alto=2, medio=3,
             cortes=("publicado", "vencido_sin_reporte"), pending=4, stale=1, final=True,
             generated="2026-12-01T10:00:00+00:00"):
    s = {
        "orgUnitId": ou,
        "generatedAt": generated,
        "risk": {
            "studentsCount": students,
            "riskDistribution": {"alto": alto, "medio": medio, "bajo": 5, "pending": 0},
            "studentsAtRisk": [{"userId": 1, "displayName": "Ana Secreta", "risk": "alto"}],
        },
        "gradeReporting": {"cortes": [{"period": i + 1, "status": st} for i, st in enumerate(cortes)]},
        "gradingBacklog": {"pending": pending, "stalePending": stale},
        "teachers": [{"name": "Profesor Secreto"}],
    }
    if final:
        s["finalGrade"] = {
            "available": True, "studentsTotal": students, "studentsWithGrade": with_grade,
            "avgPct": avg,
            "distribution": {"critico": dist[0], "observacion": dist[1], "solido": dist[2]},
        }
    else:
        s["finalGrade"] = {"available": False}
    return s


@pytest.fixture
def entorno(monkeypatch):
    guardados = {SEM: LISTA}
    monkeypatch.setattr(store, "save_semester_courses", lambda sid, data: guardados.__setitem__(int(sid), data))
    monkeypatch.setattr(store, "load_semester_courses", lambda sid: guardados.get(int(sid)))
    monkeypatch.setattr(store, "load_all_semester_courses", lambda: dict(guardados))
    monkeypatch.setattr(store, "list_semesters", lambda: [{"id": SEM, "code": "202710", "name": "202710 1ER"}])
    monkeypatch.setattr(roles, "_load_from_db", lambda uid: [dict(r) for r in ROLES_DB.get(str(uid), [])])
    monkeypatch.setattr(course_auth, "_COORDINATOR_VIEWER_IDS", {"9630"})
    monkeypatch.setattr(gc, "_require_token_from_request", lambda r: ("tok", None))

    resumenes = {"101": _resumen(101), "102": _resumen(102), "103": _resumen(103)}

    async def fake_stored(ids):
        return {str(i): resumenes.get(str(i), {"orgUnitId": i, "pending": True}) for i in ids}

    async def fake_summary(src, ou, **kw):
        assert src is None and kw == {"cached_only": True}, "lector/director: solo lo guardado"
        return resumenes.get(str(ou), {"orgUnitId": ou, "pending": True})

    monkeypatch.setattr(gc, "stored_summaries", fake_stored)
    monkeypatch.setattr(gi, "stored_summaries", fake_stored)
    monkeypatch.setattr(gc, "get_course_summary", fake_summary)

    app = FastAPI()
    app.include_router(gc.router)
    app.include_router(gi.router)
    app.include_router(gr.router)
    app.dependency_overrides[gc.get_service] = lambda: None
    tc = TestClient(app)

    def como(sess):
        for mod in (gc, gi, gemelo_admin):
            monkeypatch.setattr(mod, "_session_from_request", lambda r, s=sess: s)

    return tc, como, resumenes


#|---------- Área y categoría ----------|
@pytest.mark.parametrize("nombre,codigo,area", [
    ("202710 1ER PREGRADO / POSGRADO CONTABILIDAD (FIN-05633-S01)", "", "FIN"),
    ("Curso (bnt-100-S01)", "", "BNT"),
    ("Analítica sin paréntesis", "", roles.NO_AREA),
    ("Analítica sin paréntesis", "202710_MKT-0100-S01", "MKT"),
    ("Analítica MAT-200 suelto", None, "MAT"),
    ("", None, roles.NO_AREA),
    (None, None, roles.NO_AREA),
])
def test_area_del_curso(nombre, codigo, area):
    assert roles.course_area(nombre, codigo) == area


@pytest.mark.parametrize("nombre,cat", [
    ("202710 1ER PREGRADO / POSGRADO CONTABILIDAD (FIN-05633-S01)", "PREGRADO"),
    ("202710 MAESTRÍA EN FINANZAS (FIN-1-S01)", "POSGRADO"),
    ("202610 Diplomado en datos", "DIPLOMADO"),
    ("Educación continua: Excel", "EDUCACIÓN CONTINUA"),
    ("202610 Analítica", "ANALÍTICA"),
    ("2026 123", "SIN CATEGORÍA"),
    ("", "SIN CATEGORÍA"),
])
def test_categoria_del_curso(nombre, cat):
    assert roles.course_category(nombre) == cat


def test_alcance_filtra_por_area_y_categoria():
    c101, c102, c103 = CURSOS
    assert not roles.course_in_scope(c101, None)
    assert not roles.course_in_scope(c101, {"areas": [], "categories": []})
    assert roles.course_in_scope(c101, {"areas": ["fin"]})
    assert roles.course_in_scope(c102, {"areas": ["FIN"]})
    assert not roles.course_in_scope(c103, {"areas": ["FIN"]})
    assert roles.course_in_scope(c103, {"categories": ["PREGRADO"]})
    assert not roles.course_in_scope(c102, {"areas": ["FIN"], "categories": ["PREGRADO"]})
    assert roles.normalize_scope(json.dumps({"areas": ["fin", "FIN", " mat "]})) == {
        "areas": ["FIN", "MAT"], "categories": []}


def test_roles_se_cachean_y_se_invalidan(monkeypatch):
    llamadas = []

    def fake(uid):
        llamadas.append(uid)
        return [{"role": roles.ROLE_VICERRECTORIA, "scope": None}]

    monkeypatch.setattr(roles, "_load_from_db", fake)
    assert roles.get_roles_sync("5")[0]["role"] == roles.ROLE_VICERRECTORIA
    roles.get_roles_sync("5")
    assert llamadas == ["5"]
    roles.invalidate("5")
    roles.get_roles_sync("5")
    assert llamadas == ["5", "5"]


def test_lector_por_bd_o_por_env_es_lector(entorno):
    assert course_auth.is_coordinator_viewer_session({"user_id": "9630"})
    assert course_auth.is_coordinator_viewer_session(LECTOR_DB)
    assert course_auth.coordinator_scope(LECTOR_DB) is None
    assert course_auth.is_coordinator_viewer_session(DIRECTOR)
    assert course_auth.coordinator_scope(DIRECTOR) == {"areas": ["FIN"], "categories": ["PREGRADO"]}
    assert not course_auth.is_coordinator_viewer_session(VICE)
    assert not course_auth.is_coordinator_viewer_session(PROFESOR)
    assert course_auth.is_vicerrectoria_only_session(VICE)
    assert not course_auth.is_vicerrectoria_only_session(SUPER)


#|---------- Director de programa ----------|
def test_director_ve_solo_cursos_de_su_alcance(entorno, monkeypatch):
    tc, como, _ = entorno

    async def prohibido(*a, **k):
        raise AssertionError("el director no debe consultar Brightspace")

    monkeypatch.setattr(gc, "_collect_semesters", prohibido)
    monkeypatch.setattr(gc, "fetch_semester_course_offerings", prohibido)
    como(DIRECTOR)
    r = tc.get(f"/coordinator/courses?semesterId={SEM}")
    assert r.status_code == 200
    assert [c["id"] for c in r.json()["items"]] == ["101"]
    assert r.json()["count"] == 1
    r = tc.get(f"/coordinator/overview?semesterId={SEM}")
    assert list(r.json()["summaries"]) == ["101"]


def test_director_no_lee_resumen_fuera_de_alcance(entorno):
    tc, como, _ = entorno
    como(DIRECTOR)
    assert tc.get("/coordinator/course/103/summary").status_code == 403
    assert tc.get("/coordinator/course/102/summary").status_code == 403
    assert tc.get("/coordinator/course/101/summary").status_code == 200
    r = tc.post("/coordinator/summary/batch", json={"orgUnitIds": [101, 103, 999]})
    items = r.json()["items"]
    assert items["101"]["orgUnitId"] == 101
    assert items["103"] == {"error": "forbidden"}
    assert items["999"] == {"error": "forbidden"}


def test_informe_del_director_usa_su_alcance(entorno, monkeypatch):
    tc, como, _ = entorno
    from app.config import settings
    from app.services import ai_reports
    monkeypatch.setattr(settings, "anthropic_api_key", "test")
    capturado = {}

    async def fake_report(semester, courses, summaries, *, scope_key, refresh, user_id):
        capturado.update(scope_key=scope_key, ids=[c["id"] for c in courses], sums=list(summaries), refresh=refresh)
        return {"status": "ready"}

    monkeypatch.setattr(ai_reports, "semester_report", fake_report)
    como(DIRECTOR)
    r = tc.post("/coordinator/report", json={"semesterId": SEM, "refresh": True})
    assert r.status_code == 200
    assert capturado["ids"] == ["101"] and capturado["sums"] == ["101"]
    assert capturado["scope_key"] == f"{SEM}:dir:a=FIN;c=PREGRADO"
    como({"user_id": "9630"})
    tc.post("/coordinator/report", json={"semesterId": SEM, "refresh": True})
    assert capturado["scope_key"] == f"{SEM}:super" and capturado["refresh"] is False


#|---------- Lector: solo ids de listas guardadas ----------|
def test_lector_no_lee_cursos_fuera_de_las_listas_guardadas(entorno):
    tc, como, _ = entorno
    for sess in ({"user_id": "9630"}, LECTOR_DB):
        como(sess)
        assert tc.get("/coordinator/course/999/summary").status_code == 403
        assert tc.get("/coordinator/course/103/summary").status_code == 200
        items = tc.post("/coordinator/summary/batch", json={"orgUnitIds": [102, 999]}).json()["items"]
        assert items["999"] == {"error": "forbidden"}
        assert items["102"]["orgUnitId"] == 102


#|---------- Vicerrectoría ----------|
def test_vicerrectoria_no_entra_al_panel_de_coordinacion(entorno):
    tc, como, _ = entorno
    como(VICE)
    assert tc.get("/coordinator/course/101/summary").status_code == 403
    assert tc.post("/coordinator/summary/batch", json={"orgUnitIds": [101]}).status_code == 403
    assert tc.get(f"/coordinator/overview?semesterId={SEM}").status_code == 403
    assert tc.get(f"/coordinator/courses?semesterId={SEM}").status_code == 403


def test_vicerrectoria_ve_el_tablero_sin_nombres(entorno):
    tc, como, _ = entorno
    como(VICE)
    r = tc.get(f"/institutional/overview?semesterId={SEM}")
    assert r.status_code == 200
    body = r.json()
    assert body["total"]["courses"] == 3
    assert {g["key"] for g in body["byArea"]} == {"FIN", "MAT"}
    assert {g["key"] for g in body["byCategory"]} == {"PREGRADO", "POSGRADO"}
    texto = json.dumps(body, ensure_ascii=False)
    assert "Secret" not in texto and "displayName" not in texto
    assert tc.get("/institutional/semesters").json()["count"] == 1


def test_tablero_institucional_acceso(entorno):
    tc, como, _ = entorno
    como(PROFESOR)
    assert tc.get(f"/institutional/overview?semesterId={SEM}").status_code == 403
    como(LECTOR_DB)
    assert tc.get(f"/institutional/overview?semesterId={SEM}").status_code == 403
    como(SUPER)
    assert tc.get(f"/institutional/overview?semesterId={SEM}").json()["total"]["courses"] == 3
    assert tc.get("/institutional/overview?semesterId=1").status_code == 409
    como(DIRECTOR)
    body = tc.get(f"/institutional/overview?semesterId={SEM}").json()
    assert body["total"]["courses"] == 1
    assert body["scope"] == {"areas": ["FIN"], "categories": ["PREGRADO"]}


#|---------- Matemática del agregado ----------|
def test_agregado_promedio_ponderado_y_porcentajes():
    cursos = CURSOS + [{"id": "104", "name": "Sin datos (FIN-1-S01)"}]
    sums = {
        "101": _resumen(101, students=20, with_grade=10, avg=60.0, dist=(2, 3, 5), alto=2, medio=3,
                        cortes=("publicado", "vencido_sin_reporte"), pending=4, stale=1,
                        generated="2026-12-01T10:00:00+00:00"),
        "102": _resumen(102, students=10, with_grade=30, avg=80.0, dist=(0, 10, 20), alto=0, medio=1,
                        cortes=("publicado", "publicado", "error"), pending=0, stale=0,
                        generated="2026-12-05T10:00:00+00:00"),
        "103": _resumen(103, students=5, final=False, alto=1, medio=0, cortes=(), pending=2, stale=2,
                        generated="2026-11-20T10:00:00+00:00"),
        "104": {"orgUnitId": 104, "pending": True},
    }
    out = institutional.aggregate(cursos, sums)
    t = out["total"]
    assert t["courses"] == 4 and t["coursesWithData"] == 3 and t["pending"] == 1
    assert t["students"] == 35
    assert t["studentsWithGrade"] == 40
    assert t["avgFinalPct"] == 75.0           # (60*10 + 80*30) / 40
    assert t["distribution"] == {"critico": 2, "observacion": 13, "solido": 25}
    assert t["atRisk"] == 7 and t["atRiskPct"] == 20.0
    assert t["cortes"] == {"total": 4, "published": 3, "overdue": 1, "publishedPct": 75.0, "overduePct": 25.0}
    assert t["gradingBacklog"] == {"pending": 6, "stale": 3, "coursesWithPending": 2}
    assert t["withoutFinalGrade"] == 1
    assert t["freshness"] == {"oldest": "2026-11-20T10:00:00+00:00", "newest": "2026-12-05T10:00:00+00:00"}
    fin = next(g for g in out["byArea"] if g["key"] == "FIN")
    assert fin["courses"] == 3 and fin["coursesWithData"] == 2 and fin["avgFinalPct"] == 75.0
    mat = next(g for g in out["byArea"] if g["key"] == "MAT")
    assert mat["avgFinalPct"] is None and mat["atRiskPct"] == 20.0
    assert out["byArea"][0]["key"] == "FIN"   # más cursos primero


def test_agregado_vacio():
    t = institutional.aggregate([], {})["total"]
    assert t["courses"] == 0 and t["avgFinalPct"] is None and t["atRiskPct"] is None
    assert t["cortes"]["publishedPct"] is None


#|---------- API de roles (solo superadmin) ----------|
@pytest.fixture
def roles_mem(monkeypatch):
    filas = {}

    def upsert(uid, role, scope, display_name, granted_by):
        filas[(uid, role)] = {"user_id": uid, "role": role, "scope": scope,
                              "display_name": display_name or "", "granted_by": granted_by}
        return filas[(uid, role)]

    def delete(uid, role):
        return filas.pop((uid, role), None) is not None

    monkeypatch.setattr(roles, "upsert", upsert)
    monkeypatch.setattr(roles, "delete", delete)
    monkeypatch.setattr(roles, "list_all", lambda: list(filas.values()))
    monkeypatch.setattr(gr, "_list_users", lambda: [
        {"user_id": "500", "name": "Dora Directora", "email": "dora@cesa.edu.co", "role": "Instructor"},
        {"user_id": "600", "name": "Víctor Vice", "email": "vv@cesa.edu.co"},
    ])
    return filas


def test_api_de_roles_solo_superadmin(entorno, roles_mem):
    tc, como, _ = entorno
    for sess in (PROFESOR, DIRECTOR, VICE, LECTOR_DB):
        como(sess)
        assert tc.get("/roles").status_code == 403
        assert tc.put("/roles", json={"user_id": "5", "role": "vicerrectoria"}).status_code == 403
        assert tc.delete("/roles/5/vicerrectoria").status_code == 403
        assert tc.get("/roles/areas").status_code == 403
        assert tc.get("/roles/users?q=do").status_code == 403
    assert roles_mem == {}


def test_api_de_roles_crud(entorno, roles_mem):
    tc, como, _ = entorno
    como(SUPER)
    r = tc.put("/roles", json={"user_id": "500", "role": "director_programa", "scope": {}})
    assert r.status_code == 422
    assert tc.put("/roles", json={"user_id": "abc", "role": "vicerrectoria"}).status_code == 422
    assert tc.put("/roles", json={"user_id": "5", "role": "rector"}).status_code == 422
    r = tc.put("/roles", json={"user_id": "500", "role": "director_programa",
                               "scope": {"areas": ["fin"], "categories": ["pregrado"]}, "display_name": "Dora"})
    assert r.status_code == 200
    assert r.json()["item"]["scope"] == {"areas": ["FIN"], "categories": ["PREGRADO"]}
    assert r.json()["item"]["granted_by"] == "1"
    r = tc.put("/roles", json={"user_id": "600", "role": "vicerrectoria", "scope": {"areas": ["X"]}})
    assert r.json()["item"]["scope"] is None
    body = tc.get("/roles").json()
    assert len(body["items"]) == 2
    assert {x["role"] for x in body["roles"]} == set(roles.VALID_ROLES)
    assert tc.delete("/roles/600/vicerrectoria").json() == {"ok": True}
    assert tc.delete("/roles/600/vicerrectoria").status_code == 404
    assert [x["user_id"] for x in tc.get("/roles/users?q=dora").json()["items"]] == ["500"]
    assert tc.get("/roles/users?q=d").json() == {"items": []}
    areas = tc.get("/roles/areas").json()
    assert areas["areas"] == [{"key": "FIN", "courses": 2}, {"key": "MAT", "courses": 1}]
    assert {c["key"] for c in areas["categories"]} == {"PREGRADO", "POSGRADO"}


#|---------- /auth/me ----------|
def test_auth_me_expone_roles(monkeypatch):
    from app.api import auth_routes as ar
    monkeypatch.setattr(roles, "_load_from_db", lambda uid: [dict(r) for r in ROLES_DB.get(str(uid), [])])
    sesiones = {"sid-d": {"user_id": "500", "role": None}, "sid-v": {"user_id": "600", "role": None}}
    monkeypatch.setattr(ar, "get_session", lambda sid: sesiones.get(sid))
    app = FastAPI()
    app.include_router(ar.router)
    tc = TestClient(app)
    d = tc.get("/auth/me", headers={"Authorization": "Bearer sid-d"}).json()
    assert d["coordinator_viewer"] is True
    assert d["roles"] == [{"role": "director_programa", "scope": {"areas": ["FIN"], "categories": ["PREGRADO"]}}]
    v = tc.get("/auth/me", headers={"Authorization": "Bearer sid-v"}).json()
    assert v["coordinator_viewer"] is False
    assert v["roles"] == [{"role": "vicerrectoria", "scope": None}]
