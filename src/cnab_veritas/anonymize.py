"""Anonimização de arquivo CNAB 240 para mandar para suporte.

Objetivo: tirar dado pessoal/financeiro identificável sem destruir o que o
suporte precisa reproduzir — mesmo número de registros, mesmo comprimento,
mesmas classes de caractere (dígito continua dígito, letra continua letra),
mesma estrutura, mesmas contagens e os mesmos problemas estruturais.

Como funciona, sem inventar layout bancário:

- Posições estruturais conhecidas são preservadas: lote, tipo de registro,
  sequencial do detalhe, segmento, serviço/operação/layout do header de lote,
  direção remessa/retorno, data/hora de geração e contagens dos trailers.
- Bloco de empresa (inscrição, agência, conta, nome) vira valor fictício
  consistente: o mesmo original vira o mesmo fictício em todos os headers,
  então ``empresa_divergente`` continua divergente e bloco consistente
  continua consistente.
- O resto de cada registro é transformado por sequências: cada sequência de
  dígitos vira dígitos derivados de hash da sequência original (mesma
  sequência, mesmo resultado; comprimento igual) e cada sequência de letras
  vira letras maiúsculas derivadas de hash. Espaços e pontuação ficam.
- Valores dos somatórios seguros (pagamento segmento A, cobrança serviço 01
  segmento P) viram valores fictícios e o trailer é recalculado, então um
  arquivo que validava continua validando e um somatório que divergia
  continua divergindo pela mesma diferença? Não: a diferença original não é
  preservada, só o fato de divergir — ver ``--keep-amounts`` para manter os
  valores reais quando o suporte precisa deles.
- Código do banco vira ``001`` por padrão (``--keep-bank`` mantém), sempre
  consistente entre registros; banco divergente continua divergente porque
  códigos diferentes viram fictícios diferentes.
- Quebras de linha (LF/CRLF/mistas), ausência de quebra final, BOM e
  registros curtos/longos são preservados: o problema que você quer mostrar
  ao suporte continua lá.

Limite honesto: isto reduz exposição, não é garantia formal de anonimização.
Campo específico de banco que codifique dado em pontuação/espaços, ou valor
que precise continuar exato, pode escapar. Confira o arquivo gerado antes de
enviar, como conferiria qualquer anexo.
"""
from __future__ import annotations

import hashlib
import os
import string
import tempfile
from dataclasses import dataclass, field

from pathlib import Path

from .core import (
    _is_ascii_digits,
    iter_raw_records,
    split_records,
    validate_bytes,
    validate_path,
)

DIGITS = "0123456789"
LETTERS = string.ascii_uppercase


def _derived(value: str, alphabet: str, salt: str) -> str:
    """Texto fictício determinístico, mesmo comprimento e alfabeto."""
    out: list[str] = []
    counter = 0
    while len(out) < len(value):
        digest = hashlib.sha256(
            f"cnab-veritas-anon|{salt}|{counter}|{value}".encode("utf-8")
        ).digest()
        out.extend(alphabet[byte % len(alphabet)] for byte in digest)
        counter += 1
    return "".join(out[: len(value)])


def _fake_digits(value: str, salt: str) -> str:
    if not value.strip("0"):
        return value  # zeros de preenchimento continuam zeros
    fake = _derived(value, DIGITS, salt)
    return fake if fake.strip("0") else "0" * (len(value) - 1) + "1"


def _fake_letters(value: str, salt: str) -> str:
    # upper() de ÿ/µ/ß sai do latin-1 ou muda o comprimento (ß -> SS);
    # normaliza só caractere cuja maiúscula tem 1 caractere.
    normalized = "".join(
        char.upper() if len(char.upper()) == 1 else char for char in value)
    return _derived(normalized, LETTERS, salt)


def _transform_runs(text: str, salt: str) -> str:
    """Transforma sequências de dígitos/letras preservando o resto."""
    out: list[str] = []
    index = 0
    while index < len(text):
        char = text[index]
        if char in DIGITS:
            end = index
            while end < len(text) and text[end] in DIGITS:
                end += 1
            out.append(_fake_digits(text[index:end], salt))
            index = end
        elif char.isalpha():
            end = index
            while end < len(text) and text[end].isalpha():
                end += 1
            out.append(_fake_letters(text[index:end], salt))
            index = end
        else:
            out.append(char)
            index += 1
    return "".join(out)


