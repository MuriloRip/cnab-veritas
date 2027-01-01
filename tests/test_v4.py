"""v4: fuzzing/property, streaming e limites de memória."""
from __future__ import annotations

import io
import json
import random
import tempfile
import tracemalloc
import unittest
from pathlib import Path

from cnab_veritas.anonymize import anonymize_bytes, anonymize_path
from cnab_veritas.baseline import MAX_BASELINE_BYTES, load_baseline
from cnab_veritas.cli import main
from cnab_veritas.config import MAX_CONFIG_BYTES, load_config
from cnab_veritas.core import split_records, validate_bytes, validate_stream
from cnab_veritas.diff import MAX_DIFF_RECORDS, diff_bytes
from cnab_veritas.report import render_csv, render_html, render_json, render_sarif, render_text

ROOT = Path(__file__).resolve().parents[1]
VALID = (ROOT / "examples" / "remessa-valida.cnab").read_bytes()
INVALID = (ROOT / "examples" / "retorno-com-erros.cnab").read_bytes()


def mutate(rng: random.Random, seed: bytes) -> bytes:
    data = bytearray(seed)
    for _ in range(rng.randint(1, 40)):
        if not data:
            break
        pos = rng.randrange(len(data))
        op = rng.randrange(7)
        if op == 0:
            data[pos] = rng.randrange(256)
        elif op == 1:
            del data[pos:pos + rng.randint(1, 300)]
        elif op == 2:
            data[pos:pos] = bytes(rng.randrange(256)
                                  for _ in range(rng.randint(1, 300)))
        elif op == 3:
            data[pos:pos] = data[pos:pos + rng.randint(1, 500)] * rng.randint(2, 5)
        elif op == 4:
            data = data[:pos]
        elif op == 5:
            data[pos:pos + rng.randint(1, 241)] = b"9" * rng.randint(1, 241)
        else:
            data[pos] = rng.choice(b"\x00\t\r\x7f\xb2\xff")
    return bytes(data)


class FuzzTests(unittest.TestCase):
    def test_mutated_files_never_crash_any_entry_point(self):
        rng = random.Random(20270101)
        seeds = [VALID, INVALID, bytes(range(256)) * 4,
                 "ÿµß".encode("latin-1") * 100, b"\r", b"\r\r"]
        for index in range(1500):
            blob = mutate(rng, rng.choice(seeds))
            with self.subTest(index=index):
                result = validate_bytes("fuzz.cnab", blob,
                                        max_issues=rng.choice([0, 1, 5, 10000]))
                render_text([result])
                render_json([result])
                render_html([result])
                render_csv([result])
                render_sarif([result])
                self.assertEqual(
                    result.summary["errors"] + result.summary["warnings"],
                    len(result.issues) + result.issues_omitted)
                try:
                    anonymized = anonymize_bytes(
                        blob, keep_bank=bool(index % 2),
                        keep_amounts=bool(index % 3))
                except ValueError:
                    continue  # teto de registro documentado
                before = split_records(blob)
                after = split_records(anonymized.data)
                self.assertEqual(len(after), len(before))
                self.assertEqual([len(x) for x in after],
                                 [len(x) for x in before])
                diff_bytes("a.cnab", blob, "b.cnab", VALID)

    def test_anonymize_unicode_letters_do_not_crash_or_change_length(self):
        # ÿ/µ upper() sai do latin-1; ß upper() muda o comprimento.
        line = ("00100003" + "ÿµß" * 20).ljust(240).encode("latin-1") + b"\n"
        out = anonymize_bytes(line)
        self.assertEqual(len(split_records(out.data)[0]), 240)

    def test_anonymize_cr_at_eof_is_content(self):
        for blob in (b"\r", b"abc\r\r", b"abc\r"):
            out = anonymize_bytes(blob)
            self.assertEqual(len(split_records(out.data)),
                             len(split_records(blob)))
            self.assertEqual([len(x) for x in split_records(out.data)],
                             [len(x) for x in split_records(blob)])


class _TinyStream(io.RawIOBase):
    """Fluxo que devolve poucos bytes por leitura, forçando fronteiras."""

    def __init__(self, data: bytes, step: int = 7) -> None:
        self._data = data
        self._pos = 0
        self._step = step

    def readable(self) -> bool:
        return True

    def readinto(self, buffer) -> int:  # type: ignore[override]
        chunk = self._data[self._pos:self._pos + min(self._step, len(buffer))]
        buffer[:len(chunk)] = chunk
        self._pos += len(chunk)
        return len(chunk)


