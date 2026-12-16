"""Tests del resumen de actividad docente (vista de coordinador).

Todo con fakes: ni red ni base de datos.
"""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app.services import coordinator_summary as cs

NOW = datetime(2026, 10, 6, 12, 0, tzinfo=timezone.utc)


# ── Clasificación de estado de corte ─────────────────────────────────────────
class TestCorteStatus:
    def test_publicado_con_90_por_ciento(self):
        assert cs.classify_corte_status(90.0, None, NOW) == "publicado"
        assert cs.classify_corte_status(100.0, NOW - timedelta(days=3), NOW) == "publicado"

    def test_pendiente_sin_notas(self):
        assert cs.classify_corte_status(0.0, None, NOW) == "pendiente"
        assert cs.classify_corte_status(None, NOW + timedelta(days=5), NOW) == "pendiente"

    def test_parcial(self):
        assert cs.classify_corte_status(45.0, None, NOW) == "parcial"
        assert cs.classify_corte_status(89.9, NOW + timedelta(days=1), NOW) == "parcial"

    def test_vencido_sin_reporte(self):
        past = NOW - timedelta(days=2)
        assert cs.classify_corte_status(50.0, past, NOW) == "vencido_sin_reporte"
        assert cs.classify_corte_status(0.0, past, NOW) == "vencido_sin_reporte"

    def test_fecha_sin_zona_se_trata_como_utc(self):
        naive_past = datetime(2026, 10, 1, 0, 0)
        assert cs.classify_corte_status(10.0, naive_past, NOW) == "vencido_sin_reporte"


class TestGradeValues:
    def test_has_grade_value(self):
        assert cs.has_grade_value({"GradeValue": {"PointsNumerator": 0}})
        assert cs.has_grade_value({"GradeValue": {"DisplayedGrade": "4.5"}})
        assert not cs.has_grade_value({"GradeValue": None})
        assert not cs.has_grade_value({"GradeValue": {"DisplayedGrade": " - "}})
        assert cs.has_grade_value({"PointsNumerator": 3})  # GradeValue plano

    def test_summarize_corte_solo_cuenta_estudiantes(self):
        rows = [
            {"User": {"Identifier": "1"}, "GradeValue": {"PointsNumerator": 4}},
            {"User": {"Identifier": "2"}, "GradeValue": None},
            {"User": {"Identifier": "99"}, "GradeValue": {"PointsNumerator": 5}},  # profesor
        ]
        out = cs.summarize_corte(1, {"Id": 10, "Name": "Corte 1"}, rows, {1, 2}, None, NOW)
        assert out["studentsTotal"] == 2
        assert out["studentsWithGrade"] == 1
        assert out["pct"] == 50.0
        assert out["status"] == "parcial"
        assert out["itemId"] == 10 and out["period"] == 1

    def test_pick_corte_items_prefiere_visible(self):
        items = [
            {"Id": 1, "Name": "Corte 1", "IsHidden": True},
            {"Id": 2, "Name": "Corte 1 (30%)", "IsHidden": False},
            {"Id": 3, "Name": "Taller 1"},
            {"Id": 4, "Name": "Segundo corte"},
        ]
        picked = cs.pick_corte_items(items)
        assert picked[1]["Id"] == 2
        assert picked[2]["Id"] == 4
        assert 3 not in picked

    # Nombres reales de 38 cursos de 202620
    def test_etiquetas_de_corte_reales(self):
        cortes = {
            "Corte 1": 1, "PRIMER CORTE": 1, "Primer corte ": 1, "CORTE UNO": 1, "Nota Cierre Primer Corte": 1,
            "corte1": 1, "Corte I": 1, "Corte Único": 1, "Corte 1 (30%)": 1, "SEGUNDO CORTE": 2, "2DO CORTE": 2,
            "Corte II": 2, "Tercer corte": 3, "Total Corte 1": 1, "Total Corte 3": 3, "DEFINITIVA CORTE 1": 1, "FIRST TERM": 1, "SECOND TERM": 2, "THIRD TERM": 3, "Corte III": 3, "Corte 3 - 0.35 (Final)": 3,
        }
        for name, period in cortes.items():
            assert cs.corte_label_period(name) == period, name
        actividades = [
            "Corte 2 - Quiz 4", "Corte 3 - Q6", "Taller primer corte", "Parcial primer corte", "Caso corte 3",
            "Clase Corte 3", "Trabajo en clase (C1)", "C1 - Presentación herramientas", "1 parcial 1 corte",
            "Taller Práctico 2do Corte", "EXAMEN DEL PRIMER CORTE", "Trabajos Corte 1", "Quiz Corte 1",
            "NOTA DEFINITIVA", "Notas finales", "Parcial 1", "ENTREGA INDICADORES SEGUNDO CORTE",
        ]
        for name in actividades:
            assert cs.corte_label_period(name) is None, name

    def test_categorias_de_corte_tienen_prioridad(self):
        cats = [{"Id": 10, "Name": "Corte 1", "Weight": 30}, {"Id": 11, "Name": "Trabajos Corte 2"}, {"Id": 12, "Name": "Corte 2"}]
        items = [{"Id": 1, "Name": "Corte 1", "GradeType": "Formula"}, {"Id": 2, "Name": "Quiz 1", "CategoryId": 10}]
        picked = cs.pick_corte_items(items, cats)
        assert picked[1]["Id"] == 10 and picked[1]["_kind"] == "category"
        assert picked[2]["Id"] == 12 and 3 not in picked

    def test_item_total_prefiere_formula_visible(self):
        items = [
            {"Id": 1, "Name": "Corte 2 - Quiz 4"},
            {"Id": 2, "Name": "Corte 2", "GradeType": "Numeric"},
            {"Id": 3, "Name": "Corte 2", "GradeType": "Formula"},
        ]
        picked = cs.pick_corte_items(items)
        assert picked[2]["Id"] == 3 and picked[2]["_kind"] == "item"

    def test_actividades_de_una_categoria_sin_bonos_ni_ocultas(self):
        items = [
            {"Id": 1, "Name": "Quiz 1", "CategoryId": 10},
            {"Id": 2, "Name": "Bono 1", "CategoryId": 10},
            {"Id": 3, "Name": "Taller", "CategoryId": 10, "IsHidden": True},
            {"Id": 4, "Name": "Otro", "CategoryId": 11},
        ]
        assert [i["Id"] for i in cs.corte_children({"Id": 10}, items)] == [1]

    def test_student_ids_filtra_roles(self):
        cl = [
            {"Identifier": "1", "ClasslistRoleDisplayName": "Estudiante"},
            {"Identifier": "2", "ClasslistRoleDisplayName": "Instructor"},
        ]
        assert cs.student_ids_from_classlist(cl) == {1}
        # Sin campo de rol: todos cuentan como estudiantes
        assert cs.student_ids_from_classlist([{"Identifier": "5"}, {"Identifier": "6"}]) == {5, 6}


