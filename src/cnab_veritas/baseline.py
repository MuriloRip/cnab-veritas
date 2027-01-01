"""Baseline para CI: problemas conhecidos não quebram o build; novos, sim.

Formato JSON versionado, gerado por ``--write-baseline`` e consumido por
``--baseline``. O casamento usa (arquivo, fingerprint) como multiset:
fingerprint ignora linha/coluna, então inserir registros não invalida a
baseline, mas uma ocorrência a mais do mesmo problema conta como nova.
Entradas que não casam com nenhum problema atual são "stale" (obsoletas) —
sinal de que o problema foi corrigido e a baseline pode encolher.
"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from .core import VERSION, ValidationResult

BASELINE_SCHEMA = "1.0"


def build_baseline(results: list[ValidationResult]) -> dict[str, object]:
    entries = []
    for result in results:
        for issue in result.issues:
            entries.append({
                "file": result.file_name,
                "fingerprint": issue.fingerprint,
                "code": issue.code,
                "field": issue.field,
                "line": issue.line,
                "column": issue.column,
            })
    return {
        "schema_version": BASELINE_SCHEMA,
        "tool": "cnab-veritas",
        "version": VERSION,
        "entries": entries,
    }


def render_baseline(results: list[ValidationResult]) -> str:
    return json.dumps(build_baseline(results), ensure_ascii=False, indent=2) + "\n"


MAX_BASELINE_BYTES = 64 * 1_048_576


def load_baseline(path: Path) -> list[dict[str, object]]:
    if path.stat().st_size > MAX_BASELINE_BYTES:
        raise ValueError(
            f"baseline passa de {MAX_BASELINE_BYTES} bytes; regenere com "
            "--write-baseline ou aumente --max-issues com cuidado")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
        raise ValueError("baseline inválida: esperado objeto JSON com lista 'entries'")
    entries = []
    for entry in data["entries"]:
        if not isinstance(entry, dict) or "fingerprint" not in entry:
            raise ValueError("baseline inválida: entrada sem 'fingerprint'")
        entries.append(entry)
    return entries


def apply_baseline(
    results: list[ValidationResult], entries: list[dict[str, object]]
) -> list[dict[str, object]]:
    """Move problemas conhecidos para suppressed_issues; devolve entradas stale."""
    available: Counter[tuple[str, str]] = Counter(
        (str(entry.get("file", "")), str(entry["fingerprint"])) for entry in entries
    )
    for result in results:
        kept, suppressed = [], []
        for issue in result.issues:
            key = (result.file_name, issue.fingerprint)
            # Entrada sem arquivo casa com qualquer arquivo (baseline manual).
            wildcard = ("", issue.fingerprint)
            if available[key] > 0:
                available[key] -= 1
                suppressed.append(issue)
            elif available[wildcard] > 0:
                available[wildcard] -= 1
                suppressed.append(issue)
            else:
                kept.append(issue)
        result.issues = kept
        result.suppressed_issues = suppressed
        result.summary["errors"] = (
            sum(1 for i in kept if i.severity == "error")
            + result.issues_omitted_errors)
        result.summary["warnings"] = (
            sum(1 for i in kept if i.severity == "warning")
            + result.issues_omitted - result.issues_omitted_errors)
        result.summary["suppressed"] = len(suppressed)
    stale = []
    remaining = dict(available)
    for entry in entries:
        key = (str(entry.get("file", "")), str(entry["fingerprint"]))
        if remaining.get(key, 0) > 0:
            remaining[key] -= 1
            stale.append(entry)
    return stale
