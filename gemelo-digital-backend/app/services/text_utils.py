"""
Helpers de procesamiento de texto y comentarios.

Este modulo agrupa funciones puras (sin estado) que limpian o
inspeccionan strings provenientes de Brightspace: HTML de comentarios
de docentes, etiquetas de roles, frases sueltas que indican que un
estudiante no entrego una evidencia, etc.

Pertenecen aqui porque son texto-centric y no dependen de la logica
de negocio (gradebook, escalas, riesgo).
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Optional


#|---------- Limpieza de HTML / normalizacion de texto ----------|
def _strip_html(text: Any) -> str:
    """
    Quita tags HTML, colapsa whitespace y devuelve texto plano.

    Brightspace devuelve comentarios de docente con HTML embebido
    (`<p>`, `<br>`, etc). Esto es util para hacer matching de patrones
    sin que las tags interfieran.
    """
    s = str(text or "")
    s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _norm(x: Any) -> str:
    """
    Normalizador suave: convierte a str, hace strip y baja a lowercase.

    Util para comparaciones tolerantes (ej: chequear si un role_name
    contiene 'student' sin preocuparse por mayusculas/espacios).
    """
    return str(x or "").strip().lower()


#|---------- Deteccion de "no entrego" en comentarios y feedback ----------|
def _looks_like_not_submitted(comment_html: Any) -> bool:
    """
    Heuristica sobre comentarios HTML de docente: True si el texto
    tiene frases que sugieren que el estudiante NO entrego la evidencia.

    Cubre variantes ES (con y sin tildes) y EN. Se usa para penalizar
    cobertura cuando el docente comento sin asignar nota (en vez de
    contar el item como "pendiente normal").
    """
    txt = _strip_html(comment_html).lower()
    if not txt:
        return False

    patterns = [
        "no entrego",
        "no entregó",
        "sin entrega",
        "no presentó",
        "no presento",
        "not submitted",
        "missing submission",
        "did not submit",
        "no submission",
    ]
    return any(p in txt for p in patterns)


#|---------- Deteccion de cortes evaluativos ----------|
# Regla única para todo el proyecto (gemelo del estudiante, libro de
# calificaciones y vista de coordinador). Revisada sobre 38 cursos reales de
# 202620: un ítem o categoría es un CORTE solo si su nombre es la etiqueta del
# corte ("Corte 1", "PRIMER CORTE", "CORTE UNO", "Total Corte 1", "Nota Cierre
# Primer Corte", "DEFINITIVA CORTE 1", "Corte I", "Corte Único", "FIRST TERM").
# Las actividades que solo MENCIONAN el corte ("Corte 2 - Quiz 4", "Taller
# primer corte", "Caso corte 3", "C1 - Presentación") son actividades normales
# y SÍ cuentan en promedios y cobertura.
_CORTE_ORDINALS = {
    "1": 1, "i": 1, "uno": 1, "primer": 1, "primero": 1, "primera": 1, "1er": 1, "1ro": 1, "unico": 1,
    "2": 2, "ii": 2, "dos": 2, "segundo": 2, "segunda": 2, "2do": 2,
    "3": 3, "iii": 3, "tres": 3, "tercer": 3, "tercero": 3, "tercera": 3, "3er": 3, "3ro": 3,
    "first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3,   # cursos de idiomas: "FIRST TERM"
}
_CORTE_LABEL_RE = re.compile(
    r"^(?:nota\s+|total\s+|calificacion\s+|definitiva\s+)?(?:de\s+)?(?:cierre\s+)?(?:del?\s+)?"
    r"(?:"
    r"(?:corte|cohorte)\s*(?:n\s*)?(?P<a>[123]|i{1,3}|uno|dos|tres|unico)"
    r"|(?P<b>primer|primero|primera|segundo|segunda|tercer|tercero|tercera|1er|1ro|2do|3er|3ro)\s+(?:corte|cohorte)"
    r"|c(?P<c>[123])"
    r"|(?P<d>first|second|third|1st|2nd|3rd)\s+term"
    r"|term\s*(?P<e>[123])"
    r")"
    r"(?:\s+(?:\d+(?:\s+\d+)?|final|total|definitivo|definitiva))*$"
)


def _norm_corte_label(name: Any) -> str:
    s = _strip_html(name)
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\([^)]*\)", " ", s)          # "(30%)", "(Final)"
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return " ".join(s.split())


def corte_label_period(name: Any) -> Optional[int]:
    """Número de corte (1..3) si el nombre es SOLO la etiqueta de un corte."""
    m = _CORTE_LABEL_RE.match(_norm_corte_label(name))
    if not m:
        return None
    word = m.group("a") or m.group("b") or m.group("c") or m.group("d") or m.group("e")
    return _CORTE_ORDINALS.get(word)


def is_single_corte(name: Any) -> bool:
    return "unico" in _norm_corte_label(name).split()


def _is_corte_item(name: Any) -> bool:
    """True si el ítem es el total de un corte evaluativo (se muestra, pero no
    cuenta en promedios ni cobertura para no sumar dos veces sus componentes)."""
    return corte_label_period(name) is not None


def _extract_corte_period(name: Any) -> Optional[int]:
    """Número de corte (1, 2, 3) del ítem. None si no es un total de corte."""
    return corte_label_period(name)


def _text_has_no_submission_signal(text: Any) -> bool:
    """
    Variante de `_looks_like_not_submitted` para texto plano (sin
    pasar por _strip_html). Util cuando el texto ya viene limpio de
    otra capa.

    Tiene un set ligeramente distinto de patrones (sin "missing
    submission", sin "no submission") porque aplica a feedback corto
    en vez de a comentarios HTML largos.
    """
    s = str(text or "").strip().lower()
    if not s:
        return False

    patterns = [
        "no entrego",
        "no entregó",
        "no presento",
        "no presentó",
        "sin entrega",
        "no submission",
        "not submitted",
        "did not submit",
    ]
    return any(p in s for p in patterns)
