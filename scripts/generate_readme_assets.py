"""Gera as imagens do README a partir da saída real da ferramenta.

Requer Pillow (só para gerar os assets; a ferramenta em si não depende dele).
As imagens são renderizações fiéis do texto/relatório produzidos pelo código,
não capturas editadas à mão.
"""
from __future__ import annotations

import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from cnab_veritas.anonymize import anonymize_bytes  # noqa: E402
from cnab_veritas.catalog import CATALOG, explain_text  # noqa: E402
from cnab_veritas.core import validate_path  # noqa: E402
from cnab_veritas.diff import diff_bytes, render_diff_text  # noqa: E402
from cnab_veritas.report import render_text  # noqa: E402

FONT_DIR = Path("/usr/share/fonts/truetype/dejavu")
MONO = FONT_DIR / "DejaVuSansMono.ttf"
SANS = FONT_DIR / "DejaVuSans.ttf"
SANS_BOLD = FONT_DIR / "DejaVuSans-Bold.ttf"


def font(path: Path, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(path), size)


def terminal_image(title: str, command: str, output: str, path: Path) -> None:
    lines: list[str] = []
    for raw in (f"$ {command}\n" + output).splitlines():
        lines.extend(textwrap.wrap(raw, width=108, subsequent_indent="  ") or [""])
    mono = font(MONO, 15)
    line_h = 21
    width = 1180
    height = 64 + line_h * len(lines) + 24
    image = Image.new("RGB", (width, height), (17, 24, 39))
    draw = ImageDraw.Draw(image)
    draw.rectangle([0, 0, width, 44], fill=(31, 41, 55))
    for index, color in enumerate([(248, 113, 113), (251, 191, 36), (52, 211, 153)]):
        x = 18 + index * 26
        draw.ellipse([x, 15, x + 14, 29], fill=color)
    draw.text((110, 13), title, font=font(SANS, 15), fill=(229, 231, 235))
    y = 60
    for line in lines:
        color = (209, 250, 229) if line.startswith("$") else (229, 231, 235)
        if "[error]" in line or "inválido" in line or "problema novo" in line:
            color = (254, 202, 202)
        if "válido" in line and "inválido" not in line:
            color = (167, 243, 208)
        draw.text((22, y), line, font=mono, fill=color)
        y += line_h
    image.save(path)


def report_image(path: Path) -> None:
    result = validate_path(ROOT / "examples" / "retorno-com-erros.cnab")
    width, row_h = 1180, 34
    height = 150 + row_h * (len(result.issues) + 1) + 30
    image = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    draw.text((28, 24), "CNAB Veritas — relatório HTML", font=font(SANS_BOLD, 26),
              fill=(28, 31, 38))
    draw.text((28, 66),
              f"{result.file_name}: inválido · {result.summary['errors']} erros · "
              f"{result.summary['records']} registros · {result.summary['lotes']} lote",
              font=font(SANS, 17), fill=(185, 28, 28))
    columns = [(28, "Linha"), (110, "Coluna"), (200, "Campo"), (560, "Esperado"),
               (800, "Encontrado"), (980, "Código")]
    y = 110
    draw.rectangle([20, y - 6, width - 20, y + row_h - 6], fill=(241, 245, 249))
    for x, label in columns:
        draw.text((x, y), label, font=font(SANS_BOLD, 15), fill=(28, 31, 38))
    y += row_h
    for issue in result.issues:
        values = [str(issue.line), str(issue.column), issue.field[:38],
                  issue.expected[:24], issue.found[:20], issue.code]
        for (x, _), value in zip(columns, values):
            draw.text((x, y), value, font=font(SANS, 14), fill=(28, 31, 38))
        draw.line([20, y + row_h - 8, width - 20, y + row_h - 8],
                  fill=(203, 213, 225))
        y += row_h
    image.save(path)


