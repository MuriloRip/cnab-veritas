from __future__ import annotations

import csv
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from cnab_veritas.cli import main
from cnab_veritas.core import validate_bytes
from cnab_veritas.report import render_csv, render_html, render_json, render_text
from generate_examples import invalid_lines, valid_lines


def data(lines: list[str], newline: str = "\n", final: bool = True) -> bytes:
    text = newline.join(lines) + (newline if final else "")
    return text.encode("latin-1")


def codes(lines: list[str]) -> set[str]:
    return {issue.code for issue in validate_bytes("teste.cnab", data(lines)).issues}


def replace(line: str, start: int, value: str) -> str:
    return line[: start - 1] + value + line[start - 1 + len(value) :]


class CoreTests(unittest.TestCase):
    def test_valid_payment_file(self) -> None:
        result = validate_bytes("remessa.cnab", data(valid_lines(), "\r\n"))
        self.assertTrue(result.valid, result.issues)
        self.assertEqual(result.summary["direction"], "remessa")
        self.assertEqual(result.summary["sum_checks"][0]["status"], "ok")

    def test_no_final_newline(self) -> None:
        self.assertTrue(validate_bytes("x.cnab", data(valid_lines(), final=False)).valid)

    def test_empty_file(self) -> None:
        result = validate_bytes("x.cnab", b"")
        self.assertFalse(result.valid)
        self.assertIn("arquivo_vazio", {i.code for i in result.issues})

    def test_short_and_long_lines(self) -> None:
        lines = valid_lines()
        lines[2] = lines[2][:239]
        lines[3] += "X"
        self.assertIn("tamanho_linha", codes(lines))

    def test_control_character(self) -> None:
        lines = valid_lines()
        lines[2] = replace(lines[2], 50, "\t")
        self.assertIn("caractere_controle", codes(lines))

    def test_bank_mismatch(self) -> None:
        lines = valid_lines()
        lines[2] = replace(lines[2], 1, "237")
        self.assertIn("banco_divergente", codes(lines))

    def test_missing_header_and_trailer(self) -> None:
        self.assertIn("header_arquivo_ausente", codes(valid_lines()[1:]))
        self.assertIn("trailer_arquivo_ausente", codes(valid_lines()[:-1]))

    def test_detail_outside_lote(self) -> None:
        lines = valid_lines()
        del lines[1]
        self.assertIn("detalhe_fora_de_lote", codes(lines))

    def test_missing_lote_trailer(self) -> None:
        lines = valid_lines()
        del lines[4]
        lines[4] = replace(lines[4], 24, "000005")
        self.assertIn("trailer_lote_ausente", codes(lines))

    def test_lote_sequence_and_match(self) -> None:
        lines = valid_lines()
        lines[1] = replace(lines[1], 4, "0002")
        found = codes(lines)
        self.assertIn("sequencia_lote", found)
        self.assertIn("lote_divergente", found)

    def test_detail_sequence(self) -> None:
        lines = valid_lines()
        lines[3] = replace(lines[3], 9, "00003")
        self.assertIn("sequencia_detalhe", codes(lines))

    def test_segment_must_be_letter(self) -> None:
        lines = valid_lines()
        lines[2] = replace(lines[2], 14, "1")
        self.assertIn("segmento_invalido", codes(lines))

    def test_header_fields(self) -> None:
        lines = valid_lines()
        lines[0] = replace(lines[0], 9, "X")
        lines[0] = replace(lines[0], 143, "9")
        lines[0] = replace(lines[0], 144, "31022027")
        lines[0] = replace(lines[0], 152, "256100")
        found = codes(lines)
        self.assertTrue(
            {"campo_reservado_preenchido", "valor_nao_permitido", "data_invalida", "hora_invalida"}
            <= found
        )

    def test_trailer_counts(self) -> None:
        lines = valid_lines()
        lines[4] = replace(lines[4], 18, "000099")
        lines[5] = replace(lines[5], 18, "000002")
        lines[5] = replace(lines[5], 24, "000099")
        found = codes(lines)
        self.assertTrue(
            {"contagem_lote_divergente", "contagem_lotes_divergente",
             "contagem_registros_divergente"} <= found
        )

    def test_payment_sum_mismatch(self) -> None:
        lines = valid_lines()
        lines[4] = replace(lines[4], 24, f"{1:018d}")
        self.assertIn("somatorio_lote_divergente", codes(lines))

    def test_unknown_segment_skips_sum(self) -> None:
        lines = valid_lines()
        lines[2] = replace(lines[2], 14, "Z")
        lines[3] = replace(lines[3], 14, "Z")
        result = validate_bytes("x.cnab", data(lines))
        self.assertEqual(result.summary["sum_checks"][0]["status"], "skipped")

    def test_cobranca_sum_and_count(self) -> None:
        lines = valid_lines()
        lines[1] = replace(lines[1], 9, "R")
        lines[1] = replace(lines[1], 10, "01")
        for index in (2, 3):
            lines[index] = replace(lines[index], 14, "P")
            amount = 150000 if index == 2 else 25050
            lines[index] = replace(lines[index], 85, f"{amount:015d}")
        trailer = [" "] * 240
        trailer[0:3] = "001"
        trailer[3:7] = "0001"
        trailer[7] = "5"
        trailer[17:23] = "000004"
        trailer[23:29] = "000002"
        trailer[29:46] = f"{175050:017d}"
        for start, end in ((47, 52), (70, 75), (93, 98)):
            trailer[start - 1 : end] = "000000"
        for start, end in ((53, 69), (76, 92), (99, 115)):
            trailer[start - 1 : end] = f"{0:017d}"
        lines[4] = "".join(trailer)
        result = validate_bytes("cobranca.cnab", data(lines))
        self.assertTrue(result.valid, result.issues)
        self.assertEqual(result.summary["sum_checks"][0]["kind"], "cobranca_segmento_p")

    def test_invalid_example_has_line_column_field(self) -> None:
        result = validate_bytes("retorno.cnab", data(invalid_lines()))
        self.assertFalse(result.valid)
        self.assertTrue(all(i.line >= 1 and i.column >= 1 and i.field for i in result.issues))
        self.assertEqual(result.summary["direction"], "retorno")


