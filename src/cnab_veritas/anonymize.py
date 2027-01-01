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
import string
from dataclasses import dataclass, field

from .core import split_records, validate_bytes

DIGITS = "0123456789"
LETTERS = string.ascii_uppercase


def _derived(value: str, alphabet: str, salt: str) -> str:
    """Texto fictício determinístico, mesmo comprimento e alfabeto."""
    out: list[str] = []
    counter = 0
    while len(out) < len(value):
        digest = hashlib.sha256(
            f"cnab-veritas-anon|{salt}|{counter}|{value}".encode("latin-1")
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
    return _derived(value.upper(), LETTERS, salt)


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
    for raw in raw_lines:
        if raw.endswith(b"\r"):
            endings.append(b"\r\n")
            raw = raw[:-1]
        else:
            endings.append(b"\n")
        lines.append(raw.decode("latin-1"))
    if not final_newline and endings:
        endings[-1] = b""

    before = validate_bytes("original.cnab", data)

    bank_map: dict[str, str] = {}
    company_cache: dict[tuple[int, int, str], str] = {}
    lotes: list[_LoteState] = []
    current: _LoteState | None = None
    out_lines: list[str] = []
    replaced = {"company_fields": 0, "detail_payloads": 0, "amounts": 0}

    def fake_bank(code: str) -> str:
        if keep_bank or not code.isdigit():
            return code
        if code not in bank_map:
            bank_map[code] = f"{len(bank_map) + 1:03d}"
        return bank_map[code]

    def fake_company(start: int, end: int, value: str) -> str:
        key = (start, end, value)
        if key not in company_cache:
            if start == 73:  # nome da empresa
                label = "EMPRESA ANONIMIZADA " + _fake_letters(
                    value.strip(), "company-name")[:6]
                company_cache[key] = label.ljust(end - start + 1)[: end - start + 1] \
                    if value.strip() else value
            else:
                company_cache[key] = _fake_digits(value, f"company-{start}")
        return company_cache[key]

    for line in lines:
        record_type = _field(line, 8, 8)
        new = line
        # Banco consistente (ou divergência preservada).
        new = _replace(new, 1, fake_bank(_field(line, 1, 3)))
        if record_type in ("0", "1"):
            for start, end in ((19, 32), (53, 57), (59, 70), (73, 102)):
                value = _field(line, start, end)
                new = _replace(new, start, fake_company(start, end, value))
                replaced["company_fields"] += 1
            # Convênio e dígitos verificadores entre os campos conhecidos.
            new = _replace(new, 33, _transform_runs(_field(line, 33, 52),
                                                    "company-extra"))
            new = _replace(new, 58, _transform_runs(_field(line, 58, 58),
                                                    "agency-dv"))
            new = _replace(new, 71, _transform_runs(_field(line, 71, 72),
                                                    "account-dv"))
            if record_type == "0":
                # Nome do banco e sequencial do arquivo não identificam a
                # empresa, mas também não precisam ir reais.
                if _field(line, 103, 132).strip():
                    new = _replace(new, 103, "BANCO".ljust(30))
                new = _replace(new, 158, _fake_digits(_field(line, 158, 163),
                                                       "file-seq"))
                # Campos não estruturais entre layout e reservado final.
                new = _replace(new, 167, _transform_runs(_field(line, 167, 211),
                                                         "header-file"))
            else:
                current = _LoteState(service=_field(line, 10, 11))
                lotes.append(current)
                new = _replace(new, 103, _transform_runs(_field(line, 103, 222),
                                                         "header-lote"))
                new = _replace(new, 231, _transform_runs(_field(line, 231, 240),
                                                         "header-lote-tail"))
        elif record_type == "3":
            segment = _field(line, 14, 14)
            if current is not None:
                current.segments.append(segment)
                current.detail_indexes.append(len(out_lines))
            # Estrutura até o segmento fica; o resto é dado do detalhe.
            new = _replace(new, 15, _transform_runs(line[14:], "detail"))
            replaced["detail_payloads"] += 1
        elif record_type == "5":
            if current is not None:
                current.trailer_index = len(out_lines)
                current = None
            # Contagem (18-23) fica; totais são recalculados abaixo quando
            # o somatório é seguro. O resto perde o valor real.
            new = _replace(new, 24, _transform_runs(line[23:], "trailer-lote"))
        elif record_type == "9":
            # Contagens (18-29) ficam; o resto já deveria ser reservado.
            new = _replace(new, 30, _transform_runs(line[29:], "trailer-file"))
        else:
            new = _replace(new, 9, _transform_runs(line[8:], "unknown"))
        out_lines.append(new)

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

    def issue_counts(result) -> dict[str, int]:
        counts: dict[str, int] = {}
        for issue in result.issues:
            counts[issue.code] = counts.get(issue.code, 0) + 1
        return dict(sorted(counts.items()))

    report: dict[str, object] = {
        "tool": "cnab-veritas",
        "records": len(lines),
        "keep_bank": keep_bank,
        "keep_amounts": keep_amounts,
        "replaced": replaced,
        "validation_before": {
            "valid": before.valid,
            "errors": before.summary["errors"],
            "warnings": before.summary["warnings"],
            "issue_codes": issue_counts(before),
        },
        "validation_after": {
            "valid": after.valid,
            "errors": after.summary["errors"],
            "warnings": after.summary["warnings"],
            "issue_codes": issue_counts(after),
        },
        "note": (
            "Estrutura, comprimentos, classes de caractere, contagens e "
            "problemas estruturais são preservados. Confira o arquivo antes "
            "de enviar: campo específico de banco pode codificar dado de "
            "forma que esta transformação não reconhece."),
    }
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
            if not raw_amount.isdigit():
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
            if declared_raw.isdigit():
                # Preserva divergir/conferir, sem preservar a diferença.
                declared = total if int(declared_raw) == _original_total(
                    original, lote, segment, start, end) else total + 1
                trailer = _replace(trailer, 24, f"{declared:018d}")
        else:
            original_count = sum(
                int(_field(original_trailer, s, e))
                for s, e in ((24, 29), (47, 52), (70, 75), (93, 98))
                if _field(original_trailer, s, e).isdigit())
            original_total = _original_total(original, lote, segment, start, end)
            declared_total_raw = sum(
                int(_field(original_trailer, s, e))
                for s, e in ((30, 46), (53, 69), (76, 92), (99, 115))
                if _field(original_trailer, s, e).isdigit())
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
        if value.isdigit():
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