def _replace(line: str, start: int, value: str) -> str:
    """Substitui a partir da posição 1-based, sem mudar o comprimento."""
    if start > len(line):
        return line
    value = value[: len(line) - start + 1]
    return line[: start - 1] + value + line[start - 1 + len(value):]


def _field(line: str, start: int, end: int) -> str:
    return line.ljust(240)[start - 1 : end]


@dataclass
class AnonymizeResult:
    data: bytes
    report: dict[str, object] = field(default_factory=dict)


@dataclass
class _LoteState:
    service: str = ""
    segments: list[str] = field(default_factory=list)
    detail_indexes: list[int] = field(default_factory=list)
    trailer_index: int | None = None


MAX_ANONYMIZE_RECORD = 8192
_COMPANY_CACHE_LIMIT = 10_000


class _Transformer:
    """Transformação registro a registro, sem guardar o arquivo.

    Valores fictícios são determinísticos a partir do original, então o
    cache de empresa é só otimização e tem teto; o mapa de bancos é
    limitado pelos 1.000 códigos de 3 dígitos possíveis.
    """

    def __init__(self, keep_bank: bool = False) -> None:
        self.keep_bank = keep_bank
        self.bank_map: dict[str, str] = {}
        self.company_cache: dict[tuple[int, int, str], str] = {}
        self.replaced = {"company_fields": 0, "detail_payloads": 0,
                         "amounts": 0}

    def fake_bank(self, code: str) -> str:
        if self.keep_bank or not _is_ascii_digits(code):
            return code
        if code not in self.bank_map:
            self.bank_map[code] = f"{len(self.bank_map) + 1:03d}"
        return self.bank_map[code]

    def fake_company(self, start: int, end: int, value: str) -> str:
        key = (start, end, value)
        cached = self.company_cache.get(key)
        if cached is not None:
            return cached
        if start == 73:  # nome da empresa
            label = "EMPRESA ANONIMIZADA " + _fake_letters(
                value.strip(), "company-name")[:6]
            result = (label.ljust(end - start + 1)[: end - start + 1]
                      if value.strip() else value)
        else:
            result = _fake_digits(value, f"company-{start}")
        if len(self.company_cache) >= _COMPANY_CACHE_LIMIT:
            self.company_cache.clear()
        self.company_cache[key] = result
        return result

    def transform(self, line: str) -> str:
        """Cópia fictícia do registro, sem mexer em valores/totais seguros."""
        record_type = _field(line, 8, 8)
        new = _replace(line, 1, self.fake_bank(_field(line, 1, 3)))
        if record_type in ("0", "1"):
            for start, end in ((19, 32), (53, 57), (59, 70), (73, 102)):
                value = _field(line, start, end)
                new = _replace(new, start, self.fake_company(start, end, value))
                self.replaced["company_fields"] += 1
            new = _replace(new, 33, _transform_runs(_field(line, 33, 52),
                                                    "company-extra"))
            new = _replace(new, 58, _transform_runs(_field(line, 58, 58),
                                                    "agency-dv"))
            new = _replace(new, 71, _transform_runs(_field(line, 71, 72),
                                                    "account-dv"))
            if record_type == "0":
                if _field(line, 103, 132).strip():
                    new = _replace(new, 103, "BANCO".ljust(30))
                new = _replace(new, 158, _fake_digits(_field(line, 158, 163),
                                                      "file-seq"))
                new = _replace(new, 167, _transform_runs(_field(line, 167, 211),
                                                         "header-file"))
            else:
                new = _replace(new, 103, _transform_runs(_field(line, 103, 222),
                                                         "header-lote"))
                new = _replace(new, 231, _transform_runs(_field(line, 231, 240),
                                                         "header-lote-tail"))
        elif record_type == "3":
            new = _replace(new, 15, _transform_runs(line[14:], "detail"))
            self.replaced["detail_payloads"] += 1
        elif record_type == "5":
            new = _replace(new, 24, _transform_runs(line[23:], "trailer-lote"))
        elif record_type == "9":
            new = _replace(new, 30, _transform_runs(line[29:], "trailer-file"))
        else:
            new = _replace(new, 9, _transform_runs(line[8:], "unknown"))
        return new


