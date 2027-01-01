"""Relatórios texto/JSON/CSV/HTML/SARIF, para um ou vários arquivos."""
from __future__ import annotations

import csv
import html
import io
import json

from .core import VERSION, Issue, ValidationResult


def _as_list(results: ValidationResult | list[ValidationResult]) -> list[ValidationResult]:
    return results if isinstance(results, list) else [results]


def render_text(results: ValidationResult | list[ValidationResult]) -> str:
    blocks = []
    for result in _as_list(results):
        summary = result.summary
        status = "válido" if result.valid else "inválido"
        lines = [
            f"CNAB Veritas: {result.file_name} — {status}",
            (f"registros {summary.get('records', 0)} · lotes {summary.get('lotes', 0)} · "
             f"detalhes {summary.get('details', 0)} · erros {summary.get('errors', 0)} · "
             f"alertas {summary.get('warnings', 0)} · "
             f"suprimidos pela baseline {summary.get('suppressed', 0)}"),
        ]
        if summary.get("direction"):
            lines.append(f"tipo: {summary['direction']} · banco: {summary.get('bank_code') or '?'}")
        for check in summary.get("sum_checks", []):  # type: ignore[union-attr]
            if check.get("status") == "skipped":
                lines.append(f"lote {check.get('lote')}: {check.get('reason')}")
            else:
                lines.append(
                    f"lote {check.get('lote')}: somatório {check.get('status')} "
                    f"(calculado {check.get('calculated_cents')} centavos, "
                    f"declarado {check.get('declared_cents')} centavos)")
        if not result.issues and result.suppressed_issues:
            lines.append(f"Nenhum problema novo; {len(result.suppressed_issues)} "
                         "problema(s) conhecido(s) suprimido(s) pela baseline.")
        elif not result.issues:
            lines.append("Nenhum problema estrutural encontrado.")
        for issue in result.issues:
            lines.append(
                f"linha {issue.line}, coluna {issue.column} [{issue.severity}] "
                f"{issue.field}: {issue.message} "
                f"Esperado: {issue.expected}. Encontrado: {issue.found}. ({issue.code})")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks) + "\n"


def render_json(results: ValidationResult | list[ValidationResult]) -> str:
    items = _as_list(results)
    if len(items) == 1:
        payload: object = items[0].to_dict()
    else:
        payload = {
            "schema_version": "2.0",
            "tool": "cnab-veritas",
            "version": VERSION,
            "valid": all(item.valid for item in items),
            "files": [item.to_dict() for item in items],
        }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def _csv_safe(value: object) -> object:
    """Neutraliza injeção de fórmula em planilha (=, +, -, @ no início)."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def render_csv(results: ValidationResult | list[ValidationResult]) -> str:
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(["file", "severity", "code", "line", "column", "field",
                     "expected", "found", "message", "fingerprint"])
    for result in _as_list(results):
        for issue in result.issues:
            writer.writerow([_csv_safe(v) for v in (
                result.file_name, issue.severity, issue.code, issue.line,
                issue.column, issue.field, issue.expected, issue.found,
                issue.message, issue.fingerprint)])
    return buffer.getvalue()


def _sarif_result(file_name: str, issue: Issue, suppressed: bool) -> dict[str, object]:
    entry: dict[str, object] = {
        "ruleId": issue.code,
        "level": "error" if issue.severity == "error" else "warning",
        "message": {"text": f"{issue.field}: {issue.message} "
                            f"Esperado: {issue.expected}. Encontrado: {issue.found}."},
        "locations": [{
            "physicalLocation": {
                "artifactLocation": {"uri": file_name},
                "region": {"startLine": issue.line, "startColumn": issue.column},
            }
        }],
        "partialFingerprints": {"cnabVeritasFingerprint/v1": issue.fingerprint},
        "properties": {"field": issue.field, "expected": issue.expected,
                       "found": issue.found},
    }
    if suppressed:
        entry["suppressions"] = [{"kind": "external",
                                  "justification": "problema conhecido na baseline"}]
    return entry


def render_sarif(results: ValidationResult | list[ValidationResult]) -> str:
    items = _as_list(results)
    codes = sorted({issue.code for item in items
                    for issue in item.issues + item.suppressed_issues})
    sarif = {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [{
            "tool": {"driver": {
                "name": "cnab-veritas",
                "version": VERSION,
                "informationUri": "https://github.com/MuriloRip/cnab-veritas",
                "rules": [{"id": code, "name": code,
                           "shortDescription": {"text": code}} for code in codes],
            }},
            "results": [
                _sarif_result(item.file_name, issue, suppressed=False)
                for item in items for issue in item.issues
            ] + [
                _sarif_result(item.file_name, issue, suppressed=True)
                for item in items for issue in item.suppressed_issues
            ],
        }],
    }
    return json.dumps(sarif, ensure_ascii=False, indent=2) + "\n"


def render_html(results: ValidationResult | list[ValidationResult]) -> str:
    sections = []
    for result in _as_list(results):
        summary = result.summary
        status = "Válido" if result.valid else "Inválido"
        rows = "\n".join(
            "<tr>"
            f"<td>{html.escape(issue.severity)}</td><td>{issue.line}</td>"
            f"<td>{issue.column}</td><td>{html.escape(issue.field)}</td>"
            f"<td>{html.escape(issue.expected)}</td><td>{html.escape(issue.found)}</td>"
            f"<td>{html.escape(issue.message)}</td>"
            f"<td><code>{html.escape(issue.code)}</code></td></tr>"
            for issue in result.issues
        ) or '<tr><td colspan="8">Nenhum problema estrutural encontrado.</td></tr>'
        sections.append(f"""
<h2>{html.escape(result.file_name)}</h2>
<p class="status">{status} — {summary.get('records', 0)} registros, {summary.get('lotes', 0)} lotes, {summary.get('details', 0)} detalhes, {summary.get('errors', 0)} erros, {summary.get('warnings', 0)} alertas, {summary.get('suppressed', 0)} suprimidos pela baseline.</p>
<table>
<thead><tr><th>Severidade</th><th>Linha</th><th>Coluna</th><th>Campo</th><th>Esperado</th><th>Encontrado</th><th>Mensagem</th><th>Código</th></tr></thead>
<tbody>
{rows}
</tbody>
</table>""")
    return f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<title>CNAB Veritas — relatório</title>
<style>
body {{ font-family: system-ui, sans-serif; margin: 2rem; color: #1c1f26; }}
table {{ border-collapse: collapse; width: 100%; }}
th, td {{ border: 1px solid #cbd5e1; padding: .45rem; text-align: left; vertical-align: top; }}
th {{ background: #f1f5f9; }}
.status {{ font-weight: 700; }}
</style>
</head>
<body>
<h1>CNAB Veritas</h1>
{''.join(sections)}
</body>
</html>
"""
