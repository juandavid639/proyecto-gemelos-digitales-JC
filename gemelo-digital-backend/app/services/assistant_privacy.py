"""Seudonimización de estudiantes para el asistente IA (Ley 1581).

Antes de enviar datos a la API de Claude, cada nombre de estudiante se cambia
por un alias estable ("E-001", "E-002"…, asignados en orden alfabético) y se
quitan identificadores directos (userId, correo). La respuesta que vuelve se
"restaura": el alias se reemplaza por el nombre real antes de llegar al
navegador, también cuando llega partido entre fragmentos del streaming.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional

ALIAS_RE = re.compile(r"\bE-\d{3}\b")
# Cola de un fragmento que podría ser el inicio de un alias ("E", "E-", "E-0", "E-01").
_PARTIAL_ALIAS_RE = re.compile(r"(?:^|[^\w])(E(?:-\d{0,2})?)$")
_DROP_KEYS = {"userId", "UserId", "brightspaceUserId", "email", "Email", "orgDefinedId", "OrgDefinedId"}


class Pseudonymizer:
    def __init__(self, names: Iterable[Optional[str]]):
        uniq = sorted({str(n).strip() for n in names if n and str(n).strip()}, key=str.lower)
        self.to_alias: Dict[str, str] = {n: f"E-{i + 1:03d}" for i, n in enumerate(uniq)}
        self.to_name: Dict[str, str] = {a: n for n, a in self.to_alias.items()}
        # Los nombres más largos primero para no reemplazar un nombre dentro de otro.
        self._ordered = sorted(self.to_alias, key=len, reverse=True)

    def text(self, value: str) -> str:
        for name in self._ordered:
            if name in value:
                value = value.replace(name, self.to_alias[name])
        return value

    def obj(self, value: Any) -> Any:
        """Copia del objeto con nombres → alias y sin identificadores directos."""
        if isinstance(value, dict):
            return {k: self.obj(v) for k, v in value.items() if k not in _DROP_KEYS}
        if isinstance(value, list):
            return [self.obj(v) for v in value]
        if isinstance(value, str):
            return self.text(value)
        return value

    def restorer(self) -> "AliasRestorer":
        return AliasRestorer(self.to_name)


class AliasRestorer:
    """Reemplaza alias → nombre en texto que llega por fragmentos."""

    def __init__(self, to_name: Dict[str, str]):
        self.to_name = to_name
        self._buf = ""

    def _restore(self, text: str) -> str:
        return ALIAS_RE.sub(lambda m: self.to_name.get(m.group(0), m.group(0)), text)

    def feed(self, chunk: str) -> str:
        self._buf += chunk
        m = _PARTIAL_ALIAS_RE.search(self._buf)
        cut = m.start(1) if m else len(self._buf)
        ready, self._buf = self._buf[:cut], self._buf[cut:]
        return self._restore(ready)

    def flush(self) -> str:
        out, self._buf = self._restore(self._buf), ""
        return out


class NoopPseudonymizer(Pseudonymizer):
    """Cuando la seudonimización está desactivada (ASSISTANT_PSEUDONYMIZE=0)."""

    def __init__(self):
        super().__init__([])

    def text(self, value: str) -> str:
        return value

    def obj(self, value: Any) -> Any:
        return value


def names_from_students(students: Any) -> List[str]:
    if not isinstance(students, list):
        return []
    return [s.get("nombre") for s in students if isinstance(s, dict) and s.get("nombre")]