# ── Contenido ────────────────────────────────────────────────────────────────
class TestContent:
    def test_count_content_toc(self):
        toc = {"Modules": [
            {"Title": "M1", "LastModifiedDate": "2026-09-01T00:00:00Z", "Topics": [
                {"TypeIdentifier": "File", "Url": "/content/a.pdf"},
                {"TypeIdentifier": "Link", "Url": "https://youtube.com/x"},
                {"TypeIdentifier": "Link", "ActivityType": 7, "Url": "/d2l/le/lti/1"},
                {"TypeIdentifier": "Link", "ActivityType": 4, "Url": "/d2l/lms/quizzing/1"},
                {"TypeIdentifier": "File", "IsHidden": True,
                 "LastModifiedDate": "2026-09-20T10:00:00Z"},
            ], "Modules": [
                {"Title": "M1.1", "Topics": [{"ActivityType": 1}]},
            ]},
            {"Title": "Oculto", "IsHidden": True, "Topics": [{"TypeIdentifier": "File"}]},
        ]}
        out = cs.count_content_toc(toc)
        assert out["modules"] == 2
        assert out["hiddenModules"] == 1
        assert out["topics"] == 5
        assert out["hiddenTopics"] == 2
        assert out["topicsByType"] == {"file": 2, "link": 1, "lti": 1, "other": 1}
        assert out["lastModified"] == "2026-09-20T10:00:00Z"

    def test_toc_vacio(self):
        out = cs.count_content_toc({})
        assert out["modules"] == 0 and out["topics"] == 0 and out["lastModified"] is None


# ── Backlog de calificación ──────────────────────────────────────────────────
class TestBacklog:
    def test_antiguedad_del_mas_antiguo(self):
        status = {"items": [
            {"ok": True, "pendingGrading": [
                {"id": "1", "submittedAt": "2026-09-26T12:00:00Z"},
                {"id": "2", "submittedAt": "2026-10-04T12:00:00Z"},
            ]},
            {"ok": True, "pendingGrading": []},
            {"ok": False, "pendingGrading": [{"id": "3", "submittedAt": "2020-01-01T00:00:00Z"}]},
            {"ok": True, "pendingGrading": [{"id": "4"}]},
        ], "partial": True}
        out = cs.grading_backlog_from_status(status, NOW)
        assert out["pending"] == 3
        assert out["foldersWithPending"] == 2
        assert out["oldestPendingDays"] == 10
        assert out["partial"] is True

    def test_sin_pendientes(self):
        out = cs.grading_backlog_from_status({"items": []}, NOW)
        assert out["pending"] == 0 and out["oldestPendingDays"] is None


