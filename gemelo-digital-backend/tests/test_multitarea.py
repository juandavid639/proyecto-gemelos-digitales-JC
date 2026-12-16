"""Fase 3: varias tareas ECS coordinadas por Postgres (sesiones y trabajos de IA)."""
import asyncio
import time

import pytest

from app import state
from app.services import ai_reports, job_lease, session_store_db


SID = "sid-multitarea"


@pytest.fixture(autouse=True)
def _limpia():
    state.SESSION_STORE.pop(SID, None)
    state._CACHED_AT.pop(SID, None)
    ai_reports.clear_jobs()
    yield
    state.SESSION_STORE.pop(SID, None)
    state._CACHED_AT.pop(SID, None)
    ai_reports.clear_jobs()


def _sesion():
    now = time.time()
    return {"access_token": "tok", "refresh_token": "r", "expires_at": now + 3600, "iat": now, "user_id": "1"}


def _en_memoria(viejo=True):
    state.SESSION_STORE[SID] = _sesion()
    state._CACHED_AT[SID] = time.time() - (state.SESSION_REVALIDATE_S + 1 if viejo else 0)


def test_cierre_de_sesion_en_otra_tarea_invalida_la_memoria(monkeypatch):
    _en_memoria()
    monkeypatch.setattr(session_store_db, "fetch_status", lambda sid: (None, session_store_db.FETCH_MISSING))
    assert state.get_session(SID) is None
    assert SID not in state.SESSION_STORE


def test_memoria_reciente_no_consulta_la_bd(monkeypatch):
    _en_memoria(viejo=False)

    def no_llamar(sid):
        raise AssertionError("no debía leer la BD")

    monkeypatch.setattr(session_store_db, "fetch_status", no_llamar)
    assert state.get_session(SID)["access_token"] == "tok"


def test_bd_caida_conserva_la_memoria(monkeypatch):
    _en_memoria()
    monkeypatch.setattr(session_store_db, "fetch_status", lambda sid: (None, session_store_db.FETCH_ERROR))
    assert state.get_session(SID)["access_token"] == "tok"


def test_token_refrescado_en_otra_tarea_se_ve_aqui(monkeypatch):
    _en_memoria()
    nueva = {**_sesion(), "access_token": "tok-nuevo", "refresh_token": "r2"}
    monkeypatch.setattr(session_store_db, "fetch_status", lambda sid: (nueva, session_store_db.FETCH_OK))
    assert state.get_session(SID)["access_token"] == "tok-nuevo"
    assert state.get_refreshable_session(SID, force=True)["refresh_token"] == "r2"


async def test_otra_tarea_generando_no_lanza_otra_generacion(monkeypatch):
    monkeypatch.setattr(job_lease, "claim", lambda kind, key, lease_s=job_lease.LEASE_S: False)
    llamadas = []

    async def generar():
        llamadas.append(1)

    await ai_reports.start_job("semester_report", "45558:super", generar)
    await asyncio.sleep(0)
    assert llamadas == [] and ai_reports._JOBS == {}


async def test_estado_compartido_en_curso_y_error(monkeypatch):
    from datetime import datetime
    monkeypatch.setattr(job_lease, "state", lambda k, s: {"status": "generating", "error": None, "updated_at": datetime.utcnow()})
    assert await ai_reports.job_active("course_weekly", "1") is True
    monkeypatch.setattr(job_lease, "state", lambda k, s: {"status": "error", "error": "sin saldo", "updated_at": datetime.utcnow()})
    assert await ai_reports.job_active("course_weekly", "1") is False
    assert await ai_reports.job_error("course_weekly", "1") == "sin saldo"


async def test_al_terminar_libera_la_reserva(monkeypatch):
    finished = []
    monkeypatch.setattr(job_lease, "claim", lambda kind, key, lease_s=job_lease.LEASE_S: True)
    monkeypatch.setattr(job_lease, "finish", lambda kind, key, error=None: finished.append((kind, key, error)))

    async def falla():
        raise RuntimeError("boom")

    await ai_reports.start_job("course_weekly", "7", falla)
    while ai_reports._JOBS:
        await asyncio.gather(*list(ai_reports._JOBS.values()), return_exceptions=True)
    await asyncio.sleep(0.05)
    assert finished and finished[0][:2] == ("course_weekly", "7") and finished[0][2]