def _report(records: int, keep_bank: bool, keep_amounts: bool,
            replaced: dict[str, int], before, after) -> dict[str, object]:
    def section(result) -> dict[str, object]:
        counts: dict[str, int] = {}
        for issue in result.issues:
            counts[issue.code] = counts.get(issue.code, 0) + 1
        return {
            "valid": result.valid,
            "errors": result.summary["errors"],
            "warnings": result.summary["warnings"],
            "issue_codes": dict(sorted(counts.items())),
            "issues_omitted": result.issues_omitted,
        }

    return {
        "tool": "cnab-veritas",
        "records": records,
        "keep_bank": keep_bank,
        "keep_amounts": keep_amounts,
        "replaced": replaced,
        "validation_before": section(before),
        "validation_after": section(after),
        "note": (
            "Estrutura, comprimentos, classes de caractere, contagens e "
            "problemas estruturais são preservados. Confira o arquivo antes "
            "de enviar: campo específico de banco pode codificar dado de "
            "forma que esta transformação não reconhece."),
    }



def anonymize_bytes(data: bytes, *, keep_bank: bool = False,
                    keep_amounts: bool = False) -> AnonymizeResult:
    bom = data.startswith(b"\xef\xbb\xbf")
    body = data[3:] if bom else data
    # Quebras por registro, para preservar LF/CRLF/mista e falta de final.
    raw_lines = body.split(b"\n")
    endings: list[bytes] = []
    if raw_lines and raw_lines[-1] == b"":
        raw_lines.pop()
        final_newline = True
    else:
        final_newline = False
    lines: list[str] = []
    for index, raw in enumerate(raw_lines):
        is_last_without_newline = index == len(raw_lines) - 1 and not final_newline
        if raw.endswith(b"\r") and not is_last_without_newline:
            endings.append(b"\r\n")
            raw = raw[:-1]
        elif is_last_without_newline:
            # \r final sem \n é conteúdo, não quebra: preservar o byte.
            endings.append(b"")
        else:
            endings.append(b"\n")
        lines.append(raw.decode("latin-1"))

    for raw in raw_lines:
        if len(raw) > MAX_ANONYMIZE_RECORD + 1:
            raise ValueError(
                f"registro passa de {MAX_ANONYMIZE_RECORD} bytes; "
                "acima do limite para anonimização")
    before = validate_bytes("original.cnab", data)

    transformer = _Transformer(keep_bank=keep_bank)
    replaced = transformer.replaced
    lotes: list[_LoteState] = []
    current: _LoteState | None = None
    out_lines: list[str] = []
    for line in lines:
        record_type = _field(line, 8, 8)
        if record_type == "1":
            current = _LoteState(service=_field(line, 10, 11))
            lotes.append(current)
        elif record_type == "3" and current is not None:
            current.segments.append(_field(line, 14, 14))
            current.detail_indexes.append(len(out_lines))
        elif record_type == "5" and current is not None:
            current.trailer_index = len(out_lines)
            current = None
        out_lines.append(transformer.transform(line))

    if keep_amounts:
        _restore_amounts(lines, out_lines, lotes)
    else:
        _recalculate_totals(lines, out_lines, lotes, replaced)

    rebuilt = b"".join(
        line.encode("latin-1") + ending
        for line, ending in zip(out_lines, endings)
    )
    if bom:
        rebuilt = b"\xef\xbb\xbf" + rebuilt
    after = validate_bytes("anonimizado.cnab", rebuilt)

    report = _report(len(lines), keep_bank, keep_amounts, replaced,
                     before, after)
    return AnonymizeResult(data=rebuilt, report=report)


def _amount_positions(lote: _LoteState) -> tuple[str, int, int] | None:
    """(segmento, início, fim) do valor, só nos casos seguros do validador."""
    if lote.service == "01" and "P" in lote.segments:
        return ("P", 85, 99)
    if "A" in lote.segments and "P" not in lote.segments:
        return ("A", 120, 134)
    return None