# ── Profesores ───────────────────────────────────────────────────────────────
def test_teachers_con_ultimo_acceso():
    instructors = [{"Identifier": "7", "DisplayName": "Ana Pérez", "RoleName": "Instructor"}]
    classlist = [{"Identifier": "7", "Email": "ana@cesa.edu.co", "LastAccessed": "2026-10-05T08:00:00Z"}]
    out = cs.teachers_from(instructors, classlist)
    assert out == [{
        "userId": 7, "name": "Ana Pérez", "email": "ana@cesa.edu.co",
        "roleName": "Instructor", "lastAccess": "2026-10-05T08:00:00Z",
    }]


def test_teachers_fallback_al_classlist():
    classlist = [
        {"Identifier": "7", "DisplayName": "Ana", "ClasslistRoleDisplayName": "Profesor"},
        {"Identifier": "8", "DisplayName": "Beto", "ClasslistRoleDisplayName": "Estudiante"},
    ]
    out = cs.teachers_from([], classlist)
    assert [t["userId"] for t in out] == [7]
    assert out[0]["lastAccess"] is None


# ── Agregación completa con un source falso ──────────────────────────────────
class FakeSource:
    def __init__(self, fail=()):
        self.fail = set(fail)
        self.calls = {}

    def _hit(self, name):
        self.calls[name] = self.calls.get(name, 0) + 1
        if name in self.fail:
            raise RuntimeError(f"Brightspace error 403 en /{name}")

    async def instructors(self, ou):
        self._hit("instructors")
        return [{"Identifier": "100", "DisplayName": "Prof X", "RoleName": "Instructor"}]

    async def classlist(self, ou):
        self._hit("classlist")
        return [
            {"Identifier": "100", "ClasslistRoleDisplayName": "Instructor", "LastAccessed": "2026-10-01T00:00:00Z"},
            {"Identifier": "1", "ClasslistRoleDisplayName": "Estudiante"},
            {"Identifier": "2", "ClasslistRoleDisplayName": "Estudiante"},
        ]

    async def grade_items(self, ou):
        self._hit("grade_items")
        return [
            {"Id": 11, "Name": "Corte 1"},
            {"Id": 12, "Name": "Corte 2", "AssociatedTool": {"ToolId": 2000, "ToolItemId": 5}},
            {"Id": 13, "Name": "Quiz 1"},
        ]

    async def grade_values_for_item(self, ou, item_id):
        self._hit("values")
        if item_id == 11:
            return [{"User": {"Identifier": "1"}, "GradeValue": {"PointsNumerator": 4}},
                    {"User": {"Identifier": "2"}, "GradeValue": {"PointsNumerator": 3}}]
        return []

    async def content_toc(self, ou):
        self._hit("content")
        return {"Modules": [{"Topics": [{"TypeIdentifier": "File"}]}]}

    async def dropbox_folders(self, ou):
        self._hit("folders")
        return [{"Id": 5, "Name": "Entrega", "DueDate": "2026-10-01T00:00:00Z"},
                {"Id": 6, "Name": "Oculta", "IsHidden": True}]

    async def quizzes(self, ou):
        self._hit("quizzes")
        return [{"QuizId": 1}, {"QuizId": 2}]

    async def discussion_forums(self, ou):
        self._hit("forums")
        return [{"ForumId": 1}]

    async def final_grade_values(self, ou):
        self._hit("final")
        return [
            {"User": {"Identifier": "1"}, "GradeValue": {"PointsNumerator": 8, "PointsDenominator": 10, "ReleasedDate": "2026-10-01T00:00:00Z", "GradeObjectName": "Calificación final calculada"}},
            {"User": {"Identifier": "2"}, "GradeValue": {"PointsNumerator": 4, "PointsDenominator": 10}},
            {"User": {"Identifier": "100"}, "GradeValue": {"PointsNumerator": 10, "PointsDenominator": 10}},  # profesor
        ]

    async def grading_status(self, ou):
        self._hit("grading")
        return {"items": [{"ok": True, "pendingGrading": [{"id": "1", "submittedAt": "2026-09-28T12:00:00Z"}]}]}

    async def overview(self, ou):
        self._hit("overview")
        return {
            "studentsCount": 2,
            "courseGradebook": {"avgCurrentPerformancePct": 71.5, "avgCoveragePct": 60.0},
            "globalRiskDistribution": {"alto": 1, "medio": 0, "bajo": 1, "pending": 0},
            "studentsAtRisk": [{"userId": 2, "displayName": "Beto", "risk": "alto",
                                "currentPerformancePct": 30.0, "coveragePct": 40}],
        }


