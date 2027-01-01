"""CLI v3: validar, diff, explain e anonymize.

Compatível com a v1: ``cnab-veritas arquivo.cnab [--json/--html/--csv]``
continua funcionando, com os mesmos códigos de saída (0 válido, 1 erro de
validação/diferença, 2 erro de uso ou entrada).
"""
from __future__ import annotations

import argparse
import difflib
import json
import sys
from pathlib import Path

from . import __version__
from .anonymize import anonymize_path
from .baseline import apply_baseline, load_baseline, render_baseline
from .catalog import CATALOG, catalog_payload, catalog_text, explain_text
from .config import RuleConfig, apply_cli_overrides, load_config
from .core import DEFAULT_MAX_ISSUES, validate_path
from .diff import diff_bytes, render_diff_html, render_diff_json, render_diff_text
from .report import (render_html, render_json, render_sarif,
                     render_text, write_csv, write_json)


def build_validate_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cnab-veritas",
        description="Valida a estrutura de arquivos CNAB 240 de remessa ou retorno. "
                    "Subcomandos: diff, explain CODIGO e anonymize entrada saida.",
    )
    parser.add_argument("files", nargs="+", type=Path,
                        help="arquivo(s) CNAB 240 ou diretório(s) com --pattern")
    parser.add_argument("--pattern", default="*.cnab",
                        help="glob usado quando um caminho é diretório (padrão: *.cnab)")
    parser.add_argument("--recursive", action="store_true",
                        help="busca o padrão recursivamente nos diretórios")
    parser.add_argument("--json", type=Path, help="grava relatório JSON")
    parser.add_argument("--html", type=Path, help="grava relatório HTML")
    parser.add_argument("--csv", type=Path, help="grava relatório CSV")
    parser.add_argument("--sarif", type=Path, help="grava relatório SARIF 2.1.0 (CI)")
    parser.add_argument("--baseline", type=Path,
                        help="baseline JSON: problemas conhecidos não quebram o build")
    parser.add_argument("--write-baseline", type=Path,
                        help="grava baseline com os problemas atuais e sai 0")
    parser.add_argument("--fail-on-stale-baseline", action="store_true",
                        help="sai 1 se a baseline tiver entradas obsoletas")
    parser.add_argument("--config", type=Path,
                        help="configuração JSON/TOML de regras ligáveis/desligáveis")
    parser.add_argument("--disable", action="append", default=[],
                        metavar="CODIGO_OU_GRUPO",
                        help="desliga um código ou grupo de regras (repetível)")
    parser.add_argument("--enable", action="append", default=[],
                        metavar="CODIGO_OU_GRUPO",
                        help="religa um código ou grupo desligado na configuração")
    parser.add_argument("--format", choices=("text", "json"), default="text",
                        help="formato impresso no terminal (padrão: text)")
    parser.add_argument("--quiet", action="store_true",
                        help="não imprime o relatório em texto")
    parser.add_argument("--max-issues", type=int, default=DEFAULT_MAX_ISSUES,
                        metavar="N",
                        help="máximo de problemas guardados por arquivo "
                             "(padrão: %(default)s; 0 = sem limite). Totais "
                             "continuam exatos mesmo com omissão")
    parser.add_argument("--version", action="version",
                        version=f"cnab-veritas {__version__}")
    return parser


def build_diff_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cnab-veritas diff",
        description="Compara duas versões do mesmo arquivo CNAB 240.",
    )
    parser.add_argument("old", type=Path, help="versão anterior")
    parser.add_argument("new", type=Path, help="versão nova")
    parser.add_argument("--json", type=Path, help="grava o diff em JSON")
    parser.add_argument("--html", type=Path, help="grava o diff em HTML")
    parser.add_argument("--quiet", action="store_true", help="não imprime o diff")
    return parser


def _expand_inputs(paths: list[Path], pattern: str, recursive: bool) -> list[Path] | None:
    expanded: list[Path] = []
    for path in paths:
        if path.is_dir():
            found = sorted(path.rglob(pattern) if recursive else path.glob(pattern))
            found = [item for item in found if item.is_file()]
            if not found:
                print(f"Erro de entrada: nenhum arquivo '{pattern}' em {path}",
                      file=sys.stderr)
                return None
            expanded.extend(found)
        elif path.is_file():
            expanded.append(path)
        else:
            print(f"Erro de entrada: arquivo não encontrado: {path}", file=sys.stderr)
            return None
    # Sem duplicar o mesmo arquivo vindo de caminhos sobrepostos.
    seen: set[Path] = set()
    unique = []
    for path in expanded:
        resolved = path.resolve()
        if resolved not in seen:
            seen.add(resolved)
            unique.append(path)
    return unique


