"""Validação estrutural CNAB 240 (v3).

Preserva os códigos de problema e as posições documentadas na v1.0.0 e
acrescenta, de forma documentada no README:

- dígitos estritamente ASCII (a v1 aceitava ``str.isdigit()`` Unicode e podia
  levantar ``ValueError`` em ``int()`` para caracteres como ``²`` em latin-1);
- detecção de BOM UTF-8, que desloca todas as posições;
- avisos de quebra de linha mista (LF/CRLF) e de ausência de quebra final;
- consistência do bloco de empresa entre header de arquivo e header de lote
  (a v1 documentava "mesmo bloco", mas só conferia cada header isolado);
- aviso de nome do banco vazio no header de arquivo (posições 103-132).

Nenhuma posição nova de layout bancário é inventada: os campos conferidos são
os já documentados na v1, mais o nome do banco ao lado do nome da empresa.
"""
from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from .config import RuleConfig

VERSION = "3.0.0"
ASCII_DIGITS = set("0123456789")


def _is_ascii_digits(value: str) -> bool:
    return bool(value) and all(char in ASCII_DIGITS for char in value)


@dataclass(frozen=True)
class Issue:
    severity: str
    code: str
    line: int
    column: int
    field: str
    expected: str
    found: str
    message: str

    @property
    def fingerprint(self) -> str:
        """Identidade estável p/ baseline/SARIF, sem linha/coluna.

        Ignorar a posição faz a baseline sobreviver a inserções de registros;
        ocorrências repetidas são casadas por multiplicidade (multiset).
        """
        raw = "|".join([self.code, self.field, self.expected, self.found])
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]

    def to_dict(self) -> dict[str, object]:
        data = asdict(self)
        data["fingerprint"] = self.fingerprint
        return data


@dataclass
class Lote:
    number: int | None
    header_line: int
    service: str = ""
    details: list[tuple[int, str, str]] = field(default_factory=list)
    trailer_line: int | None = None
    record_count: int = 1


@dataclass
class ValidationResult:
    file_name: str
    issues: list[Issue] = field(default_factory=list)
    suppressed_issues: list[Issue] = field(default_factory=list)
    summary: dict[str, object] = field(default_factory=dict)

    @property
    def valid(self) -> bool:
        return not any(issue.severity == "error" for issue in self.issues)

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": "3.0",
            "tool": "cnab-veritas",
            "version": VERSION,
            "file": self.file_name,
            "valid": self.valid,
            "summary": self.summary,
            "issues": [issue.to_dict() for issue in self.issues],
            "suppressed_issues": [issue.to_dict() for issue in self.suppressed_issues],
        }


def _field(line: str, start: int, end: int) -> str:
    """Posições 1-based, inclusive, tolerando linha curta."""
    return line.ljust(240)[start - 1 : end]


def _shown(value: str) -> str:
    if value == "":
        return "(vazio)"
    if value.strip() == "":
        return f"({len(value)} espaços)"
    return repr(value)


# Campos do bloco de empresa comparados entre header de arquivo e de lote:
# (início, fim, nome). São os campos já conferidos isoladamente na v1.
COMPANY_FIELDS = (
    (18, 32, "inscrição da empresa"),
    (53, 57, "agência mantenedora da conta"),
    (59, 70, "número da conta corrente"),
    (73, 102, "nome da empresa"),
)