class TestBuildSummary:
    async def test_resumen_completo(self):
        src = FakeSource()
        out = await cs.build_course_summary(src, 555, now=NOW)
        assert out["orgUnitId"] == 555
        assert out["generatedAt"]
        assert out["teachers"][0]["lastAccess"] == "2026-10-01T00:00:00Z"

        gr = out["gradeReporting"]
        assert gr["usesCortes"] is True
        assert gr["gradeItemsTotal"] == 3
        assert gr["missingCortes"] == [3]
        c1, c2 = gr["cortes"]
        assert (c1["period"], c1["pct"], c1["status"]) == (1, 100.0, "publicado")
        # Corte 2 ligado a la carpeta 5 que venció el 1-oct sin notas
        assert c2["dueDate"] == "2026-10-01T00:00:00Z"
        assert c2["status"] == "vencido_sin_reporte"

        assert out["content"]["topics"] == 1
        assert out["activities"]["assignments"] == 1
        assert out["activities"]["quizzes"] == 2
        assert out["activities"]["discussions"] == 1
        assert out["gradingBacklog"]["pending"] == 1
        assert out["gradingBacklog"]["oldestPendingDays"] == 8
        assert out["risk"]["studentsCount"] == 2
        # Con calificación final, el riesgo sale de ella (40 %), no del promedio (30 %).
        assert out["risk"]["basis"] == "notaFinal"
        assert out["risk"]["studentsAtRisk"] == [
            {"userId": 2, "displayName": "Beto", "risk": "alto", "currentPerformancePct": 40.0}
        ]
        # Lecturas compartidas: una sola vez por resumen
        assert src.calls["classlist"] == 1
        assert src.calls["folders"] == 1

    async def test_curso_sin_cortes(self):
        class NoCortes(FakeSource):
            async def grade_items(self, ou):
                return [{"Id": 1, "Name": "Taller"}]
        out = await cs.build_course_summary(NoCortes(), 1, now=NOW)
        assert out["gradeReporting"]["usesCortes"] is False
        assert out["gradeReporting"]["cortes"] == []
        assert out["gradeReporting"]["missingCortes"] == []

    async def test_fallo_parcial_aislado(self):
        src = FakeSource(fail={"content", "grading", "overview"})
        out = await cs.build_course_summary(src, 1, now=NOW)
        assert "error" in out["content"] and "403" in out["content"]["error"]
        assert "error" in out["gradingBacklog"]
        assert "error" in out["risk"]
        # El resto sigue disponible
        assert out["gradeReporting"]["usesCortes"] is True
        assert isinstance(out["teachers"], list)
        assert out["activities"]["quizzes"] == 2

    async def test_fallo_del_valor_de_un_corte_no_tumba_la_seccion(self):
        class OneFails(FakeSource):
            async def grade_values_for_item(self, ou, item_id):
                if item_id == 12:
                    raise RuntimeError("boom")
                return await super().grade_values_for_item(ou, item_id)
        out = await cs.build_course_summary(OneFails(), 1, now=NOW)
        cortes = out["gradeReporting"]["cortes"]
        assert cortes[0]["status"] == "publicado"
        assert cortes[1]["status"] == "error" and "error" in cortes[1]

    async def test_corte_de_formula_usa_valores_por_estudiante(self):
        """La ruta por ítem responde 400 con ítems de tipo Fórmula (verificado en
        cesa); entonces se leen los valores de cada estudiante una sola vez."""
        class Formula(FakeSource):
            async def grade_values_for_item(self, ou, item_id):
                raise RuntimeError("Brightspace error 400 en /grades/x/values/: Bad Request")

            async def grade_values_for_user(self, ou, user_id):
                self._hit("user_values")
                if user_id == 1:
                    return [{"GradeObjectIdentifier": "11", "PointsNumerator": 4},
                            {"GradeObjectIdentifier": "12", "PointsNumerator": 2}]
                return [{"GradeObjectIdentifier": "11", "PointsNumerator": 3}]
        src = Formula()
        out = await cs.build_course_summary(src, 1, now=NOW)
        cortes = {c["period"]: c for c in out["gradeReporting"]["cortes"]}
        assert cortes[1]["studentsWithGrade"] == 2 and cortes[1]["status"] == "publicado"
        assert cortes[2]["studentsWithGrade"] == 1 and cortes[2]["pct"] == 50.0
        # Una lectura por estudiante, compartida entre los dos cortes.
        assert src.calls["user_values"] == 2

    async def test_corte_de_formula_sin_lecturas_es_error_no_pendiente(self):
        class TodoFalla(FakeSource):
            async def grade_values_for_item(self, ou, item_id):
                raise RuntimeError("Brightspace error 400 en x")

            async def grade_values_for_user(self, ou, user_id):
                raise RuntimeError("Brightspace error 403 en y")
        out = await cs.build_course_summary(TodoFalla(), 1, now=NOW)
        assert all(c["status"] == "error" for c in out["gradeReporting"]["cortes"])

    async def test_cortes_por_categoria_miden_el_avance_de_sus_actividades(self):
        class PorCategoria(FakeSource):
            async def grade_items(self, ou):
                self._hit("grade_items")
                return [
                    {"Id": 21, "Name": "Quiz 1", "CategoryId": 10},
                    {"Id": 22, "Name": "Taller 1", "CategoryId": 10},
                    {"Id": 23, "Name": "Quiz 2", "CategoryId": 11},
                ]

            async def grade_categories(self, ou):
                return [{"Id": 10, "Name": "Corte 1", "Weight": 30}, {"Id": 11, "Name": "Segundo corte", "Weight": 35}]

            async def grade_values_for_item(self, ou, item_id):
                self._hit("values")
                both = [{"User": {"Identifier": "1"}, "GradeValue": {"PointsNumerator": 4}},
                        {"User": {"Identifier": "2"}, "GradeValue": {"PointsNumerator": 3}}]
                return both if item_id == 21 else both[:1] if item_id == 22 else []

        gr = (await cs.build_course_summary(PorCategoria(), 1, now=NOW))["gradeReporting"]
        assert gr["usesCortes"] is True and gr["cortesSource"] == "category" and gr["missingCortes"] == [3]
        c1, c2 = gr["cortes"]
        assert c1["source"] == "category" and c1["itemsTotal"] == 2 and c1["itemsComplete"] == 1
        assert c1["pct"] == 75.0 and c1["status"] == "parcial" and c1["weight"] == 30
        assert c2["period"] == 2 and c2["pct"] == 0.0 and c2["status"] == "pendiente"

    async def test_corte_unico_no_marca_cortes_faltantes(self):
        class Unico(FakeSource):
            async def grade_categories(self, ou):
                return [{"Id": 10, "Name": "Corte Único", "Weight": 100}]

        gr = (await cs.build_course_summary(Unico(), 1, now=NOW))["gradeReporting"]
        assert gr["singleCorte"] is True and gr["missingCortes"] == []

    async def test_timeout_de_seccion(self):
        class Slow(FakeSource):
            async def content_toc(self, ou):
                await asyncio.sleep(5)
        out = await cs.build_course_summary(Slow(), 1, now=NOW, section_timeout=0.05)
        assert "tiempo de espera" in out["content"]["error"]