def _check_outputs(inputs: list[Path], outputs: list[Path | None]) -> bool:
    input_resolved = {path.resolve() for path in inputs}
    seen: set[Path] = set()
    for output in outputs:
        if output is None:
            continue
        resolved = output.resolve()
        if resolved in input_resolved:
            print("Erro de entrada: relatório não pode sobrescrever o arquivo auditado.",
                  file=sys.stderr)
            return False
        if resolved in seen:
            print("Erro de entrada: relatórios precisam de caminhos diferentes.",
                  file=sys.stderr)
            return False
        if not output.parent.exists():
            print(f"Erro de entrada: diretório de saída não existe: {output.parent}",
                  file=sys.stderr)
            return False
        seen.add(resolved)
    return True


def _write_outputs(pairs: list[tuple[Path | None, str]], quiet: bool) -> bool:
    try:
        for output, content in pairs:
            if output is not None:
                output.write_text(content, encoding="utf-8", newline="")
                if not quiet:
                    print(f"relatório: {output}")
    except OSError as exc:
        print(f"Erro de entrada: não foi possível gravar relatório: {exc}",
              file=sys.stderr)
        return False
    return True


def run_validate(argv: list[str]) -> int:
    args = build_validate_parser().parse_args(argv)
    inputs = _expand_inputs(args.files, args.pattern, args.recursive)
    if inputs is None:
        return 2
    outputs = [args.json, args.html, args.csv, args.sarif, args.write_baseline]
    if not _check_outputs(inputs, outputs):
        return 2
    if args.baseline is not None and args.write_baseline is not None:
        print("Erro de entrada: use --baseline ou --write-baseline, não os dois.",
              file=sys.stderr)
        return 2
    config = RuleConfig()
    if args.config is not None:
        try:
            config = load_config(args.config)
        except (OSError, ValueError) as exc:
            print(f"Erro de entrada: configuração ilegível: {exc}", file=sys.stderr)
            return 2
    try:
        config = apply_cli_overrides(config, args.disable, args.enable)
    except ValueError as exc:
        print(f"Erro de entrada: {exc}", file=sys.stderr)
        return 2
    if args.max_issues < 0:
        print("Erro de entrada: --max-issues deve ser >= 0.", file=sys.stderr)
        return 2
    try:
        results = [validate_path(path, config=config,
                                 max_issues=args.max_issues)
                   for path in inputs]
    except OSError as exc:
        print(f"Erro de entrada: não foi possível ler o arquivo: {exc}", file=sys.stderr)
        return 2

    if (args.baseline is not None or args.write_baseline is not None) and \
            any(result.truncated for result in results):
        print("Erro de entrada: problemas omitidos pelo teto "
              "(--max-issues) tornam a baseline incompleta; aumente "
              "--max-issues para usar baseline neste arquivo.",
              file=sys.stderr)
        return 2
    stale: list[dict[str, object]] = []
    if args.baseline is not None:
        try:
            entries = load_baseline(args.baseline)
        except (OSError, ValueError) as exc:
            print(f"Erro de entrada: baseline ilegível: {exc}", file=sys.stderr)
            return 2
        stale = apply_baseline(results, entries)

    if not args.quiet:
        print(render_json(results) if args.format == "json" else render_text(results),
              end="")
        if stale:
            print(f"baseline: {len(stale)} entrada(s) obsoleta(s) — problema já "
                  "corrigido; regenere com --write-baseline para encolher a baseline.")

    try:
        if args.json is not None:
            with args.json.open("w", encoding="utf-8", newline="") as handle:
                write_json(results, handle)
            if not args.quiet:
                print(f"relatório: {args.json}")
        if args.csv is not None:
            with args.csv.open("w", encoding="utf-8", newline="") as handle:
                write_csv(results, handle)
            if not args.quiet:
                print(f"relatório: {args.csv}")
    except OSError as exc:
        print(f"Erro de entrada: não foi possível gravar relatório: {exc}",
              file=sys.stderr)
        return 2
    pairs: list[tuple[Path | None, str]] = [
        (args.html, render_html(results)),
        (args.sarif, render_sarif(results)),
        (args.write_baseline, render_baseline(results)),
    ]
    if not _write_outputs(pairs, args.quiet):
        return 2
    if args.write_baseline is not None:
        return 0
    if stale and args.fail_on_stale_baseline:
        return 1
    return 0 if all(result.valid for result in results) else 1


