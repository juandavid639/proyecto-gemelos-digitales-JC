"""Fase 6: un estudiante no ve actividades ocultas a través del caché de
grade-items (sincronizado con el token de un profesor)."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import gemelo as g
from app.api.course_auth import require_course_member
from app.db.models import GradeItem


class _Res:
    def __init__(self, rows):
        self.rows = rows

    def scalars(self):
        return self

    def all(self):
        return self.rows


class _FakeDB:
    """El caché tiene una actividad OCULTA en Brightspace."""
    def __init__(self):
        self.n = 0

    def execute(self, _q):
        self.n += 1
        if self.n == 1:
            return _Res([GradeItem(org_unit_id=7, brightspace_grade_object_id=99, name="Parcial sorpresa (oculto)")])
        return _Res([])

    def close(self):
        pass


class _BS:
    async def list_grade_items(self, ou):
        return [{"Id": 1, "Name": "Taller 1"}]  # lo que Brightspace muestra al estudiante

    async def list_dropbox_folders(self, ou):
        return []


class _Svc:
    bs = _BS()


@pytest.fixture
def cliente(monkeypatch):
    monkeypatch.setattr(g, "SessionLocal", _FakeDB)
    app = FastAPI()
    app.include_router(g.router)
    app.dependency_overrides[g.get_service] = lambda: _Svc()
    return app


def _get(app, access):
    app.dependency_overrides[require_course_member] = lambda: access
    return TestClient(app).get("/gemelo/course/7/grade-items").json()


def test_estudiante_recibe_lo_que_brightspace_le_muestra(cliente):
    out = _get(cliente, {"role": "student", "isInstructor": False})
    nombres = [i.get("name") or i.get("title") for i in out["items"]]
    assert out["source"] == "live" and "Taller 1" in str(nombres)
    assert "oculto" not in str(out)


def test_profesor_usa_el_cache(cliente):
    out = _get(cliente, {"role": "instructor", "isInstructor": True})
    assert out["source"] == "cache" and "oculto" in str(out)