# ── Calificación final calculada ─────────────────────────────────────────────
class TestFinalGrade:
    def test_porcentaje_por_puntos_o_ponderado(self):
        assert cs.grade_pct({"GradeValue": {"PointsNumerator": 7, "PointsDenominator": 10}}) == 70.0
        assert cs.grade_pct({"WeightedNumerator": 45, "WeightedDenominator": 50}) == 90.0
        assert cs.grade_pct({"GradeValue": None}) is None
        assert cs.grade_pct({"GradeValue": {"PointsNumerator": 5, "PointsDenominator": 0}}) is None

    def test_resumen_solo_estudiantes_con_distribucion(self):
        rows = [
            {"User": {"Identifier": "1"}, "GradeValue": {"PointsNumerator": 3, "PointsDenominator": 10, "ReleasedDate": "x", "GradeObjectName": "Final"}},
            {"User": {"Identifier": "2"}, "GradeValue": {"PointsNumerator": 6, "PointsDenominator": 10}},
            {"User": {"Identifier": "3"}, "GradeValue": {"PointsNumerator": 9, "PointsDenominator": 10}},
            {"User": {"Identifier": "4"}, "GradeValue": None},
            {"User": {"Identifier": "99"}, "GradeValue": {"PointsNumerator": 10, "PointsDenominator": 10}},  # no estudiante
        ]
        out = cs.summarize_final_grades(rows, {1, 2, 3, 4})
        assert out["studentsTotal"] == 4 and out["studentsWithGrade"] == 3 and out["pctWithGrade"] == 75.0
        assert out["avgPct"] == 60.0 and out["minPct"] == 30.0 and out["maxPct"] == 90.0
        assert out["distribution"] == {"critico": 1, "observacion": 1, "solido": 1}
        assert out["released"] == 1 and out["gradeObjectName"] == "Final" and out["available"] is True

    async def test_seccion_en_el_resumen(self):
        out = await cs.build_course_summary(FakeSource(), 1, now=NOW)
        fg = out["finalGrade"]
        assert fg["studentsTotal"] == 2 and fg["studentsWithGrade"] == 2 and fg["avgPct"] == 60.0
        assert fg["released"] == 1

    async def test_curso_sin_calificacion_final_no_es_error(self):
        class SinFinal(FakeSource):
            async def final_grade_values(self, ou):
                raise RuntimeError("Brightspace error 404 en /grades/final/values/")

        out = await cs.build_course_summary(SinFinal(), 1, now=NOW)
        assert out["finalGrade"] == {"available": False}
        assert not cs.summary_has_errors(out)

    async def test_si_la_lista_viene_vacia_pide_la_calculada_por_estudiante(self):
        class SoloPorEstudiante(FakeSource):
            async def final_grade_values(self, ou):
                return [{"User": {"Identifier": "1"}, "GradeValue": None}, {"User": {"Identifier": "2"}, "GradeValue": None}]

            async def final_calculated_grade(self, ou, uid):
                self._hit("final_calc")
                if uid == 2:
                    raise RuntimeError("Brightspace error 404")
                return {"PointsNumerator": 9, "PointsDenominator": 10, "GradeObjectName": "Calificación final calculada"}

        src = SoloPorEstudiante()
        fg = (await cs.build_course_summary(src, 1, now=NOW))["finalGrade"]
        assert src.calls["final_calc"] == 2
        assert fg["studentsWithGrade"] == 1 and fg["avgPct"] == 90.0 and fg["studentsTotal"] == 2
        assert fg["gradeObjectName"] == "Calificación final calculada"

    async def test_fallo_de_permisos_es_error_de_seccion(self):
        class SinPermiso(FakeSource):
            async def final_grade_values(self, ou):
                raise RuntimeError("Brightspace error 403 en /grades/final/values/")

        out = await cs.build_course_summary(SinPermiso(), 1, now=NOW)
        assert "sin permisos" in out["finalGrade"]["error"]