class StreamingTests(unittest.TestCase):
    def test_tiny_reads_match_whole_bytes(self):
        rng = random.Random(99)
        blobs = [VALID, INVALID, VALID.replace(b"\n", b"\r\n"),
                 b"\xef\xbb\xbf" + VALID, b"", b"\n", b"x" * 5000,
                 mutate(rng, VALID), mutate(rng, INVALID)]
        for blob in blobs:
            whole = validate_bytes("x.cnab", blob)
            streamed = validate_stream("x.cnab", _TinyStream(blob))
            self.assertEqual([i.to_dict() for i in streamed.issues],
                             [i.to_dict() for i in whole.issues])
            self.assertEqual(streamed.summary, whole.summary)

    def test_giant_single_line_is_counted_not_loaded(self):
        blob = b"x" * 2_000_000
        result = validate_bytes("gigante.cnab", blob)
        self.assertEqual(result.summary["records"], 1)
        tamanho = [i for i in result.issues if i.code == "tamanho_linha"]
        self.assertEqual(tamanho[0].found, "'2000000 caracteres'")

    def test_many_records_bounded_memory(self):
        lines = VALID.split(b"\n")
        header, lote_header, detail = lines[0], lines[1], lines[2]
        trailer_lote, trailer_file = lines[4], lines[5]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "grande.cnab"
            with path.open("wb") as handle:
                handle.write(header + b"\n" + lote_header + b"\n")
                for _ in range(120_000):
                    handle.write(detail + b"\n")
                handle.write(trailer_lote + b"\n" + trailer_file + b"\n")
            from cnab_veritas.core import validate_path
            tracemalloc.start()
            try:
                result = validate_path(path)
                peak = tracemalloc.get_traced_memory()[1]
            finally:
                tracemalloc.stop()
        self.assertEqual(result.summary["records"], 120_004)
        self.assertLess(peak, 20 * 1_048_576)


class LimitTests(unittest.TestCase):
    def test_max_issues_caps_storage_but_totals_stay_exact(self):
        result = validate_bytes("x.cnab", INVALID, max_issues=2)
        self.assertEqual(len(result.issues), 2)
        self.assertGreater(result.issues_omitted, 0)
        self.assertEqual(result.summary["errors"], 5)
        self.assertFalse(result.valid)
        self.assertIn("omitidos pelo teto", render_text(result))
        payload = json.loads(render_json(result))
        self.assertEqual(payload["schema_version"], "4.0")
        self.assertEqual(payload["summary"]["issues_omitted"],
                         result.issues_omitted)

    def test_max_issues_zero_is_unlimited_and_negative_rejected(self):
        result = validate_bytes("x.cnab", INVALID, max_issues=0)
        self.assertEqual(result.issues_omitted, 0)
        with self.assertRaises(ValueError):
            validate_bytes("x.cnab", INVALID, max_issues=-1)

    def test_baseline_refuses_truncated_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "retorno.cnab"
            source.write_bytes(INVALID)
            code = main([str(source), "--quiet", "--max-issues", "2",
                         "--write-baseline", str(Path(tmp) / "base.json")])
            self.assertEqual(code, 2)
            code = main([str(source), "--quiet", "--max-issues", "-1"])
            self.assertEqual(code, 2)

    def test_diff_record_cap_is_clear_error(self):
        blob = (b"x" * 240 + b"\n") * (MAX_DIFF_RECORDS + 1)
        with self.assertRaises(ValueError):
            diff_bytes("a.cnab", blob, "b.cnab", VALID)

    def test_config_and_baseline_size_caps(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "regras.json"
            config.write_bytes(b" " * (MAX_CONFIG_BYTES + 1))
            with self.assertRaises(ValueError):
                load_config(config)
            baseline = Path(tmp) / "base.json"
            with baseline.open("wb") as handle:
                handle.truncate(MAX_BASELINE_BYTES + 1)
            with self.assertRaises(ValueError):
                load_baseline(baseline)

    def test_anonymize_path_matches_bytes_and_guards_long_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "retorno.cnab"
            source.write_bytes(INVALID)
            destination = Path(tmp) / "anon.cnab"
            report = anonymize_path(source, destination)
            expected = anonymize_bytes(INVALID)
            self.assertEqual(destination.read_bytes(), expected.data)
            self.assertEqual(report, expected.report)

            source.write_bytes(b"x" * 9000 + b"\n")
            with self.assertRaises(ValueError):
                anonymize_path(source, destination)
            # Saída anterior não é substituída por parcial.
            self.assertEqual(destination.read_bytes(), expected.data)


if __name__ == "__main__":
    unittest.main()