def run_diff(argv: list[str]) -> int:
    args = build_diff_parser().parse_args(argv)
    for path in (args.old, args.new):
        if not path.is_file():
            print(f"Erro de entrada: arquivo não encontrado: {path}", file=sys.stderr)
            return 2
    if not _check_outputs([args.old, args.new], [args.json, args.html]):
        return 2
    try:
        diff = diff_bytes(args.old.name, args.old.read_bytes(),
                          args.new.name, args.new.read_bytes())
    except (OSError, ValueError) as exc:
        print(f"Erro de entrada: {exc}", file=sys.stderr)
        return 2
    if not args.quiet:
        print(render_diff_text(diff), end="")
    pairs = [(args.json, render_diff_json(diff)), (args.html, render_diff_html(diff))]
    if not _write_outputs(pairs, args.quiet):
        return 2
    return 0 if diff["identical"] else 1


def run_explain(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="cnab-veritas explain",
        description="Explica um código de problema do catálogo.")
    parser.add_argument("code", nargs="?",
                        help="código, ex.: somatorio_lote_divergente")
    parser.add_argument("--list", action="store_true",
                        help="lista todos os códigos por grupo")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    args = parser.parse_args(argv)
    if args.list or args.code is None:
        if args.format == "json":
            print(json.dumps(catalog_payload(), ensure_ascii=False, indent=2))
        else:
            print(catalog_text(), end="")
        return 0
    info = CATALOG.get(args.code)
    if info is None:
        close = difflib.get_close_matches(args.code, CATALOG, n=3)
        hint = f" Você quis dizer: {', '.join(close)}?" if close else ""
        print(f"Erro de entrada: código desconhecido: {args.code}.{hint}",
              file=sys.stderr)
        return 2
    if args.format == "json":
        payload = next(item for item in catalog_payload()["codes"]  # type: ignore[index]
                       if item["code"] == args.code)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(explain_text(info), end="")
    return 0


def run_anonymize(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="cnab-veritas anonymize",
        description="Gera cópia anonimizada para suporte, preservando "
                    "estrutura, comprimentos e problemas estruturais.")
    parser.add_argument("input", type=Path, help="arquivo CNAB 240 original")
    parser.add_argument("output", type=Path, help="arquivo anonimizado")
    parser.add_argument("--keep-bank", action="store_true",
                        help="mantém o código real do banco")
    parser.add_argument("--keep-amounts", action="store_true",
                        help="mantém valores e totais reais dos somatórios seguros")
    parser.add_argument("--report", type=Path,
                        help="grava relatório JSON da anonimização")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)
    if not args.input.is_file():
        print(f"Erro de entrada: arquivo não encontrado: {args.input}",
              file=sys.stderr)
        return 2
    if not _check_outputs([args.input], [args.output, args.report]):
        return 2
    try:
        report = anonymize_path(args.input, args.output,
                                keep_bank=args.keep_bank,
                                keep_amounts=args.keep_amounts)
        if args.report is not None:
            args.report.write_text(
                json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8")
    except (OSError, ValueError) as exc:
        print(f"Erro de entrada: não foi possível anonimizar: {exc}",
              file=sys.stderr)
        return 2
    if not args.quiet:
        before = report["validation_before"]  # type: ignore[index]
        after = report["validation_after"]  # type: ignore[index]
        print(f"anonimizado: {args.output} "
              f"({report['records']} registros; "
              f"erros antes {before['errors']}, depois {after['errors']}; "
              f"alertas antes {before['warnings']}, depois {after['warnings']})")
        print("Confira o arquivo antes de enviar para suporte.")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] == "diff":
        return run_diff(args[1:])
    if args and args[0] == "explain":
        return run_explain(args[1:])
    if args and args[0] == "anonymize":
        return run_anonymize(args[1:])
    return run_validate(args)


if __name__ == "__main__":
    raise SystemExit(main())
