"""Validação estrutural CNAB 240 em streaming (v4).

A validação é de passagem única: o arquivo é lido em blocos, registro a
registro, sem guardar as linhas nem os detalhes. O que fica em memória é
limitado e documentado:

- no máximo ``max_issues`` problemas guardados (padrão 10.000; os demais são
  contados em ``issues_omitted`` e os totais de erros/alertas continuam
  exatos, então código de saída e resumo não mentem);
- agregados do lote aberto (contagens, segmentos e estatísticas dos
  somatórios seguros), nunca a lista de detalhes;
- resumo financeiro/somatórios dos primeiros ``MAX_LOTE_SUMMARIES`` lotes
  (os demais são contados em ``lote_summaries_omitted``);
- prefixo de cada registro até ``RECORD_PREFIX`` caracteres, suficiente para
  todos os campos conferidos (o maior termina na coluna 240); registro mais
  longo que isso é contado e apontado sem ser carregado inteiro.

Os códigos de problema e as posições conferidas são os mesmos da v3.
Nenhuma posição nova de layout bancário é inventada.
"""
from __future__ import annotations

import hashlib
import io
import re
from array import array
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import BinaryIO, Iterable, Iterator

from .config import RuleConfig

VERSION = "4.0.0"
SCHEMA_VERSION = "4.0"
ASCII_DIGITS = set("0123456789")
DEFAULT_MAX_ISSUES = 10_000
MAX_LOTE_SUMMARIES = 10_000
RECORD_PREFIX = 1024
_READ_CHUNK = 65_536


def _is_ascii_digits(value: str) -> bool:
    # isdigit() sozinho aceita dígito Unicode (²); com isascii() é exato
    # e roda em C, o que importa em arquivo com centenas de milhares de
    # registros.
    return value.isascii() and value.isdigit()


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
        """Identidade estável p/ baseline/SARIF, sem linha/coluna."""
        raw = "|".join([self.code, self.field, self.expected, self.found])
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]

    def to_dict(self) -> dict[str, object]:
        data = asdict(self)
        data["fingerprint"] = self.fingerprint
        return data


@dataclass
class _AmountStats:
    """Estatísticas de um somatório seguro, sem guardar cada valor."""

    count: int = 0
    total: int = 0
    minimum: int | None = None
    maximum: int | None = None
    # Ocorrências inválidas guardadas até o teto; o resto só é contado,
    # porque o problema só é emitido se o somatório for o caso seguro.
    invalid: list[tuple[int, str]] = field(default_factory=list)
    invalid_omitted: int = 0

    def add(self, amount: int) -> None:
        self.count += 1
        self.total += amount
        self.minimum = amount if self.minimum is None else min(self.minimum, amount)
        self.maximum = amount if self.maximum is None else max(self.maximum, amount)


@dataclass
class Lote:
    number: int | None
    header_line: int
    service: str = ""
    details_count: int = 0
    segments: dict[str, int] = field(default_factory=dict)
    trailer_line: int | None = None
    record_count: int = 1
    payment_amounts: _AmountStats = field(default_factory=_AmountStats)
    cobranca_amounts: _AmountStats = field(default_factory=_AmountStats)


@dataclass
class ValidationResult:
    file_name: str
    issues: list[Issue] = field(default_factory=list)
    suppressed_issues: list[Issue] = field(default_factory=list)
    summary: dict[str, object] = field(default_factory=dict)
    # Totais exatos, mesmo quando a lista guardada bate no teto.
    errors_total: int = 0
    warnings_total: int = 0
    issues_omitted: int = 0
    issues_omitted_errors: int = 0

    @property
    def valid(self) -> bool:
        kept_errors = sum(1 for i in self.issues if i.severity == "error")
        return kept_errors + self.issues_omitted_errors == 0

    @property
    def truncated(self) -> bool:
        return self.issues_omitted > 0

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": SCHEMA_VERSION,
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
    return line[start - 1 : end] if len(line) >= end else line.ljust(240)[start - 1 : end]


def _shown(value: str) -> str:
    if value == "":
        return "(vazio)"
    if value.strip() == "":
        return f"({len(value)} espaços)"
    return repr(value)


COMPANY_FIELDS = (
    (18, 32, "inscrição da empresa"),
    (53, 57, "agência mantenedora da conta"),
    (59, 70, "número da conta corrente"),
    (73, 102, "nome da empresa"),
)


