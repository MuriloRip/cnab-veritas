"""Gera os exemplos sintéticos. Nenhum dado real é usado."""

from pathlib import Path


def record() -> list[str]:
    return [" "] * 240


def put(chars: list[str], start: int, value: str) -> None:
    for offset, char in enumerate(value):
        chars[start - 1 + offset] = char


def finish(chars: list[str]) -> str:
    line = "".join(chars)
    assert len(line) == 240
    return line


def company(chars: list[str]) -> None:
    put(chars, 18, "2")
    put(chars, 19, "12345678000190")
    put(chars, 53, "01234")
    put(chars, 58, "5")
    put(chars, 59, "000000123456")
    put(chars, 71, "7")
    put(chars, 72, "8")
    put(chars, 73, "EMPRESA EXEMPLO LTDA".ljust(30))


def valid_lines() -> list[str]:
    lines: list[str] = []

    chars = record()
    put(chars, 1, "001")
    put(chars, 4, "0000")
    put(chars, 8, "0")
    company(chars)
    put(chars, 103, "BANCO EXEMPLO".ljust(30))
    put(chars, 143, "1")
    put(chars, 144, "01012027")
    put(chars, 152, "120000")
    put(chars, 158, "000001")
    put(chars, 164, "103")
    put(chars, 167, "01600")
    lines.append(finish(chars))

    chars = record()
    put(chars, 1, "001")
    put(chars, 4, "0001")
    put(chars, 8, "1")
    put(chars, 9, "C")
    put(chars, 10, "20")
    put(chars, 12, "01")
    put(chars, 14, "030")
    company(chars)
    lines.append(finish(chars))

    for sequential, amount in ((1, 150000), (2, 25050)):
        chars = record()
        put(chars, 1, "001")
        put(chars, 4, "0001")
        put(chars, 8, "3")
        put(chars, 9, f"{sequential:05d}")
        put(chars, 14, "A")
        put(chars, 44, "FORNECEDOR EXEMPLO".ljust(30))
        put(chars, 120, f"{amount:015d}")
        lines.append(finish(chars))

    chars = record()
    put(chars, 1, "001")
    put(chars, 4, "0001")
    put(chars, 8, "5")
    put(chars, 18, "000004")
    put(chars, 24, f"{175050:018d}")
    lines.append(finish(chars))

    chars = record()
    put(chars, 1, "001")
    put(chars, 4, "9999")
    put(chars, 8, "9")
    put(chars, 18, "000001")
    put(chars, 24, "000006")
    lines.append(finish(chars))
    return lines


def invalid_lines() -> list[str]:
    lines = valid_lines()
    # Data impossível no header de arquivo.
    lines[0] = lines[0][:142] + "2" + "31022027" + lines[0][151:]
    # Sequencial do segundo detalhe repetido.
    lines[3] = lines[3][:8] + "00001" + lines[3][13:]
    # Somatória e contagem do trailer de lote divergentes.
    lines[4] = lines[4][:17] + "000099" + f"{999:018d}" + lines[4][41:]
    # Última linha curta.
    lines[5] = lines[5][:200]
    return lines


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    examples = root / "examples"
    examples.mkdir(exist_ok=True)
    (examples / "remessa-valida.cnab").write_text(
        "\r\n".join(valid_lines()) + "\r\n", encoding="ascii", newline=""
    )
    (examples / "retorno-com-erros.cnab").write_text(
        "\n".join(invalid_lines()) + "\n", encoding="ascii", newline=""
    )


if __name__ == "__main__":
    main()