class Validator:
    def __init__(self, file_name: str, lines: list[str], raw: bytes = b"",
                 config: RuleConfig | None = None) -> None:
        self.result = ValidationResult(file_name=file_name)
        self.config = config or RuleConfig()
        self.disabled_issues = 0
        self.lines = lines
        self.raw = raw
        self.bank: str | None = None
        self.direction: str | None = None
        self.lotes: list[Lote] = []
        self.sum_checks: list[dict[str, object]] = []
        self.file_header_line: str | None = None

    def issue(self, code, line, column, field_name, expected, found, message,
              severity="error"):
        if self.config.is_disabled(code):
            self.disabled_issues += 1
            return
        self.result.issues.append(
            Issue(severity, code, line, column, field_name, expected,
                  _shown(found), message)
        )

    def check_numeric(self, line_no, line, start, end, name):
        value = _field(line, start, end)
        if not _is_ascii_digits(value):
            self.issue("campo_nao_numerico", line_no, start, name,
                       f"{end - start + 1} dígitos", value,
                       f"{name} deve conter somente dígitos.")
            return None
        return int(value)

    def check_blank(self, line_no, line, start, end, name):
        value = _field(line, start, end)
        if value.strip(" "):
            self.issue("campo_reservado_preenchido", line_no, start, name,
                       "somente espaços", value,
                       f"{name} é reservado e deve ficar em branco.")

    def check_allowed(self, line_no, line, start, end, name, allowed):
        value = _field(line, start, end)
        if value not in allowed:
            self.issue("valor_nao_permitido", line_no, start, name,
                       "um de: " + ", ".join(sorted(allowed)), value,
                       f"{name} tem valor fora do conjunto esperado.")
        return value

    def check_date(self, line_no, line, start, name):
        value = _field(line, start, start + 7)
        try:
            if not _is_ascii_digits(value):
                raise ValueError
            datetime.strptime(value, "%d%m%Y")
        except ValueError:
            self.issue("data_invalida", line_no, start, name,
                       "data válida em DDMMAAAA", value,
                       f"{name} não é uma data válida.")

    def check_time(self, line_no, line, start, name):
        value = _field(line, start, start + 5)
        try:
            if not _is_ascii_digits(value):
                raise ValueError
            datetime.strptime(value, "%H%M%S")
        except ValueError:
            self.issue("hora_invalida", line_no, start, name,
                       "hora válida em HHMMSS", value,
                       f"{name} não é uma hora válida.")

    def validate(self) -> ValidationResult:
        self._check_encoding_shape()
        if not self.lines:
            self.issue("arquivo_vazio", 1, 1, "arquivo",
                       "ao menos 4 registros de 240 caracteres", "",
                       "O arquivo está vazio.")
            self._summary()
            return self.result
        for index, line in enumerate(self.lines, start=1):
            self._check_line_shape(index, line)
        self._check_common_headers()
        self._check_structure()
        self._summary()
        self.result.issues.sort(key=lambda item: (item.line, item.column, item.code))
        return self.result

    def _check_encoding_shape(self) -> None:
        if self.raw.startswith(b"\xef\xbb\xbf"):
            self.issue("bom_detectado", 1, 1, "arquivo",
                       "sem BOM UTF-8", "EF BB BF",
                       "BOM UTF-8 desloca todas as posições do primeiro registro; "
                       "salve o arquivo sem BOM.")
        if not self.raw:
            return
        crlf = self.raw.count(b"\r\n")
        lf_only = self.raw.count(b"\n") - crlf
        if crlf and lf_only:
            self.issue("quebra_linha_mista", 1, 1, "arquivo",
                       "um único tipo de quebra de linha (LF ou CRLF)",
                       f"{crlf} CRLF e {lf_only} LF",
                       "Arquivo mistura quebras CRLF e LF.", severity="warning")
        if not self.raw.endswith(b"\n"):
            self.issue("sem_quebra_final", max(len(self.lines), 1), 241, "arquivo",
                       "quebra de linha após o último registro", "(ausente)",
                       "Último registro sem quebra de linha final.",
                       severity="warning")

    def _check_line_shape(self, line_no, line):
        if len(line) != 240:
            self.issue("tamanho_linha", line_no, min(len(line), 240) + 1, "registro",
                       "240 caracteres", f"{len(line)} caracteres",
                       "Cada registro CNAB 240 deve ter exatamente 240 caracteres, "
                       "sem contar a quebra de linha.")
        for column, char in enumerate(line, start=1):
            if ord(char) < 32 or ord(char) == 127:
                self.issue("caractere_controle", line_no, column, "registro",
                           "caractere imprimível ou espaço", f"U+{ord(char):04X}",
                           "Registro contém caractere de controle, tabulação ou "
                           "byte não imprimível.")
                break

    def _check_common_headers(self):
        for line_no, line in enumerate(self.lines, start=1):
            bank = _field(line, 1, 3)
            if not _is_ascii_digits(bank):
                self.issue("campo_nao_numerico", line_no, 1, "código do banco",
                           "3 dígitos", bank,
                           "Código do banco deve conter somente dígitos.")
            elif self.bank is None:
                self.bank = bank
            elif bank != self.bank:
                self.issue("banco_divergente", line_no, 1, "código do banco",
                           self.bank, bank,
                           "Código do banco diverge do primeiro registro do arquivo.")
            self.check_numeric(line_no, line, 4, 7, "número do lote")
            self.check_allowed(line_no, line, 8, 8, "tipo de registro",
                               {"0", "1", "3", "5", "9"})

    def _check_structure(self):
        types = [_field(line, 8, 8) for line in self.lines]
        if types[0] != "0":
            self.issue("header_arquivo_ausente", 1, 8, "tipo de registro", "0",
                       types[0],
                       "O primeiro registro deve ser o header de arquivo (tipo 0).")
        if types[-1] != "9":
            self.issue("trailer_arquivo_ausente", len(self.lines), 8,
                       "tipo de registro", "9", types[-1],
                       "O último registro deve ser o trailer de arquivo (tipo 9).")
        for line_no, record_type in enumerate(types, start=1):
            if record_type == "0" and line_no != 1:
                self.issue("header_arquivo_duplicado", line_no, 8, "tipo de registro",
                           "header de arquivo somente na linha 1", record_type,
                           "Header de arquivo fora da primeira linha.")
            if record_type == "9" and line_no != len(self.lines):
                self.issue("trailer_arquivo_precoce", line_no, 8, "tipo de registro",
                           "trailer de arquivo somente na última linha", record_type,
                           "Trailer de arquivo antes do fim do arquivo.")

        current: Lote | None = None
        expected_lote = 1
        expected_detail = 1
        for line_no, line in enumerate(self.lines, start=1):
            record_type = _field(line, 8, 8)
            lote_number = self._int_or_none(_field(line, 4, 7))
            if record_type == "0":
                if lote_number != 0:
                    self.issue("lote_header_arquivo", line_no, 4, "número do lote",
                               "0000", _field(line, 4, 7),
                               "Header de arquivo deve usar lote 0000.")
                if line_no == 1:
                    self.file_header_line = line
                self._check_header_arquivo(line_no, line)
            elif record_type == "1":
                if current is not None:
                    self.issue("trailer_lote_ausente", line_no, 8, "tipo de registro",
                               "5 antes de novo header de lote", record_type,
                               "Lote anterior não foi fechado com trailer de lote (tipo 5).")
                    self.lotes.append(current)
                if lote_number != expected_lote:
                    self.issue("sequencia_lote", line_no, 4, "número do lote",
                               f"{expected_lote:04d}", _field(line, 4, 7),
                               "Lotes devem ser numerados em sequência a partir de 0001.")
                    if lote_number is not None:
                        expected_lote = lote_number
                expected_lote += 1
                current = Lote(number=lote_number, header_line=line_no)
                expected_detail = 1
                self._check_header_lote(line_no, line, current)
            elif record_type == "3":
                if current is None:
                    self.issue("detalhe_fora_de_lote", line_no, 8, "tipo de registro",
                               "detalhe dentro de um lote aberto", record_type,
                               "Registro de detalhe fora de lote.")
                    continue
                current.record_count += 1
                self._check_lote_match(line_no, line, current)
                sequential = self.check_numeric(
                    line_no, line, 9, 13, "número sequencial do registro no lote")
                if sequential is not None and sequential != expected_detail:
                    self.issue("sequencia_detalhe", line_no, 9,
                               "número sequencial do registro no lote",
                               f"{expected_detail:05d}", _field(line, 9, 13),
                               "Detalhes do lote devem ser numerados em sequência "
                               "a partir de 00001.")
                    expected_detail = sequential
                expected_detail += 1
                segment = _field(line, 14, 14)
                if not ("A" <= segment <= "Z"):
                    self.issue("segmento_invalido", line_no, 14, "código do segmento",
                               "letra de A a Z", segment,
                               "Código do segmento deve ser uma letra maiúscula.")
                current.details.append((line_no, segment, line))
            elif record_type == "5":
                if current is None:
                    self.issue("trailer_lote_sem_lote", line_no, 8, "tipo de registro",
                               "trailer após header e detalhes do lote", record_type,
                               "Trailer de lote sem lote aberto.")
                    continue
                current.record_count += 1
                current.trailer_line = line_no
                self._check_lote_match(line_no, line, current)
                self._check_trailer_lote(line_no, line, current)
                self.lotes.append(current)
                current = None
            elif record_type == "9":
                if current is not None:
                    self.issue("trailer_lote_ausente", line_no, 8, "tipo de registro",
                               "5 antes do trailer de arquivo", record_type,
                               "Último lote não foi fechado com trailer de lote (tipo 5).")
                    self.lotes.append(current)
                    current = None
                if lote_number != 9999:
                    self.issue("lote_trailer_arquivo", line_no, 4, "número do lote",
                               "9999", _field(line, 4, 7),
                               "Trailer de arquivo deve usar lote 9999.")
                self._check_trailer_arquivo(line_no, line)
        if current is not None:
            self.issue("trailer_lote_ausente", len(self.lines), 8, "tipo de registro",
                       "5 antes do fim do arquivo", _field(self.lines[-1], 8, 8),
                       "Arquivo termina com lote aberto.")
            self.lotes.append(current)
        if not self.lotes:
            self.issue("nenhum_lote", 1, 8, "estrutura do arquivo",
                       "ao menos um lote", "nenhum lote",
                       "Arquivo CNAB 240 precisa de ao menos um lote.")

    @staticmethod
    def _int_or_none(value: str) -> int | None:
        return int(value) if _is_ascii_digits(value) else None

    def _check_lote_match(self, line_no, line, lote):
        found = _field(line, 4, 7)
        if lote.number is not None and found != f"{lote.number:04d}":
            self.issue("lote_divergente", line_no, 4, "número do lote",
                       f"{lote.number:04d}", found,
                       "Registro pertence a lote diferente do header de lote aberto.")

    def _check_company_block(self, line_no, line):
        self.check_allowed(line_no, line, 18, 18, "tipo de inscrição da empresa",
                           {"1", "2"})
        self.check_numeric(line_no, line, 19, 32, "número de inscrição da empresa")
        self.check_numeric(line_no, line, 53, 57, "agência mantenedora da conta")
        self.check_numeric(line_no, line, 59, 70, "número da conta corrente")
        if not _field(line, 73, 102).strip():
            self.issue("nome_empresa_vazio", line_no, 73, "nome da empresa",
                       "nome preenchido", _field(line, 73, 102),
                       "Nome da empresa está em branco.", severity="warning")

    def _check_company_consistency(self, line_no, line):
        if self.file_header_line is None:
            return
        for start, end, name in COMPANY_FIELDS:
            expected = _field(self.file_header_line, start, end)
            found = _field(line, start, end)
            # Nome compara sem espaços de preenchimento; números, exatos.
            same = expected.strip() == found.strip() if start == 73 else expected == found
            if not same:
                self.issue("empresa_divergente", line_no, start, name,
                           expected.strip() or "(vazio)", found,
                           f"{name} no header de lote diverge do header de arquivo.")

    def _check_header_arquivo(self, line_no, line):
        self.check_blank(line_no, line, 9, 17, "uso exclusivo FEBRABAN/CNAB")
        self._check_company_block(line_no, line)
        if not _field(line, 103, 132).strip():
            self.issue("nome_banco_vazio", line_no, 103, "nome do banco",
                       "nome preenchido", _field(line, 103, 132),
                       "Nome do banco está em branco.", severity="warning")
        self.check_blank(line_no, line, 133, 142, "uso exclusivo FEBRABAN/CNAB")
        direction = self.check_allowed(line_no, line, 143, 143,
                                       "código remessa/retorno", {"1", "2"})
        if line_no == 1:
            self.direction = direction
        self.check_date(line_no, line, 144, "data de geração do arquivo")
        self.check_time(line_no, line, 152, "hora de geração do arquivo")
        self.check_numeric(line_no, line, 158, 163, "número sequencial do arquivo")
        self.check_numeric(line_no, line, 164, 166,
                           "número da versão do layout do arquivo")
        self.check_blank(line_no, line, 212, 240, "uso exclusivo FEBRABAN/CNAB")

    def _check_header_lote(self, line_no, line, lote):
        operation = _field(line, 9, 9)
        if not (operation.isascii() and operation.isalnum()
                and operation == operation.upper()):
            self.issue("operacao_invalida", line_no, 9, "tipo de operação",
                       "letra maiúscula ou dígito", operation,
                       "Tipo de operação deve ser um caractere alfanumérico maiúsculo.")
        lote.service = _field(line, 10, 11)
        self.check_numeric(line_no, line, 10, 11, "tipo de serviço")
        self.check_numeric(line_no, line, 12, 13, "forma de lançamento")
        self.check_numeric(line_no, line, 14, 16, "número da versão do layout do lote")
        self.check_blank(line_no, line, 17, 17, "uso exclusivo FEBRABAN/CNAB")
        self._check_company_block(line_no, line)
        self._check_company_consistency(line_no, line)
        self.check_blank(line_no, line, 223, 230, "uso exclusivo FEBRABAN/CNAB")

    def _check_trailer_lote(self, line_no, line, lote):
        self.check_blank(line_no, line, 9, 17, "uso exclusivo FEBRABAN/CNAB")
        declared = self.check_numeric(line_no, line, 18, 23,
                                      "quantidade de registros do lote")
        if declared is not None and declared != lote.record_count:
            self.issue("contagem_lote_divergente", line_no, 18,
                       "quantidade de registros do lote", str(lote.record_count),
                       _field(line, 18, 23),
                       "Quantidade declarada difere de header + detalhes + trailer do lote.")
        if not lote.details:
            self.issue("lote_sem_detalhe", line_no, 8, "lote",
                       "ao menos um registro de detalhe", "nenhum detalhe",
                       "Lote sem registro de detalhe.")
        self._check_lote_sums(line_no, line, lote)

    def _check_lote_sums(self, line_no, line, lote):
        segments = {segment for _, segment, _ in lote.details}
        if lote.service == "01" and "P" in segments:
            self._check_cobranca_sums(line_no, line, lote)
        elif "A" in segments and "P" not in segments:
            self._check_payment_sum(line_no, line, lote)
        else:
            self.sum_checks.append({
                "lote": lote.number,
                "status": "skipped",
                "reason": ("somatório não conferido: layout de segmento/serviço fora "
                           "dos casos identificáveis com segurança (pagamento segmento A "
                           "ou cobrança serviço 01 segmento P)"),
            })

    def _check_payment_sum(self, line_no, line, lote):
        total, valid = 0, True
        amounts: list[int] = []
        for detail_line, segment, detail in lote.details:
            if segment != "A":
                continue
            amount = self.check_numeric(detail_line, detail, 120, 134,
                                        "valor do pagamento (segmento A)")
            if amount is None:
                valid = False
            else:
                total += amount
                amounts.append(amount)
        declared = self.check_numeric(line_no, line, 24, 41,
                                      "somatória dos valores (trailer de lote)")
        if declared is None:
            valid = False
        status = "ok" if valid and declared == total else "error"
        self.sum_checks.append({"lote": lote.number, "kind": "pagamento_segmento_a",
                                "status": status, "calculated_cents": total,
                                "declared_cents": declared,
                                "amounts_cents": amounts})
        if valid and declared != total:
            self.issue("somatorio_lote_divergente", line_no, 24,
                       "somatória dos valores (trailer de lote)", str(total),
                       _field(line, 24, 41),
                       "Somatória do trailer difere da soma dos valores do segmento A, "
                       "em centavos.")

    def _check_cobranca_sums(self, line_no, line, lote):
        total, count_p, valid = 0, 0, True
        amounts: list[int] = []
        for detail_line, segment, detail in lote.details:
            if segment != "P":
                continue
            count_p += 1
            amount = self.check_numeric(detail_line, detail, 85, 99,
                                        "valor nominal do título (segmento P)")
            if amount is None:
                valid = False
            else:
                total += amount
                amounts.append(amount)
        declared_count = 0
        for start, end in ((24, 29), (47, 52), (70, 75), (93, 98)):
            value = self.check_numeric(line_no, line, start, end,
                                       "quantidade de títulos (trailer de lote)")
            if value is None:
                valid = False
            else:
                declared_count += value
        declared_total = 0
        for start, end in ((30, 46), (53, 69), (76, 92), (99, 115)):
            value = self.check_numeric(line_no, line, start, end,
                                       "valor total dos títulos (trailer de lote)")
            if value is None:
                valid = False
            else:
                declared_total += value
        status = ("ok" if valid and declared_total == total
                  and declared_count == count_p else "error")
        self.sum_checks.append({"lote": lote.number, "kind": "cobranca_segmento_p",
                                "status": status, "calculated_cents": total,
                                "declared_cents": declared_total,
                                "calculated_titles": count_p,
                                "declared_titles": declared_count,
                                "amounts_cents": amounts})
        if valid and declared_count != count_p:
            self.issue("contagem_titulos_divergente", line_no, 24,
                       "quantidade de títulos (trailer de lote)", str(count_p),
                       str(declared_count),
                       "Soma das quantidades de títulos do trailer difere do número "
                       "de segmentos P.")
        if valid and declared_total != total:
            self.issue("somatorio_lote_divergente", line_no, 30,
                       "valor total dos títulos (trailer de lote)", str(total),
                       str(declared_total),
                       "Soma dos valores do trailer difere da soma dos títulos do "
                       "segmento P, em centavos.")

    def _check_trailer_arquivo(self, line_no, line):
        self.check_blank(line_no, line, 9, 17, "uso exclusivo FEBRABAN/CNAB")
        declared_lotes = self.check_numeric(line_no, line, 18, 23,
                                            "quantidade de lotes do arquivo")
        if declared_lotes is not None and declared_lotes != len(self.lotes):
            self.issue("contagem_lotes_divergente", line_no, 18,
                       "quantidade de lotes do arquivo", str(len(self.lotes)),
                       _field(line, 18, 23),
                       "Quantidade de lotes declarada difere dos lotes encontrados.")
        declared_records = self.check_numeric(line_no, line, 24, 29,
                                              "quantidade de registros do arquivo")
        if declared_records is not None and declared_records != len(self.lines):
            self.issue("contagem_registros_divergente", line_no, 24,
                       "quantidade de registros do arquivo", str(len(self.lines)),
                       _field(line, 24, 29),
                       "Quantidade de registros declarada difere das linhas do arquivo.")
        self.check_blank(line_no, line, 36, 240, "uso exclusivo FEBRABAN/CNAB")

    def _financial_summary(self) -> list[dict[str, object]]:
        """Resumo financeiro por lote, só onde o somatório é seguro.

        Lote fora dos casos identificáveis entra como ``skipped`` sem nenhum
        valor: inventar total de segmento desconhecido seria pior que não
        mostrar. Valores em centavos (inteiro) e formatados em reais.
        """
        checks = {check.get("lote"): check for check in self.sum_checks}
        summary: list[dict[str, object]] = []
        for lote in self.lotes:
            segments: dict[str, int] = {}
            for _, segment, _ in lote.details:
                segments[segment] = segments.get(segment, 0) + 1
            entry: dict[str, object] = {
                "lote": lote.number,
                "service": lote.service or None,
                "details": len(lote.details),
                "segments": dict(sorted(segments.items())),
            }
            check = checks.get(lote.number)
            if check is None or check.get("status") == "skipped":
                entry["status"] = "skipped"
                entry["reason"] = (check or {}).get(
                    "reason",
                    "somatório não conferido: lote sem trailer ou fora dos "
                    "casos identificáveis com segurança")
            else:
                amounts = check.get("amounts_cents") or []
                calculated = check.get("calculated_cents")
                declared = check.get("declared_cents")
                entry.update({
                    "status": check.get("status"),
                    "kind": check.get("kind"),
                    "items": len(amounts),
                    "calculated_cents": calculated,
                    "declared_cents": declared,
                    "difference_cents": (
                        calculated - declared
                        if isinstance(calculated, int)
                        and isinstance(declared, int) else None),
                    "min_cents": min(amounts) if amounts else None,
                    "max_cents": max(amounts) if amounts else None,
                    "average_cents": (round(sum(amounts) / len(amounts))
                                      if amounts else None),
                    "calculated_brl": format_brl(calculated)
                    if isinstance(calculated, int) else None,
                    "declared_brl": format_brl(declared)
                    if isinstance(declared, int) else None,
                })
                if "calculated_titles" in check:
                    entry["calculated_titles"] = check["calculated_titles"]
                    entry["declared_titles"] = check["declared_titles"]
            summary.append(entry)
        return summary

    def _summary(self):
        types = [_field(line, 8, 8) for line in self.lines]
        public_checks = [
            {key: value for key, value in check.items()
             if key != "amounts_cents"}
            for check in self.sum_checks
        ]
        self.result.summary = {
            "bank_code": self.bank,
            "direction": {"1": "remessa", "2": "retorno"}.get(self.direction or ""),
            "records": len(self.lines),
            "lotes": len(self.lotes),
            "details": types.count("3"),
            "segments": sorted({segment for lote in self.lotes
                                for _, segment, _ in lote.details}),
            "errors": sum(1 for i in self.result.issues if i.severity == "error"),
            "warnings": sum(1 for i in self.result.issues if i.severity == "warning"),
            "suppressed": len(self.result.suppressed_issues),
            "disabled_issues": self.disabled_issues,
            "rules": self.config.summary(),
            "sum_checks": public_checks,
            "financial_summary": self._financial_summary(),
        }

    def refresh_summary(self) -> None:
        self._summary()


def split_records(data: bytes) -> list[str]:
    if not data:
        return []
    text = data.decode("latin-1")
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return [line[:-1] if line.endswith("\r") else line for line in lines]


def format_brl(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    reais, centavos = divmod(abs(cents), 100)
    grouped = f"{reais:,}".replace(",", ".")
    return f"{sign}R$ {grouped},{centavos:02d}"


def validate_bytes(file_name: str, data: bytes,
                   config: RuleConfig | None = None) -> ValidationResult:
    return Validator(file_name, split_records(data), raw=data,
                     config=config).validate()


def validate_path(path: Path,
                  config: RuleConfig | None = None) -> ValidationResult:
    return validate_bytes(path.name, path.read_bytes(), config=config)
