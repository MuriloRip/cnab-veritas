"""Catálogo público dos códigos de problema emitidos pelo validador.

O catálogo é a fonte única para ``cnab-veritas explain``, para as regras do
SARIF e para a configuração de regras. Cada entrada descreve o que o código
significa, por que ele costuma aparecer e como corrigir o arquivo. Nenhuma
entrada promete regra específica de banco: quando a correção depende do
manual do banco, isso fica explícito.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CodeInfo:
    code: str
    title: str
    group: str
    severity: str
    meaning: str
    likely_cause: str
    fix: str
    positions: str = "depende do campo apontado no relatório"


def _info(code, title, group, meaning, cause, fix, positions="depende do campo apontado no relatório", severity="error"):
    return CodeInfo(code, title, group, severity, meaning, cause, fix, positions)


CATALOG: dict[str, CodeInfo] = {
    item.code: item
    for item in [
        _info("arquivo_vazio", "Arquivo vazio", "estrutura",
              "O arquivo não contém nenhum registro.",
              "Exportação interrompida, arquivo truncado ou caminho errado.",
              "Gere o arquivo de novo e confira se ele tem header, ao menos um lote e trailer.",
              "arquivo inteiro"),
        _info("banco_divergente", "Código do banco divergente", "cabecalhos",
              "Um registro traz código de banco diferente do primeiro registro.",
              "Registros de arquivos diferentes misturados ou campo deslocado.",
              "Confira as posições 1-3 de todos os registros e a origem de cada lote.",
              "1-3"),
        _info("bom_detectado", "BOM UTF-8 no início", "codificacao",
              "O arquivo começa com os bytes EF BB BF, que deslocam o primeiro registro.",
              "Editor ou exportador salvou o texto como UTF-8 com BOM.",
              "Salve sem BOM, mantendo os registros de 240 caracteres.",
              "antes da posição 1 da linha 1"),
        _info("campo_nao_numerico", "Campo numérico com caractere inválido", "campos",
              "Um campo que deve conter somente dígitos ASCII contém outro caractere.",
              "Espaço, letra, sinal ou dígito Unicode entrou num campo numérico.",
              "Preencha o campo só com dígitos, completando com zeros à esquerda quando o layout pedir.",
              "campo apontado no relatório"),
        _info("campo_reservado_preenchido", "Campo reservado preenchido", "campos",
              "Um campo de uso exclusivo FEBRABAN/CNAB contém algo além de espaços.",
              "Valor gravado em posição reservada ou registro deslocado.",
              "Deixe o intervalo somente com espaços e confira se nenhum campo vizinho vazou para ele.",
              "intervalo apontado no relatório"),
        _info("caractere_controle", "Caractere de controle no registro", "codificacao",
              "O registro contém tabulação, byte de controle ou caractere não imprimível.",
              "Texto colado com tabulação ou arquivo binário tratado como CNAB.",
              "Remova o caractere e realinhe o registro para 240 posições.",
              "coluna apontada no relatório"),
        _info("contagem_lote_divergente", "Contagem de registros do lote divergente", "contagens",
              "O trailer do lote declara quantidade diferente de header + detalhes + trailer.",
              "Detalhe incluído ou removido sem atualizar o trailer.",
              "Recalcule a quantidade do lote e grave o novo total no trailer.",
              "trailer de lote, 18-23"),
        _info("contagem_lotes_divergente", "Contagem de lotes divergente", "contagens",
              "O trailer de arquivo declara quantidade de lotes diferente da encontrada.",
              "Lote incluído ou removido sem atualizar o trailer de arquivo.",
              "Recalcule quantos lotes o arquivo realmente tem e atualize o trailer.",
              "trailer de arquivo, 18-23"),
        _info("contagem_registros_divergente", "Contagem de registros divergente", "contagens",
              "O trailer de arquivo declara total de registros diferente do número de linhas.",
              "Registro incluído ou removido sem atualizar o trailer de arquivo.",
              "Recalcule o total de registros, incluindo headers e trailers.",
              "trailer de arquivo, 24-29"),
        _info("contagem_titulos_divergente", "Contagem de títulos divergente", "contagens",
              "Na cobrança serviço 01, a soma das quantidades do trailer difere do número de segmentos P.",
              "Título incluído/removido ou quantidade gravada no bloco errado do trailer.",
              "Confira os quatro blocos de quantidade do trailer contra os segmentos P do lote.",
              "trailer de lote, 24-29, 47-52, 70-75 e 93-98"),
        _info("data_invalida", "Data inválida", "campos",
              "O campo de data não forma uma data válida em DDMMAAAA.",
              "Dia/mês trocados, data zerada ou campo deslocado.",
              "Grave uma data real no formato DDMMAAAA, sem separadores.",
              "campo apontado, 8 posições"),
        _info("detalhe_fora_de_lote", "Detalhe fora de lote", "estrutura",
              "Um registro tipo 3 apareceu sem header de lote aberto.",
              "Header de lote ausente ou trailer fechou o lote cedo demais.",
              "Coloque o detalhe entre o header e o trailer do lote correspondente.",
              "posição 8"),
        _info("empresa_divergente", "Bloco de empresa divergente", "empresa",
              "Inscrição, agência, conta ou nome no header de lote difere do header de arquivo.",
              "Lote gerado para outra empresa/conta ou cadastro desatualizado num dos headers.",
              "Use o mesmo bloco de empresa nos dois headers, conforme o convênio com o banco.",
              "18-32, 53-57, 59-70 ou 73-102"),
        _info("header_arquivo_ausente", "Header de arquivo ausente", "estrutura",
              "O primeiro registro não é o header de arquivo tipo 0.",
              "Arquivo começou direto num lote ou perdeu a primeira linha.",
              "Inclua o header de arquivo como primeiro registro.",
              "linha 1, posição 8"),
        _info("header_arquivo_duplicado", "Header de arquivo duplicado", "estrutura",
              "Há header de arquivo fora da primeira linha.",
              "Dois arquivos concatenados ou header repetido na geração.",
              "Mantenha um único header de arquivo, na linha 1.",
              "posição 8"),
        _info("hora_invalida", "Hora inválida", "campos",
              "O campo de hora não forma uma hora válida em HHMMSS.",
              "Hora zerada com minuto/segundo inválido ou campo deslocado.",
              "Grave uma hora real em HHMMSS, sem separadores.",
              "campo apontado, 6 posições"),
        _info("lote_divergente", "Registro em lote divergente", "estrutura",
              "Detalhe ou trailer traz número de lote diferente do header aberto.",
              "Registro copiado de outro lote ou numeração não atualizada.",
              "Faça o número do lote do registro igual ao do header do lote.",
              "4-7"),
        _info("lote_header_arquivo", "Lote do header de arquivo incorreto", "estrutura",
              "O header de arquivo não usa lote 0000.",
              "Numeração de lote aplicada também ao header de arquivo.",
              "Grave 0000 nas posições 4-7 do header de arquivo.",
              "4-7"),
        _info("lote_sem_detalhe", "Lote sem detalhe", "estrutura",
              "O lote foi fechado sem nenhum registro de detalhe.",
              "Lote vazio gerado por filtro sem resultados.",
              "Remova o lote vazio ou inclua os detalhes e recalcule contagens e somatórios.",
              "lote inteiro"),
        _info("lote_trailer_arquivo", "Lote do trailer de arquivo incorreto", "estrutura",
              "O trailer de arquivo não usa lote 9999.",
              "Numeração do último lote repetida no trailer de arquivo.",
              "Grave 9999 nas posições 4-7 do trailer de arquivo.",
              "4-7"),
        _info("nenhum_lote", "Nenhum lote no arquivo", "estrutura",
              "Não foi encontrado nenhum lote entre header e trailer de arquivo.",
              "Arquivo só com header/trailer ou headers de lote com tipo errado.",
              "Inclua ao menos um lote completo: header, detalhes e trailer.",
              "arquivo inteiro"),
        _info("nome_banco_vazio", "Nome do banco vazio", "avisos",
              "O nome do banco no header de arquivo está em branco.",
              "Cadastro do banco incompleto no gerador do arquivo.",
              "Preencha o nome do banco nas posições 103-132, se o manual do banco exigir.",
              "103-132", severity="warning"),
        _info("nome_empresa_vazio", "Nome da empresa vazio", "avisos",
              "O nome da empresa num header está em branco.",
              "Cadastro da empresa incompleto no gerador do arquivo.",
              "Preencha o nome da empresa nas posições 73-102 dos headers.",
              "73-102", severity="warning"),
        _info("operacao_invalida", "Tipo de operação inválido", "cabecalhos",
              "O tipo de operação do header de lote não é letra maiúscula nem dígito.",
              "Espaço, minúscula ou símbolo na posição 9 do header de lote.",
              "Use o caractere de operação previsto no manual do banco, em maiúscula.",
              "header de lote, posição 9"),
        _info("quebra_linha_mista", "Quebras de linha mistas", "avisos",
              "O arquivo mistura quebras LF e CRLF.",
              "Arquivo editado em sistemas diferentes ou concatenado.",
              "Padronize as quebras de linha; a maioria dos bancos aceita CRLF.",
              "arquivo inteiro", severity="warning"),
        _info("segmento_invalido", "Segmento inválido", "estrutura",
              "O código do segmento do detalhe não é uma letra maiúscula de A a Z.",
              "Segmento em minúscula, dígito ou campo deslocado.",
              "Grave a letra do segmento em maiúscula na posição 14.",
              "detalhe, posição 14"),
        _info("sem_quebra_final", "Sem quebra de linha final", "avisos",
              "O último registro não termina com quebra de linha.",
              "Exportador cortou a quebra final.",
              "Termine o arquivo com quebra de linha após o trailer.",
              "fim do arquivo", severity="warning"),
        _info("sequencia_detalhe", "Sequência de detalhes quebrada", "sequencias",
              "O número sequencial do detalhe não segue a ordem dentro do lote.",
              "Detalhe removido, duplicado ou reordenado sem renumerar.",
              "Renumere os detalhes do lote a partir de 00001, sem saltos nem repetições.",
              "detalhe, 9-13"),
        _info("sequencia_lote", "Sequência de lotes quebrada", "sequencias",
              "O número do lote não segue a sequência a partir de 0001.",
              "Lote removido, duplicado ou reordenado sem renumerar.",
              "Renumere os lotes a partir de 0001 e ajuste detalhes e trailers.",
              "header de lote, 4-7"),
        _info("somatorio_lote_divergente", "Somatório do lote divergente", "somatorios",
              "O total declarado no trailer difere da soma dos valores identificáveis do lote, em centavos.",
              "Valor alterado sem atualizar o trailer, ou total gravado em reais em vez de centavos.",
              "Some os valores dos detalhes em centavos e grave o total no trailer do lote.",
              "pagamento: detalhe A 120-134 e trailer 24-41; cobrança: detalhe P 85-99 e trailer 30-46, 53-69, 76-92, 99-115"),
        _info("tamanho_linha", "Registro com tamanho errado", "codificacao",
              "Um registro não tem exatamente 240 caracteres antes da quebra de linha.",
              "Campo cortado, espaço final removido por editor ou linha concatenada.",
              "Complete ou corte o registro para 240 posições sem deslocar os campos.",
              "registro inteiro"),
        _info("trailer_arquivo_ausente", "Trailer de arquivo ausente", "estrutura",
              "O último registro não é o trailer de arquivo tipo 9.",
              "Arquivo truncado ou trailer removido.",
              "Termine o arquivo com o trailer tipo 9 e as contagens recalculadas.",
              "última linha, posição 8"),
        _info("trailer_arquivo_precoce", "Trailer de arquivo precoce", "estrutura",
              "Há trailer de arquivo antes do fim do arquivo.",
              "Dois arquivos concatenados ou trailer repetido.",
              "Mantenha um único trailer de arquivo, como último registro.",
              "posição 8"),
        _info("trailer_lote_ausente", "Trailer de lote ausente", "estrutura",
              "Um lote não foi fechado com trailer tipo 5 antes do próximo bloco.",
              "Trailer removido ou novo lote iniciado sem fechar o anterior.",
              "Feche cada lote com trailer tipo 5, com contagem e somatórios recalculados.",
              "posição 8 do registro seguinte"),
        _info("trailer_lote_sem_lote", "Trailer de lote sem lote aberto", "estrutura",
              "Um trailer tipo 5 apareceu sem header de lote correspondente.",
              "Header removido ou trailer duplicado.",
              "Remova o trailer órfão ou inclua o header e os detalhes do lote.",
              "posição 8"),
        _info("valor_nao_permitido", "Valor fora do conjunto permitido", "campos",
              "Um campo de domínio fechado traz valor fora dos valores esperados.",
              "Código de remessa/retorno, tipo de registro ou inscrição com valor novo ou deslocado.",
              "Use um dos valores listados em 'esperado' no relatório; se o banco usa outro, confira o manual dele.",
              "campo apontado no relatório"),
    ]
}

RULE_GROUPS: dict[str, tuple[str, ...]] = {}
for _item in CATALOG.values():
    RULE_GROUPS.setdefault(_item.group, ())
    RULE_GROUPS[_item.group] += (_item.code,)


def explain_text(info: CodeInfo) -> str:
    return (
        f"{info.code} — {info.title}\n"
        f"grupo: {info.group} · severidade padrão: {info.severity}\n"
        f"posições: {info.positions}\n\n"
        f"O que significa:\n  {info.meaning}\n\n"
        f"Causa comum:\n  {info.likely_cause}\n\n"
        f"Como corrigir:\n  {info.fix}\n"
    )


def catalog_text() -> str:
    lines = ["Códigos de problema do CNAB Veritas", ""]
    for group in sorted(RULE_GROUPS):
        lines.append(f"[{group}]")
        for code in RULE_GROUPS[group]:
            item = CATALOG[code]
            lines.append(f"  {code:<34} {item.title}")
        lines.append("")
    lines.append("Detalhe de um código: cnab-veritas explain CODIGO")
    return "\n".join(lines) + "\n"


def catalog_payload() -> dict[str, object]:
    return {
        "tool": "cnab-veritas",
        "groups": {group: list(codes) for group, codes in sorted(RULE_GROUPS.items())},
        "codes": [
            {
                "code": item.code,
                "title": item.title,
                "group": item.group,
                "severity": item.severity,
                "positions": item.positions,
                "meaning": item.meaning,
                "likely_cause": item.likely_cause,
                "fix": item.fix,
            }
            for item in (CATALOG[code] for code in sorted(CATALOG))
        ],
    }
