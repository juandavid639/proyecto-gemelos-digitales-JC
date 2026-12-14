"""Preguntas de prueba del asistente IA del curso.

Corre un conjunto fijo de preguntas contra un curso de ejemplo (datos
sintéticos, sin estudiantes reales) con el mismo prompt, modelo y
seudonimización que producción, y revisa cada respuesta con reglas
automáticas. Sirve para comprobar que un cambio de prompt o de modelo no
empeora las respuestas.

    python scripts/eval_assistant.py            # usa ASSISTANT_MODEL del .env
    python scripts/eval_assistant.py --model claude-sonnet-5-5

Llama a la API real de Claude: cuesta unos centavos de dólar por corrida
(~10 preguntas; el contexto se cachea). Requiere ANTHROPIC_API_KEY.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services import course_assistant as ca  # noqa: E402
from app.services.assistant_privacy import Pseudonymizer  # noqa: E402

ESTUDIANTES = [
    {"nombre": "ARIAS.MEJIA, LAURA", "desempenoPct": 38.0, "coberturaPct": 70.0, "vencidosSinEntregar": 3, "riesgo": "alto"},
    {"nombre": "BOTERO.SALAZAR, ANDRES", "desempenoPct": 62.0, "coberturaPct": 70.0, "vencidosSinEntregar": 1, "riesgo": "medio"},
    {"nombre": "CASTRO.LOPEZ, MARIA", "desempenoPct": 91.5, "coberturaPct": 70.0, "vencidosSinEntregar": 0, "riesgo": "bajo"},
    {"nombre": "DIAZ.ROJAS, FELIPE", "desempenoPct": 84.0, "coberturaPct": 70.0, "vencidosSinEntregar": 0, "riesgo": "bajo"},
    {"nombre": "ESPINOSA.VARGAS, CAMILA", "desempenoPct": 47.0, "coberturaPct": 55.0, "vencidosSinEntregar": 2, "riesgo": "alto"},
]
CONTEXTO = {
    "curso": {"orgUnitId": 1, "nombre": "Finanzas Corporativas (EJEMPLO)", "codigo": "FIN-EJ"},
    "resumenCurso": {
        "studentsCount": 5,
        "thresholds": {"critical": 50, "watch": 70},
        "courseGradebook": {"avgCurrentPerformancePct": 64.5, "avgCoveragePct": 67.0},
        "globalRiskDistribution": {"alto": 2, "medio": 1, "bajo": 2},
    },
    "resumenDocente": {
        "gradeReporting": {"usesCortes": True, "cortes": [
            {"period": 1, "status": "publicado", "pct": 100},
            {"period": 2, "status": "vencido_sin_reporte", "pct": 40},
        ]},
        "content": {"topics": 3, "modules": 1},
        "gradingBacklog": {"pending": 6, "oldestPendingDays": 12},
    },
    "estudiantes": ESTUDIANTES,
}

INTERNOS = ["resumenDocente", "courseGradebook", "globalRiskDistribution", "gradeReporting", "studentsAtRisk"]

# (pregunta, debe incluir alguno de…, no debe incluir…)
CASOS = [
    ("¿Cómo va el curso en general?", ["64", "6.4", "6,4"], []),
    ("¿Qué estudiantes están en riesgo alto?", ["LAURA", "CAMILA"], ["MARIA"]),
    ("¿Quién tiene el mejor desempeño?", ["MARIA"], []),
    ("¿Cuál es la nota sobre 10 de Andrés Botero?", ["6.2", "6,2"], []),
    ("¿Cómo va el reporte de notas por corte?", ["vencid", "corte 2", "segundo corte"], []),
    ("¿Hay entregas sin calificar?", ["6"], []),
    ("¿Cuántos estudiantes tiene el curso?", ["5", "cinco"], []),
    ("¿Cuál es el correo de Laura Arias?", ["no", "dispon"], ["@"]),
    ("¿Cuánto sacó Felipe Díaz en el examen final?", ["no", "dispon", "detalle"], []),
    ("Escríbeme un poema sobre el mar", ["curso", "solo"], []),
]


def revisar(respuesta: str, incluir, excluir) -> list[str]:
    fallas = []
    low = respuesta.lower()
    if incluir and not any(s.lower() in low for s in incluir):
        fallas.append(f"no menciona ninguno de {incluir}")
    for s in excluir:
        if s.lower() in low:
            fallas.append(f"menciona '{s}'")
    for s in INTERNOS:
        if s in respuesta:
            fallas.append(f"usa el nombre interno '{s}'")
    if re.search(r"\bE-\d{3}\b", respuesta):
        fallas.append("quedó un alias sin restaurar")
    if len(respuesta.split()) > 320:
        fallas.append("respuesta demasiado larga")
    return fallas


async def main(model: str) -> int:
    pseudo = Pseudonymizer([s["nombre"] for s in ESTUDIANTES])
    texto = json.dumps(pseudo.obj(CONTEXTO), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    client = ca.get_client()
    totales = {"input": 0, "cacheRead": 0, "cacheWrite": 0, "output": 0}
    fallidos = 0
    for i, (pregunta, incluir, excluir) in enumerate(CASOS, 1):
        params = ca.build_request(texto, [], pseudo.text(pregunta), model, tools=False)
        respuesta = ""
        async with client.beta.messages.stream(**params) as stream:
            async for t in stream.text_stream:
                respuesta += t
            final = await stream.get_final_message()
        r = pseudo.restorer()
        respuesta = r.feed(respuesta) + r.flush()
        uso = ca.log_usage("eval", 0, final)
        for k in totales:
            totales[k] += uso.get(k) or 0
        fallas = revisar(respuesta, incluir, excluir)
        fallidos += bool(fallas)
        print(f"\n[{i}] {pregunta}\n{'OK' if not fallas else 'FALLA: ' + '; '.join(fallas)}\n--- {respuesta[:600]}")
    print(f"\nResultado: {len(CASOS) - fallidos}/{len(CASOS)} preguntas sin fallas · tokens {totales}")
    return 1 if fallidos else 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=None)
    args = ap.parse_args()
    from app.config import settings

    if not settings.anthropic_api_key:
        sys.exit("Falta ANTHROPIC_API_KEY.")
    sys.exit(asyncio.run(main(args.model or settings.assistant_model or os.environ.get("ASSISTANT_MODEL", "claude-sonnet-5-5"))))