class ReportAndCliTests(unittest.TestCase):
    def test_reports(self) -> None:
        result = validate_bytes("retorno.cnab", data(invalid_lines()))
        self.assertIn("linha 1, coluna 144", render_text(result))
        payload = json.loads(render_json(result))
        self.assertFalse(payload["valid"])
        self.assertEqual(payload["file"], "retorno.cnab")
        rows = list(csv.DictReader(io.StringIO(render_csv(result))))
        self.assertGreaterEqual(len(rows), 5)
        self.assertIn("<table>", render_html(result))

    def test_html_escapes_file_name(self) -> None:
        result = validate_bytes("<script>.cnab", data(valid_lines()))
        self.assertNotIn("<script>.cnab", render_html(result))

    def test_cli_exit_codes_and_outputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            good = root / "boa.cnab"
            good.write_bytes(data(valid_lines()))
            bad = root / "ruim.cnab"
            bad.write_bytes(data(invalid_lines()))
            self.assertEqual(main([str(good), "--quiet", "--json", str(root / "r.json")]), 0)
            self.assertTrue((root / "r.json").exists())
            self.assertEqual(main([str(bad), "--quiet"]), 1)
            self.assertEqual(main([str(root / "nao-existe.cnab")]), 2)
            self.assertEqual(main([str(good), "--json", str(good)]), 2)
            same = root / "mesmo.out"
            self.assertEqual(main([str(good), "--json", str(same), "--csv", str(same)]), 2)
            self.assertEqual(
                main([str(good), "--html", str(root / "sem-dir" / "r.html")]), 2
            )


if __name__ == "__main__":
    unittest.main()
