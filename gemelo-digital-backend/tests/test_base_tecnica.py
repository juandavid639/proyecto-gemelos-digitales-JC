"""Base técnica: registro de acceso a datos personales y cuotas diarias."""
import pytest
from fastapi import FastAPI, Depends, Request
from fastapi.testclient import TestClient

from app.services import access_log, quota


@pytest.mark.parametrize("path, esperado", [
    ("/gemelo/course/46555/student/5551", ("ver_estudiante", 46555, 5551)),
    ("/gemelo/course/46555/students", ("ver_listado_estudiantes", 46555, None)),
    ("/brightspace/course/7/grades/student/9/evidence", ("ver_notas_estudiante", 7, 9)),
    ("/brightspace/course/7/dropbox/folder/3/student/9/download", ("descargar_entrega", 7, 9)),
    ("/gemelo/coordinator/summary/batch", ("ver_lote_coordinacion", None, None)),
])
def test_rutas_con_datos_personales_se_registran(path, esperado):
    assert access_log.match(path) == esperado


@pytest.mark.parametrize("path", ["/health", "/gemelo/course/7/grade-scheme", "/auth/me", "/gemelo/course/x/student/1"])
def test_rutas_sin_datos_personales_no_se_registran(path):
    assert access_log.match(path) is None


def _app(monkeypatch, contador):
    def fake_consume(key, kind, limit):
        contador[key] = contador.get(key, 0) + 1
        return contador[key] <= limit

    monkeypatch.setattr(quota, "consume", fake_consume)
    monkeypatch.setitem(quota.DAILY_LIMITS, "ia_curso", 2)
    monkeypatch.setattr(quota, "user_key", lambda request: "u:42")
    app = FastAPI()

    @app.post("/ia")
    async def ia(request: Request, _q: None = Depends(quota.daily_quota("ia_curso"))):
        return {"ok": True}

    return TestClient(app)


def test_cuota_diaria_compartida(monkeypatch):
    contador = {}
    c = _app(monkeypatch, contador)
    assert c.post("/ia").status_code == 200
    assert c.post("/ia").status_code == 200
    r = c.post("/ia")
    assert r.status_code == 429 and "límite diario" in r.json()["detail"]


def test_cuota_sin_bd_permite(monkeypatch):
    # consume() real contra una BD inexistente: se degrada a permitir.
    assert quota.consume("u:1", "ia_curso", 1) is True
