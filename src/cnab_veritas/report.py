"""Relatórios texto/JSON/CSV/HTML/SARIF, para um ou vários arquivos."""
from __future__ import annotations

import csv
import html
from typing import TextIO
import io
import json

from .catalog import CATALOG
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
        financial = summary.get("financial_summary", [])  # type: ignore[union-attr]
        for entry in financial[:20]:
            if entry.get("status") == "skipped":
                lines.append(
                    f"lote {entry.get('lote')}: resumo financeiro pulado "
                    f"({entry.get('details')} detalhes; somatório fora dos "
                    "casos seguros)")
            else:
                lines.append(
                    f"lote {entry.get('lote')}: {entry.get('items')} item(ns) · "
                    f"calculado {entry.get('calculated_brl')} · "
                    f"declarado {entry.get('declared_brl')} · "
                    f"diferença {entry.get('difference_cents')} centavos · "
                    f"menor {entry.get('min_cents')} · maior {entry.get('max_cents')} · "
                    f"média {entry.get('average_cents')} centavos "
                    f"[{entry.get('status')}]")
        if len(financial) > 20:
            lines.append(
                f"resumo financeiro: mais {len(financial) - 20} lote(s) "
                "no relatório JSON/HTML")
        if summary.get("lote_summaries_omitted"):
            lines.append(
                f"resumos de lote omitidos pelo teto: "
                f"{summary['lote_summaries_omitted']}")
        rules = summary.get("rules") or {}
        if rules.get("disabled_codes") or rules.get("disabled_groups"):
            lines.append(
                "regras desligadas: "
                + ", ".join(rules.get("disabled_groups", [])
                            + rules.get("disabled_codes", []))
                + f" ({summary.get('disabled_issues', 0)} problema(s) suprimido(s))")
        if result.issues_omitted:
            lines.append(
                f"problemas omitidos pelo teto de memória: "
                f"{result.issues_omitted} (totais de erros/alertas acima "
                "continuam exatos; use --max-issues para guardar mais)")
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
            "schema_version": "4.0",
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
                "rules": [{
                    "id": code,
                    "name": code,
                    "shortDescription": {
                        "text": CATALOG[code].title if code in CATALOG else code},
                    "fullDescription": {
                        "text": CATALOG[code].meaning if code in CATALOG else code},
                    "help": {
                        "text": (f"{CATALOG[code].likely_cause} "
                                 f"Correção: {CATALOG[code].fix}")
                        if code in CATALOG else code},
                    "properties": {
                        "group": CATALOG[code].group if code in CATALOG else None,
                        "positions": (CATALOG[code].positions
                                      if code in CATALOG else None),
                    },
                } for code in codes],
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
        financial_rows = "\n".join(
            "<tr>"
            f"<td>{entry.get('lote')}</td><td>{html.escape(str(entry.get('service') or ''))}</td>"
            f"<td>{entry.get('details')}</td><td>{html.escape(str(entry.get('status')))}</td>"
            f"<td>{entry.get('items', '')}</td>"
            f"<td>{html.escape(str(entry.get('calculated_brl') or ''))}</td>"
            f"<td>{html.escape(str(entry.get('declared_brl') or ''))}</td>"
            f"<td>{entry.get('difference_cents', '')}</td></tr>"
            for entry in summary.get("financial_summary", [])[:100]
        )
        financial_total = len(summary.get("financial_summary", []))
        financial = ""
        if financial_rows:
            financial = f"""
<h3>Resumo financeiro por lote</h3>
<table>
<thead><tr><th>Lote</th><th>Serviço</th><th>Detalhes</th><th>Status</th><th>Itens</th><th>Calculado</th><th>Declarado</th><th>Diferença (centavos)</th></tr></thead>
<tbody>
{financial_rows}
</tbody>
</table>""" + (
                f"<p>Resumo financeiro parcial: 100 de {financial_total} "
                "lotes; o JSON traz todos os guardados.</p>"
                if financial_total > 100 else "")
        omitted = ""
        if result.issues_omitted:
            omitted = (f"<p>Problemas omitidos pelo teto de memória: "
                       f"{result.issues_omitted}. Totais continuam exatos; "
                       "use --max-issues para guardar mais.</p>")
        sections.append(f"""
<h2>{html.escape(result.file_name)}</h2>
<p class="status">{status} — {summary.get('records', 0)} registros, {summary.get('lotes', 0)} lotes, {summary.get('details', 0)} detalhes, {summary.get('errors', 0)} erros, {summary.get('warnings', 0)} alertas, {summary.get('suppressed', 0)} suprimidos pela baseline.</p>
{financial}
{omitted}
<h3>Problemas</h3>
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


def write_json(results: ValidationResult | list[ValidationResult],
               handle: TextIO) -> None:
    items = _as_list(results)
    if len(items) == 1:
        payload: object = items[0].to_dict()
    else:
        payload = {
            "schema_version": "4.0",
            "tool": "cnab-veritas",
            "version": VERSION,
            "valid": all(item.valid for item in items),
            "files": [item.to_dict() for item in items],
        }
    json.dump(payload, handle, ensure_ascii=False, indent=2)
    handle.write("\n")


def write_csv(results: ValidationResult | list[ValidationResult],
              handle: TextIO) -> None:
    writer = csv.writer(handle)
    writer.writerow(["file", "severity", "code", "line", "column", "field",
                     "expected", "found", "message", "fingerprint"])
    for result in _as_list(results):
        for issue in result.issues:
            writer.writerow([_csv_safe(v) for v in (
                result.file_name, issue.severity, issue.code, issue.line,
                issue.column, issue.field, issue.expected, issue.found,
                issue.message, issue.fingerprint)])
