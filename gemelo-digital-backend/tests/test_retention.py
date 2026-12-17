"""Fase 5: retención diaria de datos (una vez al día entre todas las tareas)."""
from app.services import job_lease, retention


def test_solo_corre_si_obtiene_la_reserva_diaria(monkeypatch):
    corridas = []
    monkeypatch.setattr(retention, "run_retention", lambda: corridas.append(1) or {})
    monkeypatch.setattr(job_lease, "claim", lambda kind, key, lease_s=0: False)
    assert retention.run_if_due() is False and corridas == []
    monkeypatch.setattr(job_lease, "claim", lambda kind, key, lease_s=0: kind == "retention" and lease_s == retention.DAILY_LEASE_S)
    assert retention.run_if_due() is True and corridas == [1]


def test_si_falla_libera_para_reintentar(monkeypatch):
    liberado = []

    def falla():
        raise RuntimeError("bd")

    monkeypatch.setattr(retention, "run_retention", falla)
    monkeypatch.setattr(job_lease, "claim", lambda kind, key, lease_s=0: True)
    monkeypatch.setattr(job_lease, "finish", lambda kind, key, error=None: liberado.append(error))
    assert retention.run_if_due() is True
    assert liberado == ["bd"]  # queda en "error": la próxima revisión puede reclamarla


def test_reglas_solo_tablas_fijas():
    tablas = {t for t, _, _ in retention.RETENTION_RULES}
    assert tablas == {"sync_runs", "sync_errors", "login_events", "bug_reports", "assistant_feedback", "access_log"}
    assert all(d >= 30 for _, _, d in retention.RETENTION_RULES)
