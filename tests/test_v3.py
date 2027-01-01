from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from cnab_veritas.anonymize import anonymize_bytes
from cnab_veritas.catalog import CATALOG, RULE_GROUPS
from cnab_veritas.cli import main
from cnab_veritas.config import RuleConfig, load_config, parse_config
from cnab_veritas.core import format_brl, validate_bytes
from cnab_veritas.report import render_html, render_json, render_sarif, render_text
from generate_examples import invalid_lines, valid_lines


def data(lines, newline="\n", final=True):
    return (newline.join(lines) + (newline if final else "")).encode("latin-1")


def replace(line, start, value):
    return line[: start - 1] + value + line[start - 1 + len(value):]


def cobranca_lines():
    lines = valid_lines()
    lines[1] = replace(lines[1], 10, "01")
    for index, amount in ((2, 10000), (3, 25050)):
        lines[index] = replace(lines[index], 14, "P")
        lines[index] = replace(lines[index], 85, f"{amount:015d}")
        lines[index] = replace(lines[index], 120, "0" * 15)
    trailer = lines[4]
    trailer = replace(trailer, 24, "000002")
    trailer = replace(trailer, 30, f"{35050:017d}")
    for start, width in ((47, 6), (53, 17), (70, 6), (76, 17), (93, 6), (99, 17)):
        trailer = replace(trailer, start, "0" * width)
    lines[4] = trailer
    return lines


