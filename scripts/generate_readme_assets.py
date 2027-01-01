#!/usr/bin/env python3
"""Gera as imagens do README a partir do demo real do projeto."""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "docs" / "assets"
SANS = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
SANS_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
MONO = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
MONO_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf"

INK = "#1c1f26"
MUTED = "#5b6472"
LINE = "#cbd5e1"
SOFT = "#f1f5f9"
RED = "#b91c1c"
GREEN = "#15803d"


def font(path: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(path, size)


def wrap(draw: ImageDraw.ImageDraw, text: str, fnt, width: int) -> list[str]:
    words, lines, current = text.split(), [], ""
    for word in words:
        trial = f"{current} {word}".strip()
        if draw.textlength(trial, font=fnt) <= width or not current:
            current = trial
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def report_image() -> None:
    data = json.loads((ROOT / "examples" / "demo-report.json").read_text(encoding="utf-8"))
    issues = data["issues"]
    width, margin = 1600, 56
    columns = [
        ("Linha", 90), ("Coluna", 100), ("Campo", 330),
        ("Esperado", 260), ("Encontrado", 300), ("Mensagem", 408),
    ]
    img = Image.new("RGB", (width, 1080), "white")
    d = ImageDraw.Draw(img)
    d.text((margin, 44), "CNAB Veritas", font=font(SANS_BOLD, 44), fill=INK)
    d.text((margin, 108), f"Arquivo: {data['file']}", font=font(MONO, 24), fill=MUTED)
    s = data["summary"]
    status = (f"Inválido — {s['records']} registros, {s['lotes']} lote, "
              f"{s['details']} detalhes, {s['errors']} erros, {s['warnings']} alertas.")
    d.text((margin, 152), status, font=font(SANS_BOLD, 27), fill=RED)

    y = 216
    x = margin
    d.rectangle([margin, y, width - margin, y + 52], fill=SOFT, outline=LINE)
    for title, w in columns:
        d.text((x + 14, y + 13), title, font=font(SANS_BOLD, 22), fill=INK)
        x += w
    y += 52
    body = font(SANS, 21)
    mono = font(MONO, 20)
    for issue in issues:
        cells = [
            (str(issue["line"]), body), (str(issue["column"]), body),
            (issue["field"], body), (issue["expected"], body),
            (issue["found"], mono), (issue["message"], body),
        ]
        wrapped = [wrap(d, text, fnt, w - 28) for (text, fnt), (_, w) in zip(cells, columns)]
        height = max(len(lines) for lines in wrapped) * 28 + 26
        d.rectangle([margin, y, width - margin, y + height], outline=LINE)
        x = margin
        for lines, (_, fnt), (_, w) in zip(wrapped, cells, columns):
            for i, line in enumerate(lines):
                d.text((x + 14, y + 13 + i * 28), line, font=fnt, fill=INK)
            x += w
            if x < width - margin:
                d.line([x, y, x, y + height], fill=LINE)
        y += height
    img.crop((0, 0, width, y + 48)).save(ASSETS / "relatorio-html.png")


def terminal_image() -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "cnab_veritas", "examples/retorno-com-erros.cnab"],
        cwd=ROOT, env={"PYTHONPATH": str(ROOT / "src"), "PATH": "/usr/bin:/bin"},
        capture_output=True, text=True,
    )
    lines = ["$ cnab-veritas examples/retorno-com-erros.cnab"]
    for line in proc.stdout.strip().splitlines():
        lines.extend(textwrap.wrap(line, 104, subsequent_indent="  ") or [""])
    lines.append(f"$ echo $?  →  {proc.returncode}")

    width, margin, line_h = 1500, 44, 34
    height = 92 + len(lines) * line_h + 36
    img = Image.new("RGB", (width, height), "#11141a")
    d = ImageDraw.Draw(img)
    for i, color in enumerate(["#e11d48", "#fbbf24", "#22c55e"]):
        d.ellipse([margin + i * 34, 30, margin + 18 + i * 34, 48], fill=color)
    d.text((margin + 122, 27), "terminal", font=font(MONO, 21), fill="#94a3b8")
    y = 84
    for line in lines:
        color = "#e2e8f0"
        if line.startswith("$"):
            color = "#7dd3fc"
        elif "inválido" in line or "[error]" in line:
            color = "#fda4af"
        d.text((margin, y), line, font=font(MONO, 22), fill=color)
        y += line_h
    img.save(ASSETS / "terminal.png")


def flow_image() -> None:
    width, height = 1600, 420
    img = Image.new("RGB", (width, height), "white")
    d = ImageDraw.Draw(img)
    boxes = [
        ("Arquivo CNAB 240", "remessa ou retorno\nregistros de 240 caracteres"),
        ("CNAB Veritas", "estrutura e ordem\ncontagens e somatórios"),
        ("Relatórios", "terminal · JSON\nHTML · CSV"),
        ("Decisão", "exit 0: segue\nexit 1: corrige antes"),
    ]
    box_w, box_h, gap, y = 330, 210, 64, 104
    x = (width - (box_w * 4 + gap * 3)) // 2
    for i, (title, detail) in enumerate(boxes):
        d.rounded_rectangle([x, y, x + box_w, y + box_h], radius=18,
                            fill=SOFT if i % 2 == 0 else "white", outline=LINE, width=2)
        tw = d.textlength(title, font=font(SANS_BOLD, 30))
        d.text((x + (box_w - tw) / 2, y + 38), title, font=font(SANS_BOLD, 30), fill=INK)
        for j, line in enumerate(detail.splitlines()):
            lw = d.textlength(line, font=font(SANS, 23))
            d.text((x + (box_w - lw) / 2, y + 104 + j * 36), line,
                   font=font(SANS, 23), fill=MUTED)
        if i < 3:
            ax, ay = x + box_w + 12, y + box_h // 2
            d.line([ax, ay, ax + gap - 24, ay], fill=INK, width=4)
            d.polygon([(ax + gap - 24, ay - 11), (ax + gap - 24, ay + 11),
                       (ax + gap - 4, ay)], fill=INK)
        x += box_w + gap
    img.save(ASSETS / "fluxo.png")


def main() -> None:
    ASSETS.mkdir(parents=True, exist_ok=True)
    report_image()
    terminal_image()
    flow_image()
    print("assets em", ASSETS)


if __name__ == "__main__":
    main()