@dataclass(frozen=True)
class Record:
    """Um registro lido em streaming: prefixo + comprimento real."""

    line_no: int
    text: str  # até RECORD_PREFIX caracteres, latin-1
    length: int  # comprimento real, sem a quebra de linha
    control_column: int | None = None
    control_char: str = ""
    ending: bytes = b""  # b"\n", b"\r\n" ou b"" no último sem quebra


def iter_records(stream: BinaryIO) -> Iterator[Record]:
    """Gera registros de um fluxo binário sem carregar o arquivo.

    Quebra é ``\\n`` com ``\\r`` opcional antes (CRLF), igual à leitura
    histórica. Registro gigante é contado em blocos: só o prefixo fica.
    """
    line_no = 0
    prefix = bytearray()
    length = 0
    control_column: int | None = None
    control_char = ""
    pending_cr = False  # último byte visto foi \r; pode ser fim CRLF
    saw_any = False
    ended_with_newline = False

    control_re = re.compile(rb"[\x00-\x1f\x7f]")

    def feed(data: bytes) -> None:
        nonlocal length, control_column, control_char, pending_cr
        if pending_cr and data:
            # \r anterior não era fim de registro: é caractere de controle.
            length += 1
            if len(prefix) < RECORD_PREFIX:
                prefix.append(0x0D)
            if control_column is None:
                control_column, control_char = length, "\r"
            pending_cr = False
        if data.endswith(b"\r"):
            body, pending_cr = data[:-1], True
        else:
            body = data
        if not body:
            return
        if control_column is None:
            match = control_re.search(body)
            if match:
                control_column = length + match.start() + 1
                control_char = chr(body[match.start()])
        length += len(body)
        room = RECORD_PREFIX - len(prefix)
        if room > 0:
            prefix.extend(body[:room])

    while True:
        chunk = stream.read(_READ_CHUNK)
        if not chunk:
            break
        saw_any = True
        start = 0
        while start < len(chunk):
            newline = chunk.find(b"\n", start)
            if newline < 0:
                feed(chunk[start:])
                ended_with_newline = False
                break
            feed(chunk[start:newline])
            # \r pendente aqui é o CR do CRLF: fora do registro.
            pending_cr_before_newline = pending_cr
            pending_cr = False
            line_no += 1
            yield Record(line_no, bytes(prefix).decode("latin-1"), length,
                         control_column, control_char,
                         b"\r\n" if pending_cr_before_newline else b"\n")
            prefix = bytearray()
            length = 0
            control_column, control_char = None, ""
            ended_with_newline = True
            start = newline + 1
    if saw_any and not ended_with_newline:
        # Último registro sem quebra; \r final também fica fora, como antes.
        pending_cr = False
        line_no += 1
        yield Record(line_no, bytes(prefix).decode("latin-1"), length,
                     control_column, control_char, b"")


class _EndingTracker:
    """Conta LF/CRLF e quebra final a partir dos blocos crus."""

    def __init__(self) -> None:
        self.crlf = 0
        self.lf_only = 0
        self.ends_with_newline = False
        self._prev_cr = False
        self.saw_any = False

    def feed(self, chunk: bytes) -> None:
        if not chunk:
            return
        self.saw_any = True
        self.ends_with_newline = chunk.endswith(b"\n")
        data = (b"\r" if self._prev_cr else b"") + chunk
        self.crlf += data.count(b"\r\n")
        self.lf_only += data.count(b"\n") - data.count(b"\r\n")
        self._prev_cr = chunk.endswith(b"\r")


