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

from cnab_veritas.baseline import apply_baseline, build_baseline
from cnab_veritas.cli import main
from cnab_veritas.core import validate_bytes
from cnab_veritas.diff import diff_bytes, render_diff_text
from cnab_veritas.report import (
    render_csv,
    render_html,
    render_json,
    render_sarif,
    render_text,
)
from generate_examples import invalid_lines, valid_lines


def data(lines, newline="\n", final=True):
    text = newline.join(lines) + (newline if final else "")
    return text.encode("latin-1")


def codes(lines):
    return {i.code for i in validate_bytes("teste.cnab", data(lines)).issues}


def replace(line, start, value):
    return line[: start - 1] + value + line[start - 1 + len(value):]


class CoreCompatTests(unittest.TestCase):
    """Comportamento herdado da v1.0.0."""

    def test_valid_payment_file(self):
        result = validate_bytes("remessa.cnab", data(valid_lines(), "\r\n"))
        self.assertTrue(result.valid, result.issues)
        self.assertEqual(result.issues, [])
        self.assertEqual(result.summary["direction"], "remessa")
        self.assertEqual(result.summary["sum_checks"][0]["status"], "ok")

    def test_empty_and_shape(self):
        self.assertIn("arquivo_vazio",
                      {i.code for i in validate_bytes("x.cnab", b"").issues})
        lines = valid_lines()
        lines[2] = lines[2][:239]
        lines[3] = replace(lines[3], 50, "\t")
        self.assertTrue({"tamanho_linha", "caractere_controle"} <= codes(lines))

    def test_structure_and_sequences(self):
        self.assertIn("header_arquivo_ausente", codes(valid_lines()[1:]))
        self.assertIn("trailer_arquivo_ausente", codes(valid_lines()[:-1]))
        lines = valid_lines()
        lines[3] = replace(lines[3], 9, "00003")
        lines[2] = replace(lines[2], 14, "1")
        lines[2] = replace(lines[2], 1, "237")
        found = codes(lines)
        self.assertTrue({"sequencia_detalhe", "segmento_invalido",
                         "banco_divergente"} <= found)

    def test_header_fields_and_counts(self):
        lines = valid_lines()
        lines[0] = replace(lines[0], 143, "9")
        lines[0] = replace(lines[0], 144, "31022027")
        lines[4] = replace(lines[4], 18, "000099")
        lines[5] = replace(lines[5], 24, "000099")
        found = codes(lines)
        self.assertTrue({"valor_nao_permitido", "data_invalida",
                         "contagem_lote_divergente",
                         "contagem_registros_divergente"} <= found)

    def test_payment_sum_and_unknown_segment_skip(self):
        lines = valid_lines()
        lines[4] = replace(lines[4], 24, f"{1:018d}")
        self.assertIn("somatorio_lote_divergente", codes(lines))
        lines = valid_lines()
        lines[2] = replace(lines[2], 14, "Z")
        lines[3] = replace(lines[3], 14, "Z")
        result = validate_bytes("x.cnab", data(lines))
        self.assertEqual(result.summary["sum_checks"][0]["status"], "skipped")

    def test_invalid_example(self):
        result = validate_bytes("retorno.cnab", data(invalid_lines()))
        self.assertFalse(result.valid)
        self.assertEqual(result.summary["direction"], "retorno")
        self.assertGreaterEqual(result.summary["errors"], 5)


class NewValidationTests(unittest.TestCase):
    """Validações novas da v2 (ver AUDIT.md)."""

    def test_unicode_digit_does_not_crash(self):
        # '²' (latin-1 0xB2): str.isdigit() é True, int() levanta ValueError.
        lines = valid_lines()
        lines[0] = replace(lines[0], 158, "00000²")
        result = validate_bytes("x.cnab", data(lines))
        self.assertIn("campo_nao_numerico", {i.code for i in result.issues})

    def test_bom_detected(self):
        result = validate_bytes("x.cnab", b"\xef\xbb\xbf" + data(valid_lines()))
        self.assertIn("bom_detectado", {i.code for i in result.issues})

    def test_mixed_endings_and_missing_final_newline_are_warnings(self):
        raw = data(valid_lines()[:3], "\r\n") + data(valid_lines()[3:], "\n", final=False)
        result = validate_bytes("x.cnab", raw)
        found = {i.code: i.severity for i in result.issues}
        self.assertEqual(found.get("quebra_linha_mista"), "warning")
        self.assertEqual(found.get("sem_quebra_final"), "warning")
        self.assertTrue(result.valid)

    def test_company_block_consistency(self):
        lines = valid_lines()
        lines[1] = replace(lines[1], 19, "99999999000190")
        lines[1] = replace(lines[1], 73, "OUTRA EMPRESA".ljust(30))
        found = [i for i in validate_bytes("x.cnab", data(lines)).issues
                 if i.code == "empresa_divergente"]
        self.assertEqual(len(found), 2)

    def test_bank_name_empty_warning(self):
        lines = valid_lines()
        lines[0] = replace(lines[0], 103, " " * 30)
        result = validate_bytes("x.cnab", data(lines))
        self.assertIn("nome_banco_vazio", {i.code for i in result.issues})
        self.assertTrue(result.valid)


