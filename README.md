# CNAB Veritas

Valida a estrutura de arquivo CNAB 240 de remessa ou retorno antes de mandar para o banco ou importar o retorno.

Ele não tenta adivinhar regra de banco. Confere a parte estrutural comum do layout FEBRABAN/CNAB 240, aponta linha, coluna, campo, esperado e encontrado, e só confere somatório quando o segmento permite identificar o valor com segurança.

![Fluxo: arquivo CNAB 240 passa pela validação, gera relatórios e termina em decisão pelo código de saída](docs/assets/fluxo.png)

## Uso

```bash
pip install .
cnab-veritas remessa.cnab
cnab-veritas retorno.cnab --json relatorio.json --html relatorio.html --csv relatorio.csv
```

Exemplo incluído:

```bash
cnab-veritas examples/remessa-valida.cnab
cnab-veritas examples/retorno-com-erros.cnab
```

Saída real no exemplo com erros, que sai com código 1:

![Terminal rodando cnab-veritas no retorno com erros e listando os cinco erros com linha e coluna](docs/assets/terminal.png)

Os exemplos são sintéticos e podem ser gerados de novo:

```bash
python3 scripts/generate_examples.py
```

## Código de saída

- `0`: nenhum erro estrutural
- `1`: arquivo lido, mas com erro de validação
- `2`: erro de uso ou entrada, como arquivo inexistente ou relatório sobrescrevendo a entrada

## O que é conferido

Posições abaixo são 1-based e inclusive.

### Todos os registros

- exatamente 240 caracteres por registro, sem contar `LF` ou `CRLF`
- sem tabulação ou caractere de controle
- banco nas posições 1-3, numérico e igual no arquivo inteiro
- lote nas posições 4-7, numérico
- tipo de registro na posição 8: `0`, `1`, `3`, `5` ou `9`
- ordem: header de arquivo, um ou mais lotes, trailer de arquivo
- cada lote: header de lote, ao menos um detalhe e trailer de lote
- lotes numerados em sequência a partir de `0001`
- detalhe e trailer com o mesmo lote do header aberto
- detalhe com sequencial nas posições 9-13, em sequência a partir de `00001`
- segmento na posição 14, letra maiúscula de `A` a `Z`

### Header de arquivo, tipo 0

- lote `0000`
- posições 9-17, 133-142 e 212-240 em branco
- tipo de inscrição na posição 18: `1` ou `2`
- inscrição nas posições 19-32, agência 53-57 e conta 59-70 numéricas
- remessa/retorno na posição 143: `1` remessa ou `2` retorno
- data de geração 144-151 válida em `DDMMAAAA`
- hora de geração 152-157 válida em `HHMMSS`
- sequencial do arquivo 158-163 e versão do layout 164-166 numéricos

### Header de lote, tipo 1

- operação na posição 9 alfanumérica maiúscula
- serviço 10-11, forma de lançamento 12-13 e versão do layout do lote 14-16 numéricos
- posição 17 e posições 223-230 em branco
- mesmo bloco de empresa do header de arquivo: inscrição, agência, conta e nome

### Trailer de lote, tipo 5

- posições 9-17 em branco
- quantidade de registros do lote nas posições 18-23 igual a header + detalhes + trailer
- somatório, somente nos casos abaixo

### Trailer de arquivo, tipo 9

- lote `9999`
- posições 9-17 e 36-240 em branco
- quantidade de lotes nas posições 18-23
- quantidade total de registros nas posições 24-29

## Somatórios conferidos

Valores são comparados em centavos, como inteiros.

- **Pagamento, segmento A:** soma do valor do pagamento nas posições 120-134 de cada segmento A contra a somatória do trailer de lote nas posições 24-41.
- **Cobrança, serviço 01, segmento P:** soma do valor nominal do título nas posições 85-99 de cada segmento P contra a soma dos quatro valores totais do trailer de lote, posições 30-46, 53-69, 76-92 e 99-115. Também confere a soma das quantidades de títulos, posições 24-29, 47-52, 70-75 e 93-98, contra o número de segmentos P.

Fora desses casos, o relatório diz que o somatório foi pulado. Ele não inventa posição de valor para segmento ou serviço que não conhece.

## Relatórios

- texto no terminal
- JSON com resumo, conferências de somatório e lista de problemas
- HTML autocontido
- CSV com uma linha por problema

Cada problema traz severidade, código, linha, coluna, campo, esperado, encontrado e mensagem.

Relatório HTML do exemplo com erros:

![Relatório HTML do retorno com erros, com tabela de linha, coluna, campo, esperado, encontrado e mensagem](docs/assets/relatorio-html.png)

## Limites

- Não é homologação bancária e não substitui o validador do banco.
- Não valida regra específica de banco, convênio, carteira, ocorrência de retorno, dígito verificador, código de barras, linha digitável ou conteúdo de segmento além dos valores citados acima.
- Não corrige o arquivo.
- Não valida CNAB 400.
- Arquivo com layout de lote muito fora do padrão comum pode receber erro em campo reservado ou de empresa; nesse caso confira o manual do banco antes de alterar a remessa.

## Desenvolvimento

```bash
python3 -m unittest discover -s tests -v
```

Licença MIT.