def _recalculate_totals(original: list[str], out: list[str],
                        lotes: list[_LoteState],
                        replaced: dict[str, int]) -> None:
    for lote in lotes:
        spec = _amount_positions(lote)
        if spec is None or lote.trailer_index is None:
            continue
        segment, start, end = spec
        total = 0
        count = 0
        for index in lote.detail_indexes:
            if _field(original[index], 14, 14) != segment:
                continue
            raw_amount = _field(original[index], start, end)
            if not _is_ascii_digits(raw_amount):
                continue  # campo inválido continua inválido após transformar
            fake = _fake_amount(raw_amount)
            total += fake
            count += 1
            out[index] = _replace(out[index], start,
                                  f"{fake:0{end - start + 1}d}")
            replaced["amounts"] += 1
        trailer = out[lote.trailer_index]
        original_trailer = original[lote.trailer_index]
        if segment == "A":
            declared_raw = _field(original_trailer, 24, 41)
            if _is_ascii_digits(declared_raw):
                # Preserva divergir/conferir, sem preservar a diferença.
                declared = total if int(declared_raw) == _original_total(
                    original, lote, segment, start, end) else total + 1
                trailer = _replace(trailer, 24, f"{declared:018d}")
        else:
            original_count = sum(
                int(_field(original_trailer, s, e))
                for s, e in ((24, 29), (47, 52), (70, 75), (93, 98))
                if _is_ascii_digits(_field(original_trailer, s, e)))
            original_total = _original_total(original, lote, segment, start, end)
            declared_total_raw = sum(
                int(_field(original_trailer, s, e))
                for s, e in ((30, 46), (53, 69), (76, 92), (99, 115))
                if _is_ascii_digits(_field(original_trailer, s, e)))
            declared_count = count if original_count == count else count + 1
            declared_total = (total if declared_total_raw == original_total
                              else total + 1)
            trailer = _replace(trailer, 24, f"{declared_count:06d}")
            trailer = _replace(trailer, 30, f"{declared_total:017d}")
            for s, width in ((47, 6), (53, 17), (70, 6), (76, 17),
                             (93, 6), (99, 17)):
                trailer = _replace(trailer, s, "0" * width)
        out[lote.trailer_index] = trailer


def _fake_amount(raw_amount: str) -> int:
    """Valor fictício com a mesma ordem de grandeza do original."""
    stripped = raw_amount.lstrip("0")
    if not stripped:
        return 0
    fake = _fake_digits(stripped, "amount").lstrip("0") or "1"
    return int(fake[: len(stripped)].ljust(len(stripped), "0"))


def _original_total(original: list[str], lote: _LoteState, segment: str,
                    start: int, end: int) -> int:
    total = 0
    for index in lote.detail_indexes:
        if _field(original[index], 14, 14) != segment:
            continue
        value = _field(original[index], start, end)
        if _is_ascii_digits(value):
            total += int(value)
    return total


def _restore_amounts(original: list[str], out: list[str],
                     lotes: list[_LoteState]) -> None:
    """--keep-amounts: valor e total reais voltam, o resto continua fictício."""
    for lote in lotes:
        spec = _amount_positions(lote)
        if spec is None:
            continue
        segment, start, end = spec
        for index in lote.detail_indexes:
            if _field(original[index], 14, 14) == segment:
                out[index] = _replace(out[index], start,
                                      _field(original[index], start, end))
        if lote.trailer_index is None:
            continue
        trailer = out[lote.trailer_index]
        source = original[lote.trailer_index]
        if segment == "A":
            trailer = _replace(trailer, 24, _field(source, 24, 41))
        else:
            for start, end in ((24, 29), (30, 46), (47, 52), (53, 69),
                               (70, 75), (76, 92), (93, 98), (99, 115)):
                trailer = _replace(trailer, start, _field(source, start, end))
        out[lote.trailer_index] = trailer


@dataclass
class _LoteTotals:
    service: str = ""
    segments: set[str] = field(default_factory=set)
    a_count: int = 0
    a_original: int = 0
    a_fake: int = 0
    p_count: int = 0
    p_original: int = 0
    p_fake: int = 0
    trailer_seen: bool = False


def _spec_for(totals: _LoteTotals) -> tuple[str, int, int] | None:
    if totals.service == "01" and "P" in totals.segments:
        return ("P", 85, 99)
    if "A" in totals.segments and "P" not in totals.segments:
        return ("A", 120, 134)
    return None