# ── Caché ────────────────────────────────────────────────────────────────────
class TestCache:
    @pytest.fixture(autouse=True)
    def _limpia(self):
        cs.clear_summary_cache()
        yield
        cs.clear_summary_cache()

    async def test_cachea_10_minutos_por_curso(self):
        src = FakeSource()
        t = [1000.0]
        clock = lambda: t[0]  # noqa: E731
        a = await cs.get_course_summary(src, 1, clock=clock)
        b = await cs.get_course_summary(src, 1, clock=clock)
        assert a["fromCache"] is False and b["fromCache"] is True
        assert src.calls["content"] == 1
        await cs.get_course_summary(src, 2, clock=clock)  # otra clave
        assert src.calls["content"] == 2
        t[0] += cs.SUMMARY_TTL_S + 1
        c = await cs.get_course_summary(src, 1, clock=clock)
        assert c["fromCache"] is False
        assert src.calls["content"] == 3

    async def test_refresh_ignora_cache(self):
        src = FakeSource()
        await cs.get_course_summary(src, 1)
        await cs.get_course_summary(src, 1, refresh=True)
        assert src.calls["content"] == 2

    async def test_no_cachea_resumenes_con_errores(self):
        src = FakeSource(fail={"content"})
        await cs.get_course_summary(src, 1)
        await cs.get_course_summary(src, 1)
        assert src.calls["content"] == 2

    async def test_la_cache_devuelve_copia(self):
        src = FakeSource()
        a = await cs.get_course_summary(src, 1)
        a["content"]["topics"] = 999
        b = await cs.get_course_summary(src, 1)
        assert b["content"]["topics"] == 1


class FakeStore:
    """Reemplaza la tabla coordinator_course_summaries."""

    def __init__(self, rows=None):
        self.rows = dict(rows or {})
        self.saved = []
        self.loads = 0

    async def load_many(self, ids):
        self.loads += 1
        return {i: self.rows[i] for i in ids if i in self.rows}

    async def save(self, ou, summary, generated_at):
        self.saved.append(ou)
        self.rows[ou] = (summary, generated_at)


