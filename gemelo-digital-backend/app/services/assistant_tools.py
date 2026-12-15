"""Herramientas que el asistente IA del curso puede consultar bajo demanda.

El contexto base trae el resumen del curso y las métricas por estudiante; lo
que es caro o largo (detalle de un estudiante, resultados de aprendizaje) se
pide solo cuando la pregunta lo necesita.
"""
from __future__ import annotations

import json
import logging
import unicodedata
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from app.services.assistant_privacy import Pseudonymizer

logger = logging.getLogger("uvicorn.error")

# Cada resultado vuelve a Claude como tokens de entrada en las vueltas
# siguientes: se mantiene corto para que la respuesta llegue rápido.
TOOL_RESULT_MAX_CHARS = 6000
TOOL_LIST_MAX_ITEMS = 12          # listas largas (ítems, RA): primeros N + total
MAX_TOOL_CALLS_PER_QUESTION = 3   # en producción llegó a pedir el detalle de decenas de estudiantes

TOOLS: List[Dict[str, Any]] = [
    {
        "name": "detalle_estudiante",
        "description": (
            "Devuelve el detalle de UN estudiante del curso: desempeño y cobertura, ítems calificados, "
            "pendientes y vencidos con su nota, desempeño por resultado de aprendizaje, proyección y ruta "
            "sugerida. Úsala SOLO cuando pregunten por un estudiante concreto y el dato no esté en las "
            "métricas del contexto. Nunca la uses para listar o comparar varios estudiantes."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "estudiante": {
                    "type": "string",
                    "description": "Nombre (o parte del nombre) o alias del estudiante, tal como aparece en los datos.",
                },
            },
            "required": ["estudiante"],
            "additionalProperties": False,
        },
        "strict": True,
        "eager_input_streaming": True,
    },
    {
        "name": "resultados_aprendizaje",
        "description": (
            "Devuelve el desempeño promedio y la cobertura de cada resultado de aprendizaje (RA) del curso, "
            "incluidos los RA sin datos de rúbrica. Úsala cuando pregunten por RA, competencias o logros."
        ),
        "input_schema": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
        "strict": True,
        "eager_input_streaming": True,
    },
]

TOOL_STATUS = {
    "detalle_estudiante": "Consultando el detalle del estudiante…",
    "resultados_aprendizaje": "Consultando los resultados de aprendizaje…",
}


def _norm(text: Any) -> str:
    s = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode().lower()
    return " ".join(s.replace(",", " ").replace(".", " ").split())


def match_students(query: str, students: List[Dict[str, Any]], pseudo: Pseudonymizer) -> List[Dict[str, Any]]:
    """Estudiantes que coinciden con un nombre parcial o alias (todas las palabras deben aparecer)."""
    q = (query or "").strip()
    real = pseudo.to_name.get(q.upper())
    if real:
        return [s for s in students if s.get("nombre") == real]
    words = _norm(q).split()
    if not words:
        return []
    return [s for s in students if all(w in _norm(s.get("nombre")) for w in words)]


def _trim_twin(twin: Dict[str, Any]) -> Dict[str, Any]:
    keep = ("summary", "macroUnits", "gradebook", "projection", "prescription", "qualityFlags")
    return {k: twin.get(k) for k in keep if isinstance(twin, dict) and twin.get(k) is not None}


def _compact(value: Any) -> Any:
    """Recorta listas largas a TOOL_LIST_MAX_ITEMS (con el total) en todo el árbol."""
    if isinstance(value, dict):
        return {k: _compact(v) for k, v in value.items()}
    if isinstance(value, list):
        items = [_compact(v) for v in value[:TOOL_LIST_MAX_ITEMS]]
        if len(value) > TOOL_LIST_MAX_ITEMS:
            items.append(f"(+{len(value) - TOOL_LIST_MAX_ITEMS} más)")
        return items
    return value


def _dump(value: Any) -> str:
    text = json.dumps(_compact(value), ensure_ascii=False, default=str, separators=(",", ":"))
    if len(text) > TOOL_RESULT_MAX_CHARS:
        text = text[:TOOL_RESULT_MAX_CHARS] + '…"(recortado)"'
    return text


class CourseTools:
    """Ejecuta las herramientas para un curso. `students` son las métricas con
    nombres reales (servidor); lo que vuelve a Claude pasa por el seudonimizador."""

    def __init__(
        self,
        svc,
        ou: int,
        students: List[Dict[str, Any]],
        pseudo: Pseudonymizer,
        ra_provider: Optional[Callable[[], Awaitable[Dict[str, Any]]]] = None,
    ):
        self.svc = svc
        self.ou = int(ou)
        self.students = students if isinstance(students, list) else []
        self.pseudo = pseudo
        self.ra_provider = ra_provider
        self.calls = 0

    async def run(self, name: str, tool_input: Any) -> Tuple[str, bool]:
        """(contenido del tool_result, is_error). Nunca lanza."""
        if not isinstance(tool_input, dict):
            return "Entrada inválida para la herramienta.", True
        self.calls += 1
        if self.calls > MAX_TOOL_CALLS_PER_QUESTION:
            return (
                "Límite de consultas alcanzado para esta pregunta. Responde con los datos que ya tienes "
                "(las métricas por estudiante del contexto) sin pedir más detalles.",
                True,
            )
        try:
            if name == "detalle_estudiante":
                return await self._student(tool_input)
            if name == "resultados_aprendizaje":
                return await self._ra()
            return f"Herramienta desconocida: {name}. Usa detalle_estudiante o resultados_aprendizaje.", True
        except Exception as e:  # noqa: BLE001
            logger.warning("assistant tool %s ou=%s fallo: %s", name, self.ou, e)
            return "No se pudo consultar ese dato en este momento.", True

    async def _student(self, tool_input: Dict[str, Any]) -> Tuple[str, bool]:
        query = tool_input.get("estudiante")
        if not isinstance(query, str) or not query.strip():
            return "Falta el nombre del estudiante.", True
        found = match_students(query, self.students, self.pseudo)
        if not found:
            return "No hay ningún estudiante con ese nombre en este curso.", True
        if len(found) > 1:
            names = [self.pseudo.text(s["nombre"]) for s in found[:10]]
            return _dump({"varios": names, "nota": "Pide al usuario que precise a cuál se refiere."}), False
        student = found[0]
        uid = student.get("userId")
        if uid is None:
            return "No se encontró el identificador de ese estudiante.", True
        twin = await self.svc.build_gemelo(self.ou, int(uid))
        out = {"estudiante": student.get("nombre"), "metricas": student, **_trim_twin(twin)}
        return _dump(self.pseudo.obj(out)), False

    async def _ra(self) -> Tuple[str, bool]:
        if self.ra_provider is None:
            return "Los resultados de aprendizaje no están disponibles.", True
        data = await self.ra_provider()
        ras = (data or {}).get("ras") if isinstance(data, dict) else None
        if not ras:
            return "Este curso no tiene resultados de aprendizaje con datos.", False
        return _dump({"ras": ras, "totalEstudiantes": data.get("totalStudents"), "actualizado": data.get("updatedAt")}), False
