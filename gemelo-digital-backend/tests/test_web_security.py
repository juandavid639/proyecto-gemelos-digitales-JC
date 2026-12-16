"""CORS con orígenes exactos y protección CSRF por origen (app/web_security.py)."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.web_security import CsrfOriginMiddleware, allowed_origins, origin_of

FRONT = "https://gemelo.cesa.edu.co"
API = "https://api.test"


def test_origenes_exactos_sin_comodines():
    got = allowed_origins(f"{FRONT}/", f"{API}/auth/x", " https://extra.test , ")
    assert got == ["https://api.test", "https://extra.test", FRONT]
    assert "http://localhost:5173" not in got
    assert origin_of("javascript:alert(1)") == ""
    assert origin_of(None) == ""


@pytest.fixture
def client():
    app = FastAPI()

    @app.post("/gemelo/admin/announcement")
    def announce():
        return {"ok": True}

    @app.get("/gemelo/x")
    def leer():
        return {"ok": True}

    @app.post("/lti/launch")
    def launch():
        return {"ok": True}

    app.add_middleware(CsrfOriginMiddleware, allowed=[FRONT, API])
    return TestClient(app)


def test_post_con_cookie_desde_otra_web_se_rechaza(client):
    client.cookies.set("gemelo_session_id", "sid-victima")
    r = client.post("/gemelo/admin/announcement", headers={"Origin": "https://evil.test"})
    assert r.status_code == 403


def test_post_con_cookie_sin_origen_se_rechaza(client):
    client.cookies.set("gemelo_session_id", "sid-victima")
    assert client.post("/gemelo/admin/announcement").status_code == 403


def test_post_con_cookie_desde_el_frontend_pasa(client):
    client.cookies.set("gemelo_session_id", "sid")
    assert client.post("/gemelo/admin/announcement", headers={"Origin": FRONT}).status_code == 200
    assert client.post("/gemelo/admin/announcement", headers={"Referer": f"{FRONT}/coordinator"}).status_code == 200


def test_bearer_no_depende_del_origen(client):
    # Otra web no puede poner el header Authorization sin preflight de CORS.
    client.cookies.set("gemelo_session_id", "sid")
    r = client.post("/gemelo/admin/announcement", headers={"Authorization": "Bearer sid", "Origin": "https://evil.test"})
    assert r.status_code == 200


def test_get_y_lti_y_peticiones_sin_cookie_no_se_bloquean(client):
    assert client.post("/gemelo/admin/announcement", headers={"Origin": "https://evil.test"}).status_code == 200
    client.cookies.set("gemelo_session_id", "sid")
    assert client.get("/gemelo/x", headers={"Origin": "https://evil.test"}).status_code == 200
    assert client.post("/lti/launch", headers={"Origin": "https://brightspace.test"}).status_code == 200
