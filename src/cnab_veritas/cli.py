from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .core import validate_path
from .report import render_csv, render_html, render_json, render_text


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cnab-veritas",
        description="Valida a estrutura de um arquivo CNAB 240 de remessa ou retorno.",
    )
    parser.add_argument("file", type=Path, help="arquivo CNAB 240")
    parser.add_argument("--json", type=Path, help="grava relatório JSON")
    parser.add_argument("--html", type=Path, help="grava relatório HTML")
    parser.add_argument("--csv", type=Path, help="grava relatório CSV")
    parser.add_argument("--quiet", action="store_true", help="não imprime o relatório em texto")
    parser.add_argument("--version", action="version", version=f"cnab-veritas {__version__}")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    source: Path = args.file
    if not source.is_file():
        print(f"Erro de entrada: arquivo não encontrado: {source}", file=sys.stderr)
        return 2

    outputs = [(args.json, render_json), (args.html, render_html), (args.csv, render_csv)]
    seen: set[Path] = set()
    for output, _ in outputs:
        if output is None:
            continue
        resolved = output.resolve()
        if resolved == source.resolve():
            print("Erro de entrada: relatório não pode sobrescrever o arquivo auditado.", file=sys.stderr)
            return 2
        if resolved in seen:
            print("Erro de entrada: relatórios precisam de caminhos diferentes.", file=sys.stderr)
            return 2
        if not output.parent.exists():
            print(f"Erro de entrada: diretório de saída não existe: {output.parent}", file=sys.stderr)
            return 2
        seen.add(resolved)

    try:
        result = validate_path(source)
    except OSError as exc:
        print(f"Erro de entrada: não foi possível ler o arquivo: {exc}", file=sys.stderr)
        return 2

    if not args.quiet:
        print(render_text(result), end="")
    try:
        for output, renderer in outputs:
            if output is not None:
                output.write_text(renderer(result), encoding="utf-8", newline="")
                if not args.quiet:
                    print(f"relatório: {output}")
    except OSError as exc:
        print(f"Erro de entrada: não foi possível gravar relatório: {exc}", file=sys.stderr)
        return 2
    return 0 if result.valid else 1


if __name__ == "__main__":
    raise SystemExit(main())
