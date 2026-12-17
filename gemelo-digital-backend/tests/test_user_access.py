"""Control de usuarios del administrador: bloqueo y suspensión con fecha."""
from datetime import datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import gemelo_user_access as gua
from app.services import user_access


@pytest.fixture(autouse=True)
def _lista(monkeypatch):
    filas = {}
    monkeypatch.setattr(user_access, "_load", lambda: dict(filas))
    user_access.invalidate()
    yield filas
    user_access.invalidate()


def test_usuario_sin_registro_entra(_lista):
    assert user_access.block_status("100") is None


def test_bloqueado_no_entra(_lista):
    _lista["100"] = {"status": "blocked", "until": None}
    assert user_access.block_status("100")["status"] == "blocked"


def test_suspension_vigente_y_vencida(_lista):
    ahora = datetime.utcnow()
    _lista["100"] = {"status": "suspended", "until": ahora + timedelta(days=2)}
    assert user_access.block_status("100", now=ahora)["status"] == "suspended"
    assert user_access.block_status("100", now=ahora + timedelta(days=3)) is None  # se levanta sola


def test_bd_caida_deja_entrar(monkeypatch):
    def falla():
        raise RuntimeError("bd")

    monkeypatch.setattr(user_access, "_load", falla)
    monkeypatch.setattr(user_access, "_CACHE", {})  # nunca se leyó la lista
    user_access.invalidate()
    assert user_access.block_status("100") is None


@pytest.fixture
def cliente(monkeypatch):
    llamadas = []
    monkeypatch.setattr(gua, "_require_super_admin", lambda request: {"user_id": "5427"})
    monkeypatch.setattr(gua, "_SUPERADMIN_IDS", {"5427", "1"})
    monkeypatch.setattr(gua.user_access, "set_access",
                        lambda uid, status, until, by, display_name=None: llamadas.append((uid, status, until)) or {"user_id": uid, "status": status})
    monkeypatch.setattr(gua.access_log, "record", lambda **kw: None)
    app = FastAPI()
    app.include_router(gua.router)
    return TestClient(app), llamadas


def test_bloquear_y_suspender(cliente):
    c, llamadas = cliente
    assert c.put("/admin/user-access/8325", json={"status": "blocked"}).status_code == 200
    fin = (datetime.utcnow() + timedelta(days=7)).isoformat() + "Z"
    assert c.put("/admin/user-access/8325", json={"status": "suspended", "until": fin}).status_code == 200
    assert llamadas[0] == ("8325", "blocked", None)
    assert llamadas[1][1] == "suspended" and llamadas[1][2] is not None


@pytest.mark.parametrize("uid, body, code", [
    ("5427", {"status": "blocked"}, 409),       # a sí mismo
    ("1", {"status": "blocked"}, 409),          # otro superadmin
    ("abc", {"status": "blocked"}, 422),
    ("8325", {"status": "borrado"}, 422),
    ("8325", {"status": "suspended"}, 422),     # sin fecha
    ("8325", {"status": "suspended", "until": "2020-01-01T00:00:00Z"}, 422),  # fecha pasada
])
def test_validaciones(cliente, uid, body, code):
    c, llamadas = cliente
    assert c.put(f"/admin/user-access/{uid}", json=body).status_code == code
    assert llamadas == []