@pytest.fixture
def store(monkeypatch):
    st = FakeStore()
    monkeypatch.setattr(cs, "_store_load_many", st.load_many)
    monkeypatch.setattr(cs, "_store_save", st.save)
    return st


class TestPersistentCache:
    async def test_guarda_el_resumen_y_lo_reutiliza_tras_reinicio(self, store):
        src = FakeSource()
        a = await cs.get_course_summary(src, 7)
        assert a["fromCache"] is False and store.saved == [7]
        cs.clear_summary_cache()  # simula reinicio / otro proceso
        b = await cs.get_course_summary(src, 7)
        assert b["fromCache"] is True and b["cacheSource"] == "db"
        assert src.calls["content"] == 1

    async def test_resumen_guardado_viejo_se_recalcula(self, store):
        src = FakeSource()
        old = cs._utcnow() - timedelta(seconds=cs.SUMMARY_DB_TTL_S + 60)
        store.rows[7] = ({"orgUnitId": 7, "content": {"topics": 0}}, old)
        out = await cs.get_course_summary(src, 7)
        assert out["fromCache"] is False and src.calls["content"] == 1

    async def test_cached_only_no_consulta_brightspace(self, store):
        src = FakeSource()
        old = cs._utcnow() - timedelta(seconds=cs.SUMMARY_DB_TTL_S + 60)
        store.rows[7] = ({"orgUnitId": 7}, old)
        viejo = await cs.get_course_summary(src, 7, cached_only=True)
        assert viejo["stale"] is True and viejo["fromCache"] is True
        nuevo = await cs.get_course_summary(src, 8, cached_only=True)
        assert nuevo == {"orgUnitId": 8, "pending": True}
        assert src.calls == {}

    async def test_resumen_con_errores_se_guarda_como_parcial_con_ttl_corto(self, store):
        """Un 403 permanente en una sección ya no obliga a recalcular el curso
        en cada visita; el parcial vale PARTIAL_DB_TTL_S y luego se reintenta."""
        src = FakeSource(fail={"content"})
        out = await cs.get_course_summary(src, 7)
        assert out["partial"] is True and store.saved == [7]
        cs.clear_summary_cache()
        again = await cs.get_course_summary(src, 7)
        assert again["cacheSource"] == "db" and src.calls["content"] == 1
        summary, _ = store.rows[7]
        store.rows[7] = (summary, cs._utcnow() - timedelta(seconds=cs.PARTIAL_DB_TTL_S + 1))
        await cs.get_course_summary(src, 7)
        assert src.calls["content"] == 2  # parcial vencido: se reintenta

    async def test_refresh_ignora_lo_guardado(self, store):
        src = FakeSource()
        store.rows[7] = ({"orgUnitId": 7}, cs._utcnow())
        out = await cs.get_course_summary(src, 7, refresh=True)
        assert out["fromCache"] is False and src.calls["content"] == 1

    async def test_solicitudes_simultaneas_comparten_un_calculo(self, store):
        src = FakeSource()
        a, b, c = await asyncio.gather(*(cs.get_course_summary(src, 7) for _ in range(3)))
        assert src.calls["content"] == 1
        assert a["orgUnitId"] == b["orgUnitId"] == c["orgUnitId"] == 7
        assert cs._INFLIGHT == {}

    async def test_la_actualizacion_de_otra_tarea_gana_sobre_la_memoria(self, store):
        """Varias tareas ECS: lo que otra guarda en Postgres se ve de inmediato."""
        src = FakeSource()
        await cs.get_course_summary(src, 7)  # queda en la memoria de esta tarea
        store.rows[7] = ({"orgUnitId": 7, "content": {"topics": 42}}, cs._utcnow())
        out = await cs.get_course_summary(src, 7)
        assert out["content"]["topics"] == 42 and out["cacheSource"] == "db"
        lote = await cs.stored_summaries([7])
        assert lote["7"]["content"]["topics"] == 42

    async def test_stored_summaries_en_una_lectura(self, store):
        store.rows[1] = ({"orgUnitId": 1}, cs._utcnow())
        store.rows[2] = ({"orgUnitId": 2}, cs._utcnow() - timedelta(seconds=cs.SUMMARY_DB_TTL_S + 1))
        out = await cs.stored_summaries([1, 2, 3])
        assert list(out) == ["1", "2", "3"]
        assert out["1"]["fromCache"] is True and "stale" not in out["1"]
        assert out["2"]["stale"] is True
        assert out["3"] == {"orgUnitId": 3, "pending": True}
        assert store.loads == 1