class Validator:
    """Validador de passagem única.

    ``Validator(nome, linhas, raw)`` continua aceito para compatibilidade,
    mas o caminho normal é :func:`validate_stream`/:func:`validate_path`.
    """

    def __init__(self, file_name: str, lines: Iterable[str] | None = None,
                 raw: bytes = b"", config: RuleConfig | None = None,
                 max_issues: int = DEFAULT_MAX_ISSUES) -> None:
        if max_issues < 0:
            raise ValueError("max_issues deve ser >= 0 (0 = sem limite)")
        self.result = ValidationResult(file_name=file_name)
        self.config = config or RuleConfig()
        self.max_issues = max_issues
        self.disabled_issues = 0
        self._compat_lines = list(lines) if lines is not None else None
        self._compat_raw = raw
        self.bank: str | None = None
        self.direction: str | None = None
        self.lotes: list[Lote] = []
        self.lote_count = 0
        self.lote_summaries_omitted = 0
        self.sum_checks: list[dict[str, object]] = []
        self.file_header_line: str | None = None
        self.records = 0
        self.details = 0
        self.all_segments: set[str] = set()
        self._current: Lote | None = None
        self._expected_lote = 1
        self._expected_detail = 1
        self._first_type: str | None = None
        self._last_type: str | None = None
        self._last_line_text = ""
        self._pending_trailer_line: int | None = None
        # (linha, lotes declarados, registros declarados) por trailer de
        # arquivo; arrays compactos porque as contagens só fecham no fim.
        self._trailer_lines = array("q")
        self._trailer_declared_lotes = array("q")
        self._trailer_declared_records = array("q")
        self._bom = False
        self._endings = _EndingTracker()

    # -- emissão ---------------------------------------------------------
    def issue(self, code, line, column, field_name, expected, found, message,
              severity="error"):
        if self.config.is_disabled(code):
            self.disabled_issues += 1
            return
        if severity == "error":
            self.result.errors_total += 1
        else:
            self.result.warnings_total += 1
        if self.max_issues and len(self.result.issues) >= self.max_issues:
            self.result.issues_omitted += 1
            if severity == "error":
                self.result.issues_omitted_errors += 1
            return
        self.result.issues.append(
            Issue(severity, code, line, column, field_name, expected,
                  _shown(found), message)
        )

    def _omit_issues(self, count: int, severity: str = "error") -> None:
        """Conta problemas não guardados (ex.: valores inválidos além do teto)."""
        if count <= 0:
            return
        if severity == "error":
            self.result.errors_total += count
            self.result.issues_omitted_errors += count
        else:
            self.result.warnings_total += count
        self.result.issues_omitted += count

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

    # -- entrada ---------------------------------------------------------
    def validate(self) -> ValidationResult:
        """Compatibilidade: valida as linhas passadas no construtor."""
        if self._compat_lines is None:
            raise ValueError("Validator sem linhas: use validate_stream")
        raw = self._compat_raw
        self._bom = raw.startswith(b"\xef\xbb\xbf")
        if raw:
            self._endings.feed(raw)
        for index, line in enumerate(self._compat_lines, start=1):
            control = next(
                ((col, char) for col, char in enumerate(line, start=1)
                 if ord(char) < 32 or ord(char) == 127), None)
            self.feed_record(Record(
                index, line[:RECORD_PREFIX], len(line),
                control[0] if control else None,
                control[1] if control else ""))
        return self.finish()

    def validate_stream(self, stream: BinaryIO) -> ValidationResult:
        head = stream.read(3)
        self._bom = head == b"\xef\xbb\xbf"
        chained = _ChainedStream(head, stream)
        for record in iter_records(_TeeStream(chained, self._endings)):
            self.feed_record(record)
        return self.finish()

    def feed_record(self, record: Record) -> None:
        line_no, line = record.line_no, record.text
        self.records = line_no
        record_type = _field(line, 8, 8)
        if self._first_type is None:
            self._first_type = record_type
        self._last_type = record_type
        self._last_line_text = line
        self._check_line_shape(record)
        self._check_common_header(line_no, line)
        self._check_structure_record(line_no, line, record_type)

    def finish(self) -> ValidationResult:
        if self._bom:
            self.issue("bom_detectado", 1, 1, "arquivo",
                       "sem BOM UTF-8", "EF BB BF",
                       "BOM UTF-8 desloca todas as posições do primeiro registro; "
                       "salve o arquivo sem BOM.")
        endings = self._endings
        if endings.saw_any:
            if endings.crlf and endings.lf_only:
                self.issue("quebra_linha_mista", 1, 1, "arquivo",
                           "um único tipo de quebra de linha (LF ou CRLF)",
                           f"{endings.crlf} CRLF e {endings.lf_only} LF",
                           "Arquivo mistura quebras CRLF e LF.",
                           severity="warning")
            if not endings.ends_with_newline:
                self.issue("sem_quebra_final", max(self.records, 1), 241,
                           "arquivo",
                           "quebra de linha após o último registro", "(ausente)",
                           "Último registro sem quebra de linha final.",
                           severity="warning")
        if self.records == 0:
            self.issue("arquivo_vazio", 1, 1, "arquivo",
                       "ao menos 4 registros de 240 caracteres", "",
                       "O arquivo está vazio.")
            self._summary()
            self._sort_issues()
            return self.result
        if self._first_type != "0":
            self.issue("header_arquivo_ausente", 1, 8, "tipo de registro", "0",
                       self._first_type or "",
                       "O primeiro registro deve ser o header de arquivo (tipo 0).")
        if self._last_type != "9":
            self.issue("trailer_arquivo_ausente", self.records, 8,
                       "tipo de registro", "9", self._last_type or "",
                       "O último registro deve ser o trailer de arquivo (tipo 9).")
        if self._current is not None:
            self.issue("trailer_lote_ausente", self.records, 8,
                       "tipo de registro",
                       "5 antes do fim do arquivo",
                       _field(self._last_line_text, 8, 8),
                       "Arquivo termina com lote aberto.")
            self._close_lote(self._current)
            self._current = None
        self._check_trailer_arquivo_counts()
        if self.lote_count == 0:
            self.issue("nenhum_lote", 1, 8, "estrutura do arquivo",
                       "ao menos um lote", "nenhum lote",
                       "Arquivo CNAB 240 precisa de ao menos um lote.")
        self._summary()
        self._sort_issues()
        return self.result

    def _sort_issues(self) -> None:
        self.result.issues.sort(
            key=lambda item: (item.line, item.column, item.code))

    def _close_lote(self, lote: Lote) -> None:
        self.lote_count += 1
        if len(self.lotes) < MAX_LOTE_SUMMARIES:
            self.lotes.append(lote)
        else:
            self.lote_summaries_omitted += 1

    # -- conferências por registro --------------------------------------
    def _check_line_shape(self, record: Record):
        if record.length != 240:
            self.issue("tamanho_linha", record.line_no,
                       min(record.length, 240) + 1, "registro",
                       "240 caracteres", f"{record.length} caracteres",
                       "Cada registro CNAB 240 deve ter exatamente 240 caracteres, "
                       "sem contar a quebra de linha.")
        if record.control_column is not None:
            self.issue("caractere_controle", record.line_no,
                       record.control_column, "registro",
                       "caractere imprimível ou espaço",
                       f"U+{ord(record.control_char):04X}",
                       "Registro contém caractere de controle, tabulação ou "
                       "byte não imprimível.")

    def _check_common_header(self, line_no, line):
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

    def _check_structure_record(self, line_no, line, record_type):
        if record_type == "0" and line_no != 1:
            self.issue("header_arquivo_duplicado", line_no, 8, "tipo de registro",
                       "header de arquivo somente na linha 1", record_type,
                       "Header de arquivo fora da primeira linha.")
        if self._pending_trailer_line is not None:
            self.issue("trailer_arquivo_precoce", self._pending_trailer_line, 8,
                       "tipo de registro",
                       "trailer de arquivo somente na última linha", "9",
                       "Trailer de arquivo antes do fim do arquivo.")
            self._pending_trailer_line = None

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
            if self._current is not None:
                self.issue("trailer_lote_ausente", line_no, 8, "tipo de registro",
                           "5 antes de novo header de lote", record_type,
                           "Lote anterior não foi fechado com trailer de lote (tipo 5).")
                self._close_lote(self._current)
            if lote_number != self._expected_lote:
                self.issue("sequencia_lote", line_no, 4, "número do lote",
                           f"{self._expected_lote:04d}", _field(line, 4, 7),
                           "Lotes devem ser numerados em sequência a partir de 0001.")
                if lote_number is not None:
                    self._expected_lote = lote_number
            self._expected_lote += 1
            self._current = Lote(number=lote_number, header_line=line_no)
            self._expected_detail = 1
            self._check_header_lote(line_no, line, self._current)
        elif record_type == "3":
            self.details += 1
            current = self._current
            if current is None:
                self.issue("detalhe_fora_de_lote", line_no, 8, "tipo de registro",
                           "detalhe dentro de um lote aberto", record_type,
                           "Registro de detalhe fora de lote.")
                return
            current.record_count += 1
            current.details_count += 1
            self._check_lote_match(line_no, line, current)
            sequential = self.check_numeric(
                line_no, line, 9, 13, "número sequencial do registro no lote")
            if sequential is not None and sequential != self._expected_detail:
                self.issue("sequencia_detalhe", line_no, 9,
                           "número sequencial do registro no lote",
                           f"{self._expected_detail:05d}", _field(line, 9, 13),
                           "Detalhes do lote devem ser numerados em sequência "
                           "a partir de 00001.")
                self._expected_detail = sequential
            self._expected_detail += 1
            segment = _field(line, 14, 14)
            if not ("A" <= segment <= "Z"):
                self.issue("segmento_invalido", line_no, 14, "código do segmento",
                           "letra de A a Z", segment,
                           "Código do segmento deve ser uma letra maiúscula.")
            current.segments[segment] = current.segments.get(segment, 0) + 1
            self.all_segments.add(segment)
            if segment == "A":
                self._collect_amount(current.payment_amounts, line_no,
                                     _field(line, 120, 134))
            elif segment == "P":
                self._collect_amount(current.cobranca_amounts, line_no,
                                     _field(line, 85, 99))
        elif record_type == "5":
            current = self._current
            if current is None:
                self.issue("trailer_lote_sem_lote", line_no, 8, "tipo de registro",
                           "trailer após header e detalhes do lote", record_type,
                           "Trailer de lote sem lote aberto.")
                return
            current.record_count += 1
            current.trailer_line = line_no
            self._check_lote_match(line_no, line, current)
            self._check_trailer_lote(line_no, line, current)
            self._close_lote(current)
            self._current = None
        elif record_type == "9":
            if self._current is not None:
                self.issue("trailer_lote_ausente", line_no, 8, "tipo de registro",
                           "5 antes do trailer de arquivo", record_type,
                           "Último lote não foi fechado com trailer de lote (tipo 5).")
                self._close_lote(self._current)
                self._current = None
            if lote_number != 9999:
                self.issue("lote_trailer_arquivo", line_no, 4, "número do lote",
                           "9999", _field(line, 4, 7),
                           "Trailer de arquivo deve usar lote 9999.")
            self._check_trailer_arquivo_fields(line_no, line)
            self._pending_trailer_line = line_no

    def _collect_amount(self, stats: _AmountStats, line_no: int, raw: str) -> None:
        if _is_ascii_digits(raw):
            stats.add(int(raw))
        elif not self.max_issues or len(stats.invalid) < self.max_issues:
            stats.invalid.append((line_no, raw))
        else:
            stats.invalid_omitted += 1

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
        if lote.details_count == 0:
            self.issue("lote_sem_detalhe", line_no, 8, "lote",
                       "ao menos um registro de detalhe", "nenhum detalhe",
                       "Lote sem registro de detalhe.")
        self._check_lote_sums(line_no, line, lote)

    def _record_sum_check(self, check: dict[str, object]) -> None:
        if len(self.sum_checks) < MAX_LOTE_SUMMARIES:
            self.sum_checks.append(check)

    def _emit_invalid_amounts(self, stats: _AmountStats, start: int, end: int,
                              name: str) -> bool:
        for detail_line, raw in stats.invalid:
            self.issue("campo_nao_numerico", detail_line, start, name,
                       f"{end - start + 1} dígitos", raw,
                       f"{name} deve conter somente dígitos.")
        if stats.invalid_omitted:
            if self.config.is_disabled("campo_nao_numerico"):
                self.disabled_issues += stats.invalid_omitted
            else:
                self._omit_issues(stats.invalid_omitted)
        return not stats.invalid and not stats.invalid_omitted

    def _check_lote_sums(self, line_no, line, lote):
        segments = lote.segments
        if lote.service == "01" and "P" in segments:
            self._check_cobranca_sums(line_no, line, lote)
        elif "A" in segments and "P" not in segments:
            self._check_payment_sum(line_no, line, lote)
        else:
            self._record_sum_check({
                "lote": lote.number,
                "status": "skipped",
                "reason": ("somatório não conferido: layout de segmento/serviço fora "
                           "dos casos identificáveis com segurança (pagamento segmento A "
                           "ou cobrança serviço 01 segmento P)"),
            })

    def _check_payment_sum(self, line_no, line, lote):
        stats = lote.payment_amounts
        valid = self._emit_invalid_amounts(
            stats, 120, 134, "valor do pagamento (segmento A)")
        declared = self.check_numeric(line_no, line, 24, 41,
                                      "somatória dos valores (trailer de lote)")
        if declared is None:
            valid = False
        status = "ok" if valid and declared == stats.total else "error"
        self._record_sum_check({
            "lote": lote.number, "kind": "pagamento_segmento_a",
            "status": status, "calculated_cents": stats.total,
            "declared_cents": declared, "items": stats.count,
            "min_cents": stats.minimum, "max_cents": stats.maximum,
            "average_cents": (round(stats.total / stats.count)
                              if stats.count else None)})
        if valid and declared != stats.total:
            self.issue("somatorio_lote_divergente", line_no, 24,
                       "somatória dos valores (trailer de lote)", str(stats.total),
                       _field(line, 24, 41),
                       "Somatória do trailer difere da soma dos valores do segmento A, "
                       "em centavos.")

    def _check_cobranca_sums(self, line_no, line, lote):
        stats = lote.cobranca_amounts
        count_p = lote.segments.get("P", 0)
        valid = self._emit_invalid_amounts(
            stats, 85, 99, "valor nominal do título (segmento P)")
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
        status = ("ok" if valid and declared_total == stats.total
                  and declared_count == count_p else "error")
        self._record_sum_check({
            "lote": lote.number, "kind": "cobranca_segmento_p",
            "status": status, "calculated_cents": stats.total,
            "declared_cents": declared_total,
            "calculated_titles": count_p,
            "declared_titles": declared_count,
            "items": stats.count,
            "min_cents": stats.minimum, "max_cents": stats.maximum,
            "average_cents": (round(stats.total / stats.count)
                              if stats.count else None)})
        if valid and declared_count != count_p:
            self.issue("contagem_titulos_divergente", line_no, 24,
                       "quantidade de títulos (trailer de lote)", str(count_p),
                       str(declared_count),
                       "Soma das quantidades de títulos do trailer difere do número "
                       "de segmentos P.")
        if valid and declared_total != stats.total:
            self.issue("somatorio_lote_divergente", line_no, 30,
                       "valor total dos títulos (trailer de lote)", str(stats.total),
                       str(declared_total),
                       "Soma dos valores do trailer difere da soma dos títulos do "
                       "segmento P, em centavos.")

    def _check_trailer_arquivo_fields(self, line_no, line):
        self.check_blank(line_no, line, 9, 17, "uso exclusivo FEBRABAN/CNAB")
        declared_lotes = self.check_numeric(line_no, line, 18, 23,
                                            "quantidade de lotes do arquivo")
        declared_records = self.check_numeric(line_no, line, 24, 29,
                                              "quantidade de registros do arquivo")
        self.check_blank(line_no, line, 36, 240, "uso exclusivo FEBRABAN/CNAB")
        self._trailer_lines.append(line_no)
        self._trailer_declared_lotes.append(
            declared_lotes if declared_lotes is not None else -1)
        self._trailer_declared_records.append(
            declared_records if declared_records is not None else -1)

    def _check_trailer_arquivo_counts(self):
        for line_no, declared_lotes, declared_records in zip(
                self._trailer_lines, self._trailer_declared_lotes,
                self._trailer_declared_records):
            if declared_lotes >= 0 and declared_lotes != self.lote_count:
                self.issue("contagem_lotes_divergente", line_no, 18,
                           "quantidade de lotes do arquivo", str(self.lote_count),
                           f"{declared_lotes:06d}",
                           "Quantidade de lotes declarada difere dos lotes encontrados.")
            if declared_records >= 0 and declared_records != self.records:
                self.issue("contagem_registros_divergente", line_no, 24,
                           "quantidade de registros do arquivo", str(self.records),
                           f"{declared_records:06d}",
                           "Quantidade de registros declarada difere das linhas do arquivo.")

    def _financial_summary(self) -> list[dict[str, object]]:
        checks = {check.get("lote"): check for check in self.sum_checks}
        summary: list[dict[str, object]] = []
        for lote in self.lotes:
            entry: dict[str, object] = {
                "lote": lote.number,
                "service": lote.service or None,
                "details": lote.details_count,
                "segments": dict(sorted(lote.segments.items())),
            }
            check = checks.get(lote.number)
            if check is None or check.get("status") == "skipped":
                entry["status"] = "skipped"
                entry["reason"] = (check or {}).get(
                    "reason",
                    "somatório não conferido: lote sem trailer ou fora dos "
                    "casos identificáveis com segurança")
            else:
                calculated = check.get("calculated_cents")
                declared = check.get("declared_cents")
                entry.update({
                    "status": check.get("status"),
                    "kind": check.get("kind"),
                    "items": check.get("items"),
                    "calculated_cents": calculated,
                    "declared_cents": declared,
                    "difference_cents": (
                        calculated - declared
                        if isinstance(calculated, int)
                        and isinstance(declared, int) else None),
                    "min_cents": check.get("min_cents"),
                    "max_cents": check.get("max_cents"),
                    "average_cents": check.get("average_cents"),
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
        self.result.summary = {
            "bank_code": self.bank,
            "direction": {"1": "remessa", "2": "retorno"}.get(self.direction or ""),
            "records": self.records,
            "lotes": self.lote_count,
            "details": self.details,
            "segments": sorted(self.all_segments),
            "errors": self.result.errors_total,
            "warnings": self.result.warnings_total,
            "suppressed": len(self.result.suppressed_issues),
            "disabled_issues": self.disabled_issues,
            "issues_stored": len(self.result.issues),
            "issues_omitted": self.result.issues_omitted,
            "max_issues": self.max_issues,
            "lote_summaries_omitted": self.lote_summaries_omitted,
            "rules": self.config.summary(),
            "sum_checks": list(self.sum_checks),
            "financial_summary": self._financial_summary(),
        }

    def refresh_summary(self) -> None:
        self._summary()


class _ChainedStream(io.RawIOBase):
    def __init__(self, head: bytes, rest: BinaryIO) -> None:
        self._head = io.BytesIO(head)
        self._rest = rest

    def readable(self) -> bool:
        return True

    def readinto(self, buffer) -> int:  # type: ignore[override]
        count = self._head.readinto(buffer)
        if count:
            return count
        data = self._rest.read(len(buffer))
        buffer[: len(data)] = data
        return len(data)


class _TeeStream(io.RawIOBase):
    def __init__(self, stream: BinaryIO, tracker: _EndingTracker) -> None:
        self._stream = stream
        self._tracker = tracker

    def readable(self) -> bool:
        return True

    def readinto(self, buffer) -> int:  # type: ignore[override]
        data = self._stream.read(len(buffer))
        buffer[: len(data)] = data
        self._tracker.feed(data)
        return len(data)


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
                   config: RuleConfig | None = None,
                   max_issues: int = DEFAULT_MAX_ISSUES) -> ValidationResult:
    return validate_stream(file_name, io.BytesIO(data), config=config,
                           max_issues=max_issues)


def validate_stream(file_name: str, stream: BinaryIO,
                    config: RuleConfig | None = None,
                    max_issues: int = DEFAULT_MAX_ISSUES) -> ValidationResult:
    return Validator(file_name, config=config,
                     max_issues=max_issues).validate_stream(stream)


def validate_path(path: Path, config: RuleConfig | None = None,
                  max_issues: int = DEFAULT_MAX_ISSUES) -> ValidationResult:
    with path.open("rb") as stream:
        return validate_stream(path.name, stream, config=config,
                               max_issues=max_issues)


def iter_raw_records(stream: BinaryIO,
                     max_length: int) -> Iterator[tuple[int, bytes, bytes]]:
    """Registros crus (sem quebra) com teto de comprimento por registro.

    Para quem precisa do registro inteiro (anonimização), não só do prefixo.
    Levanta ``ValueError`` se um registro passar de ``max_length`` bytes,
    em vez de carregar uma linha gigante na memória.
    """
    line_no = 0
    buffer = bytearray()
    while True:
        chunk = stream.read(_READ_CHUNK)
        if not chunk:
            break
        start = 0
        while start < len(chunk):
            newline = chunk.find(b"\n", start)
            piece = chunk[start:] if newline < 0 else chunk[start:newline]
            buffer.extend(piece)
            if len(buffer) > max_length + 1:  # +1 pelo CR do CRLF
                raise ValueError(
                    f"registro {line_no + 1} passa de {max_length} bytes; "
                    "acima do limite para esta operação")
            if newline < 0:
                break
            ending = b"\n"
            if buffer.endswith(b"\r"):
                buffer.pop()
                ending = b"\r\n"
            if len(buffer) > max_length:
                raise ValueError(
                    f"registro {line_no + 1} passa de {max_length} bytes; "
                    "acima do limite para esta operação")
            line_no += 1
            yield line_no, bytes(buffer), ending
            buffer = bytearray()
            start = newline + 1
    if buffer:
        # \r final sem \n é conteúdo do registro, não quebra: preservar.
        if len(buffer) > max_length:
            raise ValueError(
                f"registro {line_no + 1} passa de {max_length} bytes; "
                "acima do limite para esta operação")
        yield line_no + 1, bytes(buffer), b""