def flow_image(path: Path) -> None:
    width, height = 1180, 300
    image = Image.new("RGB", (width, height), (248, 250, 252))
    draw = ImageDraw.Draw(image)
    draw.text((28, 24), "CNAB Veritas — fluxo", font=font(SANS_BOLD, 26),
              fill=(28, 31, 38))
    boxes = [
        ("Arquivo(s)\nCNAB 240", (219, 234, 254)),
        ("Validação\nestrutural", (220, 252, 231)),
        ("Regras + baseline\n(CI)", (254, 249, 195)),
        ("Relatórios\nJSON · HTML · CSV\nSARIF", (255, 237, 213)),
        ("Decisão\ncódigo de saída\n0 · 1 · 2", (254, 226, 226)),
    ]
    box_w, box_h, y = 196, 130, 110
    x = 28
    for index, (label, fill) in enumerate(boxes):
        draw.rounded_rectangle([x, y, x + box_w, y + box_h], radius=14,
                               fill=fill, outline=(100, 116, 139), width=2)
        lines = label.split("\n")
        text_y = y + (box_h - 24 * len(lines)) // 2
        for line in lines:
            text_w = draw.textlength(line, font=font(SANS_BOLD, 17))
            draw.text((x + (box_w - text_w) / 2, text_y), line,
                      font=font(SANS_BOLD, 17), fill=(28, 31, 38))
            text_y += 24
        if index < len(boxes) - 1:
            draw.line([x + box_w + 4, y + box_h // 2, x + box_w + 30, y + box_h // 2],
                      fill=(71, 85, 105), width=3)
            draw.polygon([(x + box_w + 30, y + box_h // 2),
                          (x + box_w + 18, y + box_h // 2 - 7),
                          (x + box_w + 18, y + box_h // 2 + 7)], fill=(71, 85, 105))
        x += box_w + 34
    image.save(path)


def main() -> None:
    assets = ROOT / "docs" / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    invalid = validate_path(ROOT / "examples" / "retorno-com-erros.cnab")
    terminal_image("terminal — validação com erros",
                   "cnab-veritas examples/retorno-com-erros.cnab",
                   render_text(invalid), assets / "terminal.png")
    diff = diff_bytes(
        "remessa-valida.cnab",
        (ROOT / "examples" / "remessa-valida.cnab").read_bytes(),
        "retorno-com-erros.cnab",
        (ROOT / "examples" / "retorno-com-erros.cnab").read_bytes(),
    )
    terminal_image("terminal — diff entre versões",
                   "cnab-veritas diff examples/remessa-valida.cnab "
                   "examples/retorno-com-erros.cnab",
                   render_diff_text(diff), assets / "diff.png")
    report_image(assets / "relatorio-html.png")
    flow_image(assets / "fluxo.png")
    anonymized = anonymize_bytes(
        (ROOT / "examples" / "retorno-com-erros.cnab").read_bytes())
    before = anonymized.report["validation_before"]
    after = anonymized.report["validation_after"]
    v3_output = (
        explain_text(CATALOG["somatorio_lote_divergente"])
        + "\n$ cnab-veritas anonymize retorno.cnab retorno-anonimizado.cnab\n"
        + f"anonimizado: retorno-anonimizado.cnab ({anonymized.report['records']} "
          f"registros; erros antes {before['errors']}, depois {after['errors']})\n"
        + "Confira o arquivo antes de enviar para suporte.\n\n"
        + render_text(invalid).splitlines()[3] + "\n"
    )
    terminal_image("terminal — explain, anonymize e resumo financeiro",
                   "cnab-veritas explain somatorio_lote_divergente",
                   v3_output, assets / "v3.png")
    # v4: teto de problemas guardados com totais exatos, saída real.
    capped = validate_path(ROOT / "examples" / "retorno-com-erros.cnab",
                           max_issues=2)
    v4_output = (
        render_text(capped)
        + "\nArquivo grande é lido em streaming: memória não cresce com o "
          "número de registros.\n"
    )
    terminal_image("terminal — teto de problemas guardados",
                   "cnab-veritas retorno.cnab --max-issues 2",
                   v4_output, assets / "v4.png")
    print("assets gerados em", assets)


if __name__ == "__main__":
    main()