# ── Lote ─────────────────────────────────────────────────────────────────────
class TestBatch:
    async def test_salta_cursos_no_autorizados(self):
        seen = []

        async def authorize(ou):
            if ou == 3:
                raise RuntimeError("403")
            return ou != 2

        async def summarize(ou):
            seen.append(ou)
            return {"orgUnitId": ou}

        out = await cs.build_summaries_batch([1, 2, 3, 1], authorize=authorize, summarize=summarize)
        assert out["items"] == {
            "1": {"orgUnitId": 1},
            "2": {"error": "forbidden"},
            "3": {"error": "forbidden"},
        }
        assert seen == [1]

    async def test_error_de_un_curso_no_tumba_el_lote(self):
        async def authorize(ou):
            return True

        async def summarize(ou):
            if ou == 2:
                raise RuntimeError("boom")
            return {"orgUnitId": ou}

        out = await cs.build_summaries_batch([1, 2], authorize=authorize, summarize=summarize)
        assert out["items"]["1"] == {"orgUnitId": 1}
        assert "error" in out["items"]["2"]

    async def test_concurrencia_acotada(self):
        active = [0]
        peak = [0]

        async def authorize(ou):
            return True

        async def summarize(ou):
            active[0] += 1
            peak[0] = max(peak[0], active[0])
            await asyncio.sleep(0.01)
            active[0] -= 1
            return {}

        await cs.build_summaries_batch(range(12), authorize=authorize, summarize=summarize, concurrency=4)
        assert peak[0] <= 4


# ── Rutas montadas ───────────────────────────────────────────────────────────
def test_rutas_montadas_bajo_gemelo():
    from app.api.gemelo import router
    paths = {getattr(r, "path", "") for r in router.routes}
    assert "/gemelo/coordinator/course/{orgUnitId}/summary" in paths
    assert "/gemelo/coordinator/summary/batch" in paths


# ── Cliente: valores de un grade object (paginado) ───────────────────────────
async def test_list_grade_values_for_item_pagina(monkeypatch):
    import httpx
    from app.services import brightspace_client as bc

    base = "https://bs.test"
    monkeypatch.setattr(bc.settings, "brightspace_base_url", base)
    vistos = []

    def handler(request: httpx.Request) -> httpx.Response:
        vistos.append(str(request.url))
        if "bookmark" not in str(request.url) and len(vistos) == 1:
            return httpx.Response(200, json={
                "Objects": [{"User": {"Identifier": "1"}, "GradeValue": None}],
                "Next": f"{base}/d2l/api/le/1.99/7/grades/9/values/?bookmark=abc",
            })
        if len(vistos) == 2:
            return httpx.Response(200, json={
                "Items": [{"User": {"Identifier": "2"}, "GradeValue": {"PointsNumerator": 1}}],
                "PagingInfo": {"HasMoreItems": True, "Bookmark": "zz"},
            })
        return httpx.Response(200, json={"Items": [], "PagingInfo": {"HasMoreItems": False}})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(bc, "get_http_client", lambda: client)
    bs = bc.BrightspaceClient(tokens={"access_token": "t"})
    rows = await bs.list_grade_values_for_item(7, 9)
    assert [r["User"]["Identifier"] for r in rows] == ["1", "2"]
    assert len(vistos) == 3
    assert "/grades/9/values/" in vistos[0]
    assert "bookmark=zz" in vistos[2]

def test_riesgo_sin_notas_no_es_promedio_cero_ni_riesgo():
    ov = {
        "studentsCount": 3,
        "globalRiskDistribution": {"alto": 0, "medio": 1, "bajo": 0, "pending": 2},
        "courseGradebook": {"avgCurrentPerformancePct": 40.0, "avgCoveragePct": 10.0},
        "studentsAtRisk": [
            {"userId": 1, "displayName": "A", "risk": "medio", "currentPerformancePct": 55.0},
            {"userId": 2, "displayName": "B", "risk": "pending", "currentPerformancePct": None},
        ],
    }
    r = cs.risk_from_overview(ov)
    assert [s["userId"] for s in r["studentsAtRisk"]] == [1]
    assert r["avgCurrentPerformancePct"] == 40.0 and r["studentsWithoutGrades"] == 2

    sin_notas = {**ov, "globalRiskDistribution": {"pending": 3},
                 "courseGradebook": {"avgCurrentPerformancePct": 0, "avgCoveragePct": 0}}
    r2 = cs.risk_from_overview(sin_notas)
    assert r2["avgCurrentPerformancePct"] is None and r2["avgCoveragePct"] is None
