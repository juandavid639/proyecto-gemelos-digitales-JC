"""Textos generados con IA: resumen semanal, informe del semestre y alertas
(borradores y envío solo por el administrador). Sin red ni BD."""
import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.services import ai_reports, ai_store
from app.services import course_assistant as ca
from app.services.assistant_privacy import Pseudonymizer


class _Stream:
    def __init__(self, text):
        self.text = text

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def get_final_message(self):
        return SimpleNamespace(
            stop_reason="end_turn", model="claude-sonnet-5-5",
            content=[SimpleNamespace(type="text", text=self.text)],
            usage=SimpleNamespace(input_tokens=1, cache_read_input_tokens=0, cache_creation_input_tokens=0, output_tokens=2),
        )


class FakeClient:
    def __init__(self, text):
        self.calls = []
        outer = self

        class _M:
            def stream(inner, **params):
                outer.calls.append(params)
                return _Stream(text)

        self.beta = SimpleNamespace(messages=_M())


@pytest.fixture(autouse=True)
def _sin_trabajos():
    ai_reports.clear_jobs()
    yield
    ai_reports.clear_jobs()


async def _esperar_trabajos():
    import asyncio

    while ai_reports._JOBS:
        await asyncio.gather(*list(ai_reports._JOBS.values()), return_exceptions=True)


@pytest.fixture
def store(monkeypatch):
    docs = {}

    def get(kind, key):
        return docs.get((kind, key))

    def save(kind, key, content, **kw):
        doc = {"kind": kind, "scopeKey": key, "content": content, "generatedAt": "2026-12-14T10:00:00+00:00", **kw}
        docs[(kind, key)] = doc
        return doc

    monkeypatch.setattr(ai_store, "get_document", get)
    monkeypatch.setattr(ai_store, "save_document", save)
    return docs


@pytest.fixture
def contexto(monkeypatch):
    pseudo = Pseudonymizer(["Ana Ruiz"])
    data = {"resumenDocente": {"teachers": [{"name": "Prof X", "email": "px@cesa.edu.co"}, {"name": "Sin correo"}]}}
    ctx = ca.CourseContext(text='{"estudiantes":[{"nombre":"E-001"}]}', students=[], pseudo=pseudo, data=data)

    async def build(src, svc, ou, **kw):
        return ctx

    monkeypatch.setattr(ca, "build_course_context", build)
    return ctx


async def test_resumen_semanal_se_genera_en_segundo_plano(store, contexto, monkeypatch):
    client = FakeClient("Prioriza a **E-001** esta semana.")
    monkeypatch.setattr(ca, "get_client", lambda: client)
    first = await ai_reports.weekly_summary(None, None, 7)
    assert first["status"] == "generating" and "content" not in first
    # Una segunda consulta mientras genera no lanza otro trabajo
    assert (await ai_reports.weekly_summary(None, None, 7))["status"] == "generating"
    await _esperar_trabajos()
    assert len(client.calls) == 1
    assert client.calls[0]["tool_choice"] == {"type": "none"} and client.calls[0]["tools"]
    monkeypatch.setattr(ai_store, "is_fresh", lambda d, ttl: d is not None)
    ready = await ai_reports.weekly_summary(None, None, 7)
    assert ready["status"] == "ready" and ready["content"] == "Prioriza a **Ana Ruiz** esta semana."
    assert len(client.calls) == 1


async def test_regenerar_resumen_devuelve_el_anterior_mientras_genera(store, contexto, monkeypatch):
    store[("course_weekly", "7")] = {"content": "viejo", "generatedAt": "2026-12-13T10:00:00+00:00"}
    monkeypatch.setattr(ai_store, "is_fresh", lambda d, ttl: True)
    monkeypatch.setattr(ca, "get_client", lambda: FakeClient("nuevo"))
    out = await ai_reports.weekly_summary(None, None, 7, refresh=True)
    assert out["status"] == "generating" and out["content"] == "viejo"
    # Las consultas siguientes (sin refresh) siguen esperando aunque el anterior esté vigente
    again = await ai_reports.weekly_summary(None, None, 7)
    assert again["status"] == "generating"
    await _esperar_trabajos()
    assert store[("course_weekly", "7")]["content"] == "nuevo"