def anonymize_path(source: Path, destination: Path, *,
                   keep_bank: bool = False,
                   keep_amounts: bool = False) -> dict[str, object]:
    """Anonimiza em streaming, em duas passadas, sem carregar o arquivo.

    Primeira passada: agregados por lote (segmentos e totais seguros).
    Segunda: transforma registro a registro e grava num temporário no
    mesmo diretório, renomeado só no fim — erro no meio não deixa saída
    parcial no destino. Memória: agregados por lote + um registro
    (teto de ``MAX_ANONYMIZE_RECORD`` bytes por registro).
    """
    before = validate_path(source)
    with source.open("rb") as stream:
        bom = stream.read(3) == b"\xef\xbb\xbf"
    lotes: list[_LoteTotals] = []
    current: _LoteTotals | None = None
    records = 0
    with source.open("rb") as stream:
        if bom:
            stream.read(3)
        for _line_no, raw, _ending in iter_raw_records(
                stream, MAX_ANONYMIZE_RECORD):
            records += 1
            line = raw.decode("latin-1")
            record_type = _field(line, 8, 8)
            if record_type == "1":
                current = _LoteTotals(service=_field(line, 10, 11))
                lotes.append(current)
            elif record_type == "3" and current is not None:
                segment = _field(line, 14, 14)
                current.segments.add(segment)
                if segment == "A":
                    raw_amount = _field(line, 120, 134)
                    if _is_ascii_digits(raw_amount):
                        current.a_count += 1
                        current.a_original += int(raw_amount)
                        current.a_fake += _fake_amount(raw_amount)
                elif segment == "P":
                    raw_amount = _field(line, 85, 99)
                    if _is_ascii_digits(raw_amount):
                        current.p_count += 1
                        current.p_original += int(raw_amount)
                        current.p_fake += _fake_amount(raw_amount)
            elif record_type == "5" and current is not None:
                current.trailer_seen = True
                current = None

    transformer = _Transformer(keep_bank=keep_bank)
    lote_index = -1
    active: _LoteTotals | None = None
    fd, temp_name = tempfile.mkstemp(
        dir=destination.parent, prefix=".cnab-veritas-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as out, source.open("rb") as stream:
            if bom:
                stream.read(3)
                out.write(b"\xef\xbb\xbf")
            for _line_no, raw, ending in iter_raw_records(
                    stream, MAX_ANONYMIZE_RECORD):
                line = raw.decode("latin-1")
                record_type = _field(line, 8, 8)
                if record_type == "1":
                    lote_index += 1
                    active = lotes[lote_index] if lote_index < len(lotes) else None
                new = transformer.transform(line)
                spec = _spec_for(active) if active is not None else None
                if spec is not None and record_type == "3":
                    segment, start, end = spec
                    if _field(line, 14, 14) == segment:
                        raw_amount = _field(line, start, end)
                        if keep_amounts:
                            new = _replace(new, start, raw_amount)
                        elif _is_ascii_digits(raw_amount):
                            fake = _fake_amount(raw_amount)
                            new = _replace(new, start,
                                           f"{fake:0{end - start + 1}d}")
                            transformer.replaced["amounts"] += 1
                elif spec is not None and record_type == "5" and active is not None:
                    segment = spec[0]
                    if keep_amounts:
                        if segment == "A":
                            new = _replace(new, 24, _field(line, 24, 41))
                        else:
                            for start, end in ((24, 29), (30, 46), (47, 52),
                                               (53, 69), (70, 75), (76, 92),
                                               (93, 98), (99, 115)):
                                new = _replace(new, start,
                                               _field(line, start, end))
                    elif segment == "A":
                        declared_raw = _field(line, 24, 41)
                        if _is_ascii_digits(declared_raw):
                            declared = (active.a_fake
                                        if int(declared_raw) == active.a_original
                                        else active.a_fake + 1)
                            new = _replace(new, 24, f"{declared:018d}")
                    else:
                        original_count = sum(
                            int(_field(line, s, e))
                            for s, e in ((24, 29), (47, 52), (70, 75), (93, 98))
                            if _is_ascii_digits(_field(line, s, e)))
                        declared_total_raw = sum(
                            int(_field(line, s, e))
                            for s, e in ((30, 46), (53, 69), (76, 92), (99, 115))
                            if _is_ascii_digits(_field(line, s, e)))
                        declared_count = (active.p_count
                                          if original_count == active.p_count
                                          else active.p_count + 1)
                        declared_total = (active.p_fake
                                          if declared_total_raw == active.p_original
                                          else active.p_fake + 1)
                        new = _replace(new, 24, f"{declared_count:06d}")
                        new = _replace(new, 30, f"{declared_total:017d}")
                        for start, width in ((47, 6), (53, 17), (70, 6),
                                             (76, 17), (93, 6), (99, 17)):
                            new = _replace(new, start, "0" * width)
                    active = None
                elif record_type == "5":
                    active = None
                out.write(new.encode("latin-1") + ending)
        os.replace(temp_name, destination)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise
    after = validate_path(destination)
    return _report(records, keep_bank, keep_amounts, transformer.replaced,
                   before, after)
