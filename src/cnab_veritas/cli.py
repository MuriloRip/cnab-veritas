"""CLI v2: validar (um ou vários arquivos) e diff entre duas versões.

Compatível com a v1: ``cnab-veritas arquivo.cnab [--json/--html/--csv]``
continua funcionando, com os mesmos códigos de saída (0 válido, 1 erro de
validação/diferença, 2 erro de uso ou entrada).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .baseline import apply_baseline, load_baseline, render_baseline
from .core import validate_path
from .diff import diff_bytes, render_diff_html, render_diff_json, render_diff_text
from .report import render_csv, render_html, render_json, render_sarif, render_text


def build_validate_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cnab-veritas",
        description="Valida a estrutura de arquivos CNAB 240 de remessa ou retorno. "
                    "Use 'cnab-veritas diff antigo novo' para comparar duas versões.",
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
    parser.add_argument("--format", choices=("text", "json"), default="text",
                        help="formato impresso no terminal (padrão: text)")
    parser.add_argument("--quiet", action="store_true",
                        help="não imprime o relatório em texto")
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
    try:
        results = [validate_path(path) for path in inputs]
    except OSError as exc:
        print(f"Erro de entrada: não foi possível ler o arquivo: {exc}", file=sys.stderr)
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

    pairs: list[tuple[Path | None, str]] = [
        (args.json, render_json(results)),
        (args.html, render_html(results)),
        (args.csv, render_csv(results)),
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
    except OSError as exc:
        print(f"Erro de entrada: não foi possível ler o arquivo: {exc}", file=sys.stderr)
        return 2
    if not args.quiet:
        print(render_diff_text(diff), end="")
    pairs = [(args.json, render_diff_json(diff)), (args.html, render_diff_html(diff))]
    if not _write_outputs(pairs, args.quiet):
        return 2
    return 0 if diff["identical"] else 1


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] == "diff":
        return run_diff(args[1:])
    return run_validate(args)


if __name__ == "__main__":
    raise SystemExit(main())
