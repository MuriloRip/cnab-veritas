"""Diff entre duas versões do mesmo arquivo CNAB 240.

Compara registro a registro: adicionados, removidos e alterados (com os
intervalos de colunas que mudaram), mais o delta de problemas de validação
(novos x resolvidos, casados por fingerprint). Não interpreta campo de
segmento além de tipo/lote/segmento, que são posições comuns documentadas.
"""
from __future__ import annotations

import difflib
import html
import json
from collections import Counter

from .core import VERSION, split_records, validate_bytes


def _record_label(line: str) -> dict[str, str]:
    padded = line.ljust(240)
    return {
        "bank": padded[0:3],
        "lote": padded[3:7],
        "type": padded[7:8],
        "segment": padded[13:14] if padded[7:8] == "3" else "",
    }


def _changed_ranges(old: str, new: str) -> list[dict[str, object]]:
    ranges = []
    start = None
    width = max(len(old), len(new))
    for index in range(width + 1):
        differs = index < width and (
            (old[index] if index < len(old) else None)
            != (new[index] if index < len(new) else None)
        )
        if differs and start is None:
            start = index
        elif not differs and start is not None:
            ranges.append({
                "start_column": start + 1,
                "end_column": index,
                "old": old[start:index],
                "new": new[start:index],
            })
            start = None
    return ranges


MAX_DIFF_RECORDS = 250_000


def diff_bytes(old_name: str, old_data: bytes,
               new_name: str, new_data: bytes) -> dict[str, object]:
    """Diff registro a registro.

    O pareamento (SequenceMatcher) guarda os dois arquivos e pode custar
    tempo quadrático no pior caso, então há teto explícito de registros
    por arquivo: acima dele levanta ``ValueError`` em vez de travar ou
    estourar memória. Para arquivo maior, valide cada versão e compare
    os relatórios/baselines.
    """
    old_lines = split_records(old_data)
    new_lines = split_records(new_data)
    if len(old_lines) > MAX_DIFF_RECORDS or len(new_lines) > MAX_DIFF_RECORDS:
        raise ValueError(
            f"diff limitado a {MAX_DIFF_RECORDS} registros por arquivo "
            f"(recebidos {len(old_lines)} e {len(new_lines)}); valide cada "
            "versão e compare os relatórios")
    changes: list[dict[str, object]] = []
    matcher = difflib.SequenceMatcher(a=old_lines, b=new_lines, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        paired = min(i2 - i1, j2 - j1)
        for offset in range(paired):
            old_line, new_line = old_lines[i1 + offset], new_lines[j1 + offset]
            changes.append({
                "kind": "changed",
                "old_line": i1 + offset + 1,
                "new_line": j1 + offset + 1,
                "record": _record_label(new_line),
                "ranges": _changed_ranges(old_line, new_line),
            })
        for index in range(i1 + paired, i2):
            changes.append({"kind": "removed", "old_line": index + 1,
                            "new_line": None,
                            "record": _record_label(old_lines[index])})
        for index in range(j1 + paired, j2):
            changes.append({"kind": "added", "old_line": None,
                            "new_line": index + 1,
                            "record": _record_label(new_lines[index])})

    old_result = validate_bytes(old_name, old_data)
    new_result = validate_bytes(new_name, new_data)
    old_fps = Counter(i.fingerprint for i in old_result.issues)
    new_fps = Counter(i.fingerprint for i in new_result.issues)
    by_fp_new = {}
    for issue in new_result.issues:
        by_fp_new.setdefault(issue.fingerprint, []).append(issue)
    by_fp_old = {}
    for issue in old_result.issues:
        by_fp_old.setdefault(issue.fingerprint, []).append(issue)
    new_issues, resolved_issues = [], []
    for fingerprint, count in (new_fps - old_fps).items():
        new_issues.extend(i.to_dict() for i in by_fp_new[fingerprint][:count])
    for fingerprint, count in (old_fps - new_fps).items():
        resolved_issues.extend(i.to_dict() for i in by_fp_old[fingerprint][:count])

    return {
        "schema_version": "3.0",
        "tool": "cnab-veritas",
        "version": VERSION,
        "old_file": old_name,
        "new_file": new_name,
        "identical": old_data == new_data,
        "summary": {
            "old_records": len(old_lines),
            "new_records": len(new_lines),
            "added": sum(1 for c in changes if c["kind"] == "added"),
            "removed": sum(1 for c in changes if c["kind"] == "removed"),
            "changed": sum(1 for c in changes if c["kind"] == "changed"),
            "old_valid": old_result.valid,
            "new_valid": new_result.valid,
            "new_issues": len(new_issues),
            "resolved_issues": len(resolved_issues),
            "issues_truncated": bool(old_result.truncated
                                     or new_result.truncated),
        },
        "changes": changes,
        "new_issues": new_issues,
        "resolved_issues": resolved_issues,
    }


def render_diff_text(diff: dict[str, object]) -> str:
    summary = diff["summary"]  # type: ignore[assignment]
    lines = [
        f"CNAB Veritas diff: {diff['old_file']} → {diff['new_file']}",
        (f"registros {summary['old_records']} → {summary['new_records']} · "
         f"adicionados {summary['added']} · removidos {summary['removed']} · "
         f"alterados {summary['changed']} · "
         f"problemas novos {summary['new_issues']} · "
         f"resolvidos {summary['resolved_issues']}"),
    ]
    if diff["identical"]:
        lines.append("Arquivos idênticos.")
    for change in diff["changes"]:  # type: ignore[union-attr]
        record = change["record"]
        label = f"tipo {record['type']} lote {record['lote']}"
        if record["segment"]:
            label += f" segmento {record['segment']}"
        if change["kind"] == "changed":
            ranges = "; ".join(
                f"colunas {r['start_column']}-{r['end_column']}: "
                f"{r['old']!r} → {r['new']!r}" for r in change["ranges"])
            lines.append(f"linha {change['old_line']}→{change['new_line']} "
                         f"[{label}] alterado: {ranges}")
        elif change["kind"] == "added":
            lines.append(f"linha {change['new_line']} [{label}] adicionado")
        else:
            lines.append(f"linha {change['old_line']} [{label}] removido")
    for issue in diff["new_issues"]:  # type: ignore[union-attr]
        lines.append(f"problema novo: linha {issue['line']}, coluna {issue['column']} "
                     f"[{issue['severity']}] {issue['field']}: {issue['message']} "
                     f"({issue['code']})")
    for issue in diff["resolved_issues"]:  # type: ignore[union-attr]
        lines.append(f"problema resolvido: [{issue['severity']}] {issue['field']}: "
                     f"{issue['message']} ({issue['code']})")
    return "\n".join(lines) + "\n"


def render_diff_json(diff: dict[str, object]) -> str:
    return json.dumps(diff, ensure_ascii=False, indent=2) + "\n"


def render_diff_html(diff: dict[str, object]) -> str:
    text = html.escape(render_diff_text(diff))
    return f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<title>CNAB Veritas — diff</title>
<style>
body {{ font-family: system-ui, sans-serif; margin: 2rem; color: #1c1f26; }}
pre {{ background: #f8fafc; border: 1px solid #cbd5e1; padding: 1rem; overflow-x: auto; }}
</style>
</head>
<body>
<h1>CNAB Veritas — diff</h1>
<pre>{text}</pre>
</body>
</html>
"""
