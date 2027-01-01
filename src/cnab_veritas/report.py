from __future__ import annotations

import csv
import html
import io
import json

from .core import ValidationResult


def render_text(result: ValidationResult) -> str:
    summary = result.summary
    status = "válido" if result.valid else "inválido"
    lines = [
        f"CNAB Veritas: {result.file_name} — {status}",
        (
            f"registros {summary.get('records', 0)} · lotes {summary.get('lotes', 0)} · "
            f"detalhes {summary.get('details', 0)} · erros {summary.get('errors', 0)} · "
            f"alertas {summary.get('warnings', 0)}"
        ),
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
                f"declarado {check.get('declared_cents')} centavos)"
            )
    if not result.issues:
        lines.append("Nenhum problema estrutural encontrado.")
    for issue in result.issues:
        lines.append(
            f"linha {issue.line}, coluna {issue.column} [{issue.severity}] "
            f"{issue.field}: {issue.message} "
            f"Esperado: {issue.expected}. Encontrado: {issue.found}. ({issue.code})"
        )
    return "\n".join(lines) + "\n"


def render_json(result: ValidationResult) -> str:
    return json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n"


def render_csv(result: ValidationResult) -> str:
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(
        ["severity", "code", "line", "column", "field", "expected", "found", "message"]
    )
    for issue in result.issues:
        writer.writerow(
            [issue.severity, issue.code, issue.line, issue.column, issue.field,
             issue.expected, issue.found, issue.message]
        )
    return buffer.getvalue()


def render_html(result: ValidationResult) -> str:
    summary = result.summary
    status = "Válido" if result.valid else "Inválido"
    rows = "\n".join(
        "<tr>"
        f"<td>{html.escape(issue.severity)}</td><td>{issue.line}</td><td>{issue.column}</td>"
        f"<td>{html.escape(issue.field)}</td><td>{html.escape(issue.expected)}</td>"
        f"<td>{html.escape(issue.found)}</td><td>{html.escape(issue.message)}</td>"
        f"<td><code>{html.escape(issue.code)}</code></td></tr>"
        for issue in result.issues
    ) or '<tr><td colspan="8">Nenhum problema estrutural encontrado.</td></tr>'
    return f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<title>CNAB Veritas — {html.escape(result.file_name)}</title>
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
<p>Arquivo: <code>{html.escape(result.file_name)}</code></p>
<p class="status">{status} — {summary.get('records', 0)} registros, {summary.get('lotes', 0)} lotes, {summary.get('details', 0)} detalhes, {summary.get('errors', 0)} erros, {summary.get('warnings', 0)} alertas.</p>
<table>
<thead><tr><th>Severidade</th><th>Linha</th><th>Coluna</th><th>Campo</th><th>Esperado</th><th>Encontrado</th><th>Mensagem</th><th>Código</th></tr></thead>
<tbody>
{rows}
</tbody>
</table>
</body>
</html>
"""
