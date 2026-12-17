"""Fixtures compartidas de la suite."""
import pytest


@pytest.fixture(autouse=True)
def _sin_postgres_para_sesiones(request, monkeypatch):
    """Los tests no deben escribir sesiones en la BD real del .env: se
    desactiva el respaldo en Postgres salvo en los tests que lo prueban
    explícitamente (marcados con @pytest.mark.session_db)."""
    if request.node.get_closest_marker("session_db"):
        return
    from app.services import session_store_db
    monkeypatch.setattr(session_store_db, "_submit", lambda *a, **k: None)
    monkeypatch.setattr(session_store_db, "fetch", lambda sid, **kw: None)


@pytest.fixture(autouse=True)
def _sin_postgres_para_resumenes(monkeypatch):
    """El resumen del coordinador nunca lee ni escribe la tabla real
    coordinator_course_summaries en los tests; las cachés empiezan vacías."""
    from app.services import coordinator_summary as cs
    from app.api import gemelo_coordinator as gc

    async def _vacio(ids):
        return {}

    async def _noop(*a, **k):
        return None

    monkeypatch.setattr(cs, "_store_load_many", _vacio)
    monkeypatch.setattr(cs, "_store_save", _noop)
    cs.clear_summary_cache()
    gc.clear_courses_cache()
    yield
    cs.clear_summary_cache()
    gc.clear_courses_cache()


@pytest.fixture(autouse=True)
def _roles_sin_postgres(monkeypatch):
    """Los roles institucionales (user_roles) nunca se leen de la BD real:
    por defecto nadie tiene roles; los tests que los necesitan parchean
    roles._load_from_db. La caché empieza vacía."""
    from app.services import roles
    monkeypatch.setattr(roles, "_load_from_db", lambda uid: [])
    roles.clear_cache()
    yield
    roles.clear_cache()


@pytest.fixture(autouse=True)
def _caches_gemelo_limpias():
    """Los cachés en memoria de GemeloService (índices de RA, datos por
    curso, memo de notas por estudiante) empiezan vacíos en cada test: los
    fakes de distintos tests reutilizan los mismos orgUnitId/userId."""
    from app.services.gemelo import caches
    caches.clear_all_caches()
    yield
    caches.clear_all_caches()