class ReportTests(unittest.TestCase):
    def test_sarif_shape(self):
        result = validate_bytes("retorno.cnab", data(invalid_lines()))
        sarif = json.loads(render_sarif(result))
        self.assertEqual(sarif["version"], "2.1.0")
        run = sarif["runs"][0]
        self.assertEqual(run["tool"]["driver"]["name"], "cnab-veritas")
        self.assertEqual(len(run["results"]), len(result.issues))
        first = run["results"][0]
        region = first["locations"][0]["physicalLocation"]["region"]
        self.assertGreaterEqual(region["startLine"], 1)
        self.assertIn("cnabVeritasFingerprint/v1", first["partialFingerprints"])
        rule_ids = {r["id"] for r in run["tool"]["driver"]["rules"]}
        self.assertTrue(all(r["ruleId"] in rule_ids for r in run["results"]))

    def test_csv_has_file_column_and_sanitizes_formula(self):
        result = validate_bytes("=cmd.cnab", data(invalid_lines()))
        rows = list(csv.DictReader(io.StringIO(render_csv(result))))
        self.assertTrue(rows)
        self.assertEqual(rows[0]["file"], "'=cmd.cnab")

    def test_batch_json_and_html(self):
        results = [validate_bytes("a.cnab", data(valid_lines())),
                   validate_bytes("b.cnab", data(invalid_lines()))]
        payload = json.loads(render_json(results))
        self.assertFalse(payload["valid"])
        self.assertEqual(len(payload["files"]), 2)
        page = render_html(results)
        self.assertIn("a.cnab", page)
        self.assertIn("b.cnab", page)
        self.assertIn("suprimidos pela baseline", render_text(results))


class BaselineTests(unittest.TestCase):
    def test_baseline_suppresses_known_and_flags_new_and_stale(self):
        result = validate_bytes("retorno.cnab", data(invalid_lines()))
        baseline = build_baseline([result])
        fresh = validate_bytes("retorno.cnab", data(invalid_lines()))
        stale = apply_baseline([fresh], baseline["entries"])
        self.assertTrue(fresh.valid)
        self.assertEqual(fresh.issues, [])
        self.assertGreater(len(fresh.suppressed_issues), 0)
        self.assertEqual(stale, [])

        fixed = validate_bytes("retorno.cnab", data(valid_lines()))
        stale = apply_baseline([fixed], baseline["entries"])
        self.assertEqual(len(stale), len(baseline["entries"]))

    def test_baseline_survives_line_shift_but_not_extra_occurrence(self):
        result = validate_bytes("x.cnab", data(invalid_lines()))
        baseline = build_baseline([result])
        shifted = validate_bytes("x.cnab", data(invalid_lines()))
        for issue in shifted.issues:
            object.__setattr__(issue, "line", issue.line + 10)
        apply_baseline([shifted], baseline["entries"])
        self.assertEqual(shifted.issues, [])


class DiffTests(unittest.TestCase):
    def test_identical(self):
        diff = diff_bytes("a.cnab", data(valid_lines()), "b.cnab", data(valid_lines()))
        self.assertTrue(diff["identical"])
        self.assertEqual(diff["summary"]["changed"], 0)

    def test_changed_record_ranges_and_issue_delta(self):
        diff = diff_bytes("antes.cnab", data(valid_lines()),
                          "depois.cnab", data(invalid_lines()))
        self.assertFalse(diff["identical"])
        self.assertGreaterEqual(diff["summary"]["changed"], 3)
        self.assertGreater(diff["summary"]["new_issues"], 0)
        self.assertEqual(diff["summary"]["resolved_issues"], 0)
        text = render_diff_text(diff)
        self.assertIn("colunas", text)
        self.assertIn("problema novo", text)

    def test_added_and_removed_records(self):
        old = valid_lines()
        new = valid_lines()
        del new[3]
        diff = diff_bytes("a.cnab", data(old), "b.cnab", data(new))
        self.assertEqual(diff["summary"]["removed"], 1)
        self.assertEqual(diff["summary"]["new_records"], 5)


class CliTests(unittest.TestCase):
    def test_batch_baseline_sarif_and_diff_flow(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            good = root / "boa.cnab"
            good.write_bytes(data(valid_lines()))
            bad = root / "ruim.cnab"
            bad.write_bytes(data(invalid_lines()))

            # Lote: um válido + um inválido => 1, com SARIF agregado.
            sarif = root / "r.sarif"
            self.assertEqual(main([str(good), str(bad), "--quiet",
                                   "--sarif", str(sarif)]), 1)
            self.assertTrue(sarif.exists())

            # Diretório com padrão.
            self.assertEqual(main([str(root), "--quiet"]), 1)

            # Baseline: grava (0), reaplica (0), stale com fail (1).
            baseline = root / "baseline.json"
            self.assertEqual(main([str(bad), "--quiet",
                                   "--write-baseline", str(baseline)]), 0)
            self.assertEqual(main([str(bad), "--quiet",
                                   "--baseline", str(baseline)]), 0)
            self.assertEqual(main([str(good), "--quiet", "--baseline", str(baseline),
                                   "--fail-on-stale-baseline"]), 1)

            # Diff: idêntico 0, diferente 1.
            self.assertEqual(main(["diff", str(good), str(good), "--quiet"]), 0)
            diff_json = root / "diff.json"
            self.assertEqual(main(["diff", str(good), str(bad), "--quiet",
                                   "--json", str(diff_json)]), 1)
            self.assertIn("changes", json.loads(diff_json.read_text()))

            # Erros de uso preservados da v1.
            self.assertEqual(main([str(root / "nao-existe.cnab")]), 2)
            self.assertEqual(main([str(good), "--json", str(good)]), 2)
            self.assertEqual(main([str(good), "--baseline", str(baseline),
                                   "--write-baseline", str(root / "b2.json")]), 2)


if __name__ == "__main__":
    unittest.main()