async def test_fallo_del_trabajo_se_informa(store, contexto, monkeypatch):
    class Boom:
        def __init__(self):
            self.beta = type("B", (), {"messages": type("M", (), {"stream": lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x"))})()})()

    monkeypatch.setattr(ca, "get_client", lambda: Boom())
    await ai_reports.weekly_summary(None, None, 7)
    await _esperar_trabajos()
    out = await ai_reports.weekly_summary(None, None, 7)
    assert out["status"] == "error" and out["message"]


def test_fila_de_curso_para_el_informe_sin_nombres_de_estudiantes():
    summary = {
        "teachers": [{"name": "Prof X", "lastAccess": "2026-12-01", "email": "px@cesa.edu.co"}],
        "risk": {"studentsCount": 30, "avgCurrentPerformancePct": 72.5, "studentsAtRisk": [{"name": "Ana"}, {"name": "Luis"}]},
        "gradeReporting": {"usesCortes": True, "cortes": [{"period": 1, "status": "vencido_sin_reporte", "pct": 20}]},
        "content": {"error": "403"},
        "gradingBacklog": {"pending": 4, "oldestPendingDays": 9},
    }
    row = ai_reports.course_row({"name": "Finanzas", "code": "FIN"}, summary)
    assert row["enRiesgo"] == 2 and row["temasPublicados"] is None
    assert row["notaFinalCalculada"] is None
    summary["finalGrade"] = {"available": True, "avgPct": 71.0, "studentsWithGrade": 28, "studentsTotal": 30,
                             "distribution": {"critico": 1, "observacion": 5, "solido": 22}, "released": 0}
    final = ai_reports.course_row({"name": "Finanzas"}, summary)["notaFinalCalculada"]
    assert final["promedioPct"] == 71.0 and final["estudiantesConNota"] == 28 and final["publicadas"] == 0
    assert row["cortes"] == [{"corte": 1, "estado": "vencido_sin_reporte", "pctConNota": 20}]
    text = json.dumps(row, ensure_ascii=False)
    assert "Ana" not in text and "px@cesa.edu.co" not in text


async def test_informe_sin_datos_guardados(store):
    out = await ai_reports.semester_report({"id": 1}, [{"id": "5"}], {"5": {"pending": True}}, scope_key="1:u")
    assert out["error"] == "sin_datos" and out["pendingCourses"] == 1
    assert ai_reports._JOBS == {}


async def test_informe_del_semestre_en_segundo_plano_y_sin_cache(store, monkeypatch):
    client = FakeClient("## Panorama general\nTodo bien.")
    monkeypatch.setattr(ca, "get_client", lambda: client)
    summaries = {"5": {"risk": {"studentsCount": 10}}, "6": {"pending": True}}
    courses = [{"id": "5", "name": "A"}, {"id": "6"}]
    out = await ai_reports.semester_report({"id": 1, "code": "202620"}, courses, summaries, scope_key="1:u")
    assert out["status"] == "generating" and out["pendingCourses"] == 1
    await _esperar_trabajos()
    sent = client.calls[0]
    assert "<datos_del_semestre>" in sent["system"][1]["text"] and "cache_control" not in sent["system"][1]
    assert "tools" not in sent and sent["output_config"]["effort"] == "medium"
    monkeypatch.setattr(ai_store, "is_fresh", lambda d, ttl: d is not None)
    ready = await ai_reports.semester_report({"id": 1}, courses, summaries, scope_key="1:u")
    assert ready["status"] == "ready" and ready["content"].startswith("## Panorama")
    assert ready["nextAvailableAt"].startswith("2026-12-21")


async def test_informe_limitado_a_uno_por_semana(store, monkeypatch):
    store[("semester_report", "1:u")] = {"content": "informe", "generatedAt": "2026-12-14T10:00:00+00:00"}
    monkeypatch.setattr(ai_store, "is_fresh", lambda d, ttl: ttl == ai_reports.REPORT_TTL_S)
    client = FakeClient("otro")
    monkeypatch.setattr(ca, "get_client", lambda: client)
    out = await ai_reports.semester_report({"id": 1}, [{"id": "5"}], {"5": {"risk": {}}}, scope_key="1:u", refresh=True)
    assert out["status"] == "ready" and out["content"] == "informe" and out["limited"] is True
    assert client.calls == [] and ai_reports._JOBS == {}
    assert ai_reports.REPORT_TTL_S == 7 * 24 * 3600


async def test_borrador_de_alerta(store, contexto, monkeypatch):
    client = FakeClient(json.dumps({"asunto": "Alerta: E-001", "cuerpo": "- E-001 tiene 40%"}))
    monkeypatch.setattr(ca, "get_client", lambda: client)
    draft = await ai_reports.alert_draft(None, None, {"id": "7", "name": "Finanzas"})
    assert draft["subject"] == "Alerta: Ana Ruiz" and draft["body"] == "- Ana Ruiz tiene 40%"
    assert draft["recipients"] == ["px@cesa.edu.co"] and draft["skip"] is False
    assert client.calls[0]["output_config"]["format"]["type"] == "json_schema"
    assert ("alert_draft", "7") in store


async def test_borrador_sin_pendientes_se_marca_para_omitir(store, contexto, monkeypatch):
    monkeypatch.setattr(ca, "get_client", lambda: FakeClient(json.dumps({"asunto": "", "cuerpo": ""})))
    draft = await ai_reports.alert_draft(None, None, {"id": "7", "name": "Finanzas"})
    assert draft["skip"] is True


# ── Endpoints de administración ──────────────────────────────────────────────
@pytest.fixture
def admin_api(monkeypatch):
    from app.api import gemelo_ai_admin as gaa
    from app.api.gemelo_shared import get_service

    app = FastAPI()
    app.include_router(gaa.router)
    app.dependency_overrides[get_service] = lambda: SimpleNamespace()
    state = {"admin": True, "sent": []}

    def require(request):
        if not state["admin"]:
            from fastapi import HTTPException
            raise HTTPException(status_code=403, detail="no")
        return {"user_id": "1"}

    monkeypatch.setattr(gaa, "_require_super_admin", require)
    monkeypatch.setattr(gaa, "smtp_configured", lambda: True)
    monkeypatch.setattr(gaa, "send_email", lambda to, subject, body, html: state["sent"].append((to, subject)) or {"ok": True})
    monkeypatch.setattr(gaa, "settings", SimpleNamespace(anthropic_api_key="k"))
    return SimpleNamespace(client=TestClient(app), gaa=gaa, state=state)


def test_alertas_solo_administrador(admin_api):
    admin_api.state["admin"] = False
    assert admin_api.client.post("/admin/alerts/preview", json={"semesterId": 1}).status_code == 403
    assert admin_api.client.post("/admin/alerts/send", json={"drafts": [
        {"orgUnitId": 7, "subject": "s", "body": "b", "recipients": ["p@x.co"]}]}).status_code == 403
    assert admin_api.state["sent"] == []


def test_preview_no_envia_y_prioriza_cursos_con_alertas(admin_api, monkeypatch):
    from app.services import ai_reports

    async def courses(request, semesterId):
        return {"semester": {"id": 1}, "items": [{"id": "5", "name": "A"}, {"id": "6", "name": "B"}, {"id": "7", "name": "C"}]}

    async def stored(ids):
        return {
            "5": {"risk": {"studentsAtRisk": []}},                                               # sin alertas
            "6": {"risk": {"studentsAtRisk": [{}]}, "gradeReporting": {"cortes": [{"status": "vencido_sin_reporte"}]}},
            "7": {"pending": True},
        }

    seen = {}

    async def drafts(src, svc, selected, user_id=None):
        seen["ids"] = [c["id"] for c in selected]
        return [{"orgUnitId": 6, "subject": "s"}]

    monkeypatch.setattr(admin_api.gaa, "_semester_courses_for", courses)
    monkeypatch.setattr(admin_api.gaa, "stored_summaries", stored)
    monkeypatch.setattr(admin_api.gaa, "_source_for", lambda r, s: None)
    monkeypatch.setattr(ai_reports, "alert_drafts", drafts)
    r = admin_api.client.post("/admin/alerts/preview", json={"semesterId": 1})
    assert r.status_code == 200
    assert seen["ids"] == ["6"] and r.json()["coursesWithoutData"] == 1
    assert admin_api.state["sent"] == []


def test_envio_solo_de_borradores_confirmados(admin_api):
    r = admin_api.client.post("/admin/alerts/send", json={"drafts": [
        {"orgUnitId": 7, "subject": "Alerta", "body": "Hola", "recipients": ["p@x.co"]}]})
    assert r.status_code == 200 and r.json()["sent"] == 1
    assert admin_api.state["sent"] == [(["p@x.co"], "Alerta")]


def test_puntaje_de_atencion():
    from app.api.gemelo_ai_admin import attention_score

    assert attention_score({}) == 0
    assert attention_score({"risk": {"studentsAtRisk": [1, 2]}, "gradingBacklog": {"pending": 50}}) == 26


def _fila(nombre, **kw):
    base = {"curso": nombre, "profesores": [{"nombre": "Prof", "ultimoAcceso": None}], "estudiantes": 20,
            "desempenoPromedioPct": 75.0, "enRiesgo": 1, "cortes": [{"corte": 1, "estado": "publicado"}],
            "entregasSinCalificar": 0, "diasEntregaMasAntigua": None,
            "notaFinalCalculada": {"promedioPct": 78.0, "estudiantesConNota": 20, "estudiantes": 20,
                                   "distribucion": {"critico": 0, "observacion": 2, "solido": 18}, "publicadas": 0}}
    base.update(kw)
    return base


def test_contexto_del_informe_compacto_y_priorizado():
    filas = [_fila(f"Bien {i}") for i in range(200)]
    filas.append(_fila("Vencido", cortes=[{"corte": 2, "estado": "vencido_sin_reporte"}]))
    filas.append(_fila("Atrasado", diasEntregaMasAntigua=30, entregasSinCalificar=12))
    texto = ai_reports.semester_context({"code": "202620", "name": "2DO"}, filas, pending=3)
    # Cifras globales calculadas sobre los 202 cursos, aunque no vayan todos.
    assert '"cursosAnalizados":202' in texto and '"cursosSinDatosGuardados":3' in texto
    assert '"vencidosSinReporte":1' in texto
    atencion = texto.split("<cursos_que_necesitan_atencion")[1].split("</cursos_que_necesitan_atencion>")[0]
    assert "Vencido" in atencion and "2:VENC" in atencion and "Atrasado" in atencion
    destacados = texto.split("<cursos_destacados")[1]
    assert destacados.count("Bien ") == ai_reports.REPORT_TOP_GOOD
    # Mucho más chico que el JSON completo que se enviaba antes.
    viejo = json.dumps({"cursos": filas}, ensure_ascii=False, separators=(",", ":"))
    assert len(texto) < len(viejo) / 8