class CatalogTests(unittest.TestCase):
    def test_catalog_covers_every_emitted_code(self):
        source = (Path(__file__).resolve().parents[1]
                  / "src" / "cnab_veritas" / "core.py").read_text()
        import re
        emitted = set(re.findall(r'issue\("([a-z_]+)"', source))
        self.assertEqual(emitted, set(CATALOG))
        for info in CATALOG.values():
            self.assertTrue(info.title and info.meaning and info.fix)
            self.assertIn(info.code, RULE_GROUPS[info.group])

    def test_explain_cli_text_json_list_and_unknown(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(main(["explain", "tamanho_linha"]), 0)
        self.assertIn("240 caracteres", out.getvalue())

        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(main(["explain", "--list", "--format", "json"]), 0)
        payload = json.loads(out.getvalue())
        self.assertEqual(len(payload["codes"]), len(CATALOG))

        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(main(["explain", "tamanho_linh"]), 2)
        self.assertIn("tamanho_linha", err.getvalue())


class ConfigTests(unittest.TestCase):
    def test_disable_code_and_group_suppresses_only_emission(self):
        lines = valid_lines()
        lines[0] = replace(lines[0], 103, " " * 30)
        lines[4] = replace(lines[4], 24, f"{1:018d}")
        config = parse_config(
            {"disabled_groups": ["avisos"],
             "rules": {"somatorio_lote_divergente": False}}, "teste")
        result = validate_bytes("x.cnab", data(lines), config=config)
        self.assertTrue(result.valid)
        self.assertEqual(result.summary["disabled_issues"], 2)
        self.assertEqual(result.summary["financial_summary"][0]["status"], "error")

    def test_rules_override_disabled_lists_and_cli_overrides_file(self):
        config = parse_config(
            {"disabled_groups": ["avisos"], "rules": {"avisos": True}}, "teste")
        self.assertEqual(config.disabled_groups, set())
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "retorno.cnab"
            source.write_bytes(data(invalid_lines()))
            cfg = root / "regras.json"
            cfg.write_text(json.dumps(
                {"disabled_codes": ["data_invalida", "sequencia_detalhe",
                                    "contagem_lote_divergente",
                                    "somatorio_lote_divergente",
                                    "tamanho_linha"]}))
            self.assertEqual(main([str(source), "--quiet",
                                   "--config", str(cfg)]), 0)
            self.assertEqual(main([str(source), "--quiet", "--config", str(cfg),
                                   "--enable", "tamanho_linha"]), 1)
            self.assertEqual(main([str(source), "--quiet",
                                   "--disable", "codificacao",
                                   "--disable", "contagens",
                                   "--disable", "somatorios",
                                   "--disable", "sequencias",
                                   "--disable", "campos"]), 0)

    def test_toml_and_invalid_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "regras.toml"
            cfg.write_text('disabled_groups = ["avisos"]\n\n[rules]\n'
                           'nome_banco_vazio = true\n')
            try:
                config = load_config(cfg)
            except ValueError as exc:  # Python 3.10 sem tomllib
                self.assertIn("3.11", str(exc))
            else:
                self.assertIn("avisos", config.disabled_groups)
                self.assertNotIn("nome_banco_vazio", config.disabled_codes)
        for bad in ({"rules": {"nada": False}},
                    {"disabled_codes": ["avisos"]},
                    {"disabled_groups": ["tamanho_linha"]},
                    {"rules": {"avisos": "nao"}},
                    {"outra": {}}):
            with self.assertRaises(ValueError):
                parse_config(bad, "teste")


class FinancialSummaryTests(unittest.TestCase):
    def test_payment_summary_values_and_formats(self):
        result = validate_bytes("x.cnab", data(valid_lines()))
        entry = result.summary["financial_summary"][0]
        self.assertEqual(entry["status"], "ok")
        self.assertEqual(entry["items"], 2)
        self.assertEqual(entry["calculated_cents"], 175050)
        self.assertEqual(entry["difference_cents"], 0)
        self.assertEqual(entry["min_cents"], 25050)
        self.assertEqual(entry["max_cents"], 150000)
        self.assertEqual(entry["average_cents"], 87525)
        self.assertEqual(entry["calculated_brl"], "R$ 1.750,50")
        self.assertIn("R$ 1.750,50", render_text(result))
        self.assertIn("Resumo financeiro por lote", render_html(result))
        self.assertEqual(json.loads(render_json(result))["schema_version"], "3.0")
        self.assertEqual(format_brl(-123456), "-R$ 1.234,56")

    def test_cobranca_summary_and_skipped_without_amounts(self):
        result = validate_bytes("x.cnab", data(cobranca_lines()))
        entry = result.summary["financial_summary"][0]
        self.assertEqual(entry["kind"], "cobranca_segmento_p")
        self.assertEqual(entry["calculated_titles"], 2)
        self.assertEqual(entry["calculated_cents"], 35050)

        lines = valid_lines()
        lines[2] = replace(lines[2], 14, "Z")
        lines[3] = replace(lines[3], 14, "Z")
        skipped = validate_bytes("x.cnab", data(lines))
        entry = skipped.summary["financial_summary"][0]
        self.assertEqual(entry["status"], "skipped")
        self.assertNotIn("calculated_cents", entry)
        self.assertIn("resumo financeiro pulado", render_text(skipped))


class AnonymizeTests(unittest.TestCase):
    def test_valid_file_stays_valid_and_sensitive_data_changes(self):
        original = data(valid_lines(), "\r\n")
        result = anonymize_bytes(original)
        self.assertTrue(validate_bytes("anon.cnab", result.data).valid)
        text = result.data.decode("latin-1")
        for secret in ("12345678000190", "EMPRESA EXEMPLO", "FORNECEDOR EXEMPLO",
                       "000000123456"):
            self.assertNotIn(secret, text)
        self.assertEqual([len(line) for line in text.splitlines()],
                         [240] * 6)
        self.assertEqual(result.report["validation_before"]["issue_codes"],
                         result.report["validation_after"]["issue_codes"])

    def test_invalid_file_keeps_same_issue_codes(self):
        result = anonymize_bytes(data(invalid_lines()))
        self.assertEqual(result.report["validation_before"]["issue_codes"],
                         result.report["validation_after"]["issue_codes"])
        self.assertIn("somatorio_lote_divergente",
                      result.report["validation_after"]["issue_codes"])

    def test_cobranca_totals_recalculated(self):
        result = anonymize_bytes(data(cobranca_lines()))
        checked = validate_bytes("anon.cnab", result.data)
        self.assertTrue(checked.valid, checked.issues)
        self.assertEqual(checked.summary["financial_summary"][0]["status"], "ok")

    def test_keep_bank_and_amounts(self):
        lines = valid_lines()
        for index in range(len(lines)):
            lines[index] = replace(lines[index], 1, "237")
        result = anonymize_bytes(data(lines), keep_bank=True, keep_amounts=True)
        text = result.data.decode("latin-1")
        self.assertTrue(all(line.startswith("237") for line in text.splitlines()))
        self.assertIn(f"{150000:015d}", text)
        self.assertTrue(validate_bytes("anon.cnab", result.data).valid)

    def test_bank_divergence_and_company_divergence_preserved(self):
        lines = valid_lines()
        lines[2] = replace(lines[2], 1, "237")
        lines[1] = replace(lines[1], 73, "OUTRA EMPRESA".ljust(30))
        result = anonymize_bytes(data(lines))
        codes = result.report["validation_after"]["issue_codes"]
        self.assertEqual(codes.get("banco_divergente"), 1)
        self.assertEqual(codes.get("empresa_divergente"), 1)

    def test_shape_issues_preserved(self):
        lines = valid_lines()
        lines[5] = lines[5][:200]
        raw = b"\xef\xbb\xbf" + data(lines[:3], "\r\n") + data(lines[3:], "\n", final=False)
        result = anonymize_bytes(raw)
        self.assertTrue(result.data.startswith(b"\xef\xbb\xbf"))
        self.assertFalse(result.data.endswith(b"\n"))
        self.assertEqual(result.report["validation_before"]["issue_codes"],
                         result.report["validation_after"]["issue_codes"])

    def test_cli_anonymize_report_and_overwrite_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "original.cnab"
            output = root / "anonimizado.cnab"
            report = root / "relatorio.json"
            source.write_bytes(data(valid_lines()))
            self.assertEqual(main(["anonymize", str(source), str(output),
                                   "--report", str(report), "--quiet"]), 0)
            self.assertTrue(validate_bytes("anon.cnab", output.read_bytes()).valid)
            self.assertEqual(json.loads(report.read_text())["records"], 6)
            self.assertEqual(main(["anonymize", str(source), str(source)]), 2)


class SarifCatalogTests(unittest.TestCase):
    def test_sarif_rules_have_help_from_catalog(self):
        result = validate_bytes("x.cnab", data(invalid_lines()))
        sarif = json.loads(render_sarif(result))
        rules = sarif["runs"][0]["tool"]["driver"]["rules"]
        self.assertTrue(all(rule["help"]["text"] for rule in rules))
        self.assertTrue(all(rule["properties"]["group"] for rule in rules))


if __name__ == "__main__":
    unittest.main()
