# CNAB Veritas

Valida a estrutura de arquivo CNAB 240 de remessa ou retorno antes de mandar
para o banco ou importar o retorno — um arquivo, um lote de arquivos, ou a
diferença entre duas versões do mesmo arquivo.

Ele não tenta adivinhar regra de banco. Confere a parte estrutural comum do
layout FEBRABAN/CNAB 240, aponta linha, coluna, campo, esperado e encontrado,
e só confere somatório quando o segmento permite identificar o valor com
segurança.

![Fluxo: arquivo CNAB 240 passa pela validação, baseline, relatórios e termina em decisão pelo código de saída](docs/assets/fluxo.png)

> **v4.0.0:** validação em streaming para arquivo grande, teto de memória
> explícito e fuzzing com arquivos mutados na suíte de testes.
> Histórico completo em [`CHANGELOG.md`](CHANGELOG.md).

## Uso

```bash
pip install .

cnab-veritas remessa.cnab
cnab-veritas retorno.cnab --json relatorio.json --html relatorio.html --csv relatorio.csv
cnab-veritas retorno.cnab --sarif relatorio.sarif        # GitHub code scanning / CI
cnab-veritas remessas/ --recursive                       # lote: diretório, padrão *.cnab
cnab-veritas a.cnab b.cnab c.cnab --json lote.json       # lote: vários arquivos
cnab-veritas diff remessa-ontem.cnab remessa-hoje.cnab   # o que mudou entre versões
cnab-veritas explain somatorio_lote_divergente           # o que o código significa
cnab-veritas explain --list                              # catálogo completo
cnab-veritas anonymize retorno.cnab retorno-anonimizado.cnab
cnab-veritas retorno.cnab --config regras.json           # regras ligáveis/desligáveis
cnab-veritas retorno-grande.cnab --max-issues 1000       # teto de problemas guardados
cnab-veritas retorno.cnab --disable avisos --enable nome_banco_vazio
```

Exemplos incluídos (sintéticos, reproduzíveis com
`python3 scripts/generate_examples.py`):

```bash
cnab-veritas examples/remessa-valida.cnab
cnab-veritas examples/retorno-com-erros.cnab
cnab-veritas diff examples/remessa-valida.cnab examples/retorno-com-erros.cnab
```

Saída real no exemplo com erros, que sai com código 1:

![Terminal rodando cnab-veritas no retorno com erros e listando os cinco erros com linha e coluna](docs/assets/terminal.png)

Relatório HTML do mesmo exemplo:

![Relatório HTML do retorno com erros, com tabela de linha, coluna, campo, esperado, encontrado e código](docs/assets/relatorio-html.png)

Diff entre as duas versões de exemplo:

![Terminal rodando cnab-veritas diff e listando registros alterados por intervalo de colunas e problemas novos](docs/assets/diff.png)

Explain, anonimização e resumo financeiro do exemplo com erros:

![Terminal mostrando explain de somatorio_lote_divergente, anonimização preservando cinco erros e resumo financeiro do lote](docs/assets/v3.png)

Arquivo grande com teto de problemas guardados (totais continuam exatos):

![Terminal mostrando validação com --max-issues 3, problemas omitidos pelo teto e totais exatos](docs/assets/v4.png)

As imagens são geradas a partir da saída real da ferramenta com
`python3 scripts/generate_readme_assets.py` (requer Pillow só para gerar os
assets; a ferramenta não depende dele).

## Baseline para CI

Problema conhecido não precisa quebrar o build para sempre — mas problema
novo, sim:

```bash
cnab-veritas retorno.cnab --write-baseline baseline.json   # grava os problemas atuais
cnab-veritas retorno.cnab --baseline baseline.json         # só problema novo sai com 1
cnab-veritas retorno.cnab --baseline baseline.json --fail-on-stale-baseline
```

O casamento usa fingerprint (código + campo + esperado + encontrado), sem
linha/coluna: inserir registros não invalida a baseline, mas uma ocorrência a
mais do mesmo problema conta como nova. Entrada que não casa mais é
"obsoleta" (o problema foi corrigido) e é relatada; com
`--fail-on-stale-baseline`, ela também sai com código 1, para a baseline
encolher junto com as correções. Problemas suprimidos aparecem no JSON
(`suppressed_issues`) e no SARIF como `suppressions`.

## Diff entre versões

`cnab-veritas diff antigo novo` compara registro a registro: adicionados,
removidos e alterados com os intervalos de colunas que mudaram, mais o delta
de problemas de validação (novos x resolvidos). Sai com `0` se os arquivos
forem idênticos, `1` se houver diferença. `--json` e `--html` gravam o diff.

## Catálogo de códigos

Todo código que o validador emite está no catálogo, com significado, causa
comum, correção, grupo, severidade e posições quando elas são fixas:

```bash
cnab-veritas explain empresa_divergente
cnab-veritas explain --list
cnab-veritas explain --list --format json
```

Código digitado errado sai com `2` e sugere o mais próximo. As regras do
SARIF usam o mesmo catálogo, então o alerta no GitHub já vem com a explicação
e a correção.

## Anonimização para suporte

Arquivo de retorno real não precisa ir inteiro para o suporte do banco ou de
um fornecedor:

```bash
cnab-veritas anonymize retorno.cnab retorno-anonimizado.cnab --report anon.json
cnab-veritas anonymize retorno.cnab saida.cnab --keep-bank
cnab-veritas anonymize retorno.cnab saida.cnab --keep-amounts
```

A cópia preserva número de registros, comprimento, classes de caractere,
estrutura, contagens, quebras de linha e os problemas estruturais — arquivo
válido continua válido, somatório divergente continua divergente, divergência
de empresa/banco continua divergente. Inscrição, agência, conta, nomes e o
payload dos detalhes viram valores fictícios consistentes; valores dos
somatórios seguros viram fictícios com a mesma ordem de grandeza e o trailer
é recalculado. `--keep-bank` mantém o código do banco e `--keep-amounts`
mantém valores e totais reais.

Limite honesto: campo específico de banco que codifique dado em pontuação ou
espaços pode escapar. Confira a cópia antes de enviar, como qualquer anexo.
Exemplo gerado: `examples/retorno-anonimizado.cnab`, com relatório em
`examples/demo-anonymize.json`.

## Regras ligáveis e desligáveis

Por arquivo JSON ou TOML (TOML requer Python 3.11+; JSON funciona em todos):

```json
{
  "disabled_groups": ["avisos"],
  "rules": {"nome_banco_vazio": true, "somatorio_lote_divergente": false}
}
```

```bash
cnab-veritas retorno.cnab --config regras.json
cnab-veritas retorno.cnab --disable avisos --enable nome_banco_vazio
```

Grupos: `avisos`, `cabecalhos`, `campos`, `codificacao`, `contagens`,
`empresa`, `estrutura`, `sequencias` e `somatorios`. Precedência: linha de
comando vence o arquivo; dentro do arquivo, `rules` vence as listas
`disabled_*`. Desligar suprime só a emissão do problema — estrutura,
contagens e resumo financeiro continuam calculados — e o relatório registra
o que foi desligado e quantos problemas foram suprimidos assim. Exemplo em
`examples/regras-exemplo.json`.

## Resumo financeiro por lote

Texto, JSON e HTML trazem, por lote: serviço, detalhes, segmentos, itens,
total calculado e declarado em centavos e em reais, diferença, menor, maior
e média — somente nos somatórios seguros (pagamento segmento A e cobrança
serviço 01 segmento P, esta com contagem de títulos). Lote fora desses casos
entra como `skipped`, sem valor inventado.

## Código de saída

- `0`: nenhum erro estrutural novo (alertas e problemas da baseline permitidos);
  no diff, arquivos idênticos
- `1`: arquivo lido, mas com erro de validação novo; no diff, há diferença
- `2`: erro de uso ou entrada, como arquivo inexistente, baseline ilegível ou
  relatório sobrescrevendo a entrada

## O que é conferido

Posições 1-based e inclusive. Além de tudo que a v1 conferia (tamanho de
registro, banco consistente, ordem header/lotes/trailer, sequências de lote e
detalhe, segmento, campos comuns de header, contagens e os somatórios
identificáveis), a v2 acrescenta:

- **Bloco de empresa consistente** entre header de arquivo e header de lote:
  inscrição (18-32), agência (53-57), conta (59-70) e nome (73-102) precisam
  ser os mesmos (`empresa_divergente`). A v1 documentava "mesmo bloco", mas só
  conferia cada header isolado.
- **BOM UTF-8** no início do arquivo é erro (`bom_detectado`): ele desloca
  todas as posições do primeiro registro.
- **Dígitos estritamente ASCII** nos campos numéricos. A v1 usava
  `str.isdigit()`, que aceita caracteres como `²` (latin-1) e depois quebrava
  em `int()` com exceção em vez de apontar o problema.
- **Alertas** (não mudam o código de saída): quebra de linha mista LF/CRLF
  (`quebra_linha_mista`), ausência de quebra final (`sem_quebra_final`) e nome
  do banco vazio nas posições 103-132 (`nome_banco_vazio`).

### Somatórios conferidos

Valores comparados em centavos, como inteiros, somente nos casos
identificáveis com segurança — pagamento segmento A (120-134 contra trailer
24-41) e cobrança serviço 01 segmento P (85-99 contra os quatro totais do
trailer, com contagem de títulos). Fora desses casos, o relatório diz que o
somatório foi pulado. Nenhuma posição de valor é inventada para segmento ou
serviço desconhecido.

## Relatórios

Texto no terminal, JSON (schema 4.0; em lote, objeto com `files`), HTML
autocontido, CSV (com coluna `file` e neutralização de injeção de fórmula em
planilha) e SARIF 2.1.0 para CI/code scanning. Cada problema traz severidade,
código, linha, coluna, campo, esperado, encontrado, mensagem e fingerprint.

Relatórios de demonstração gerados dos exemplos ficam em `examples/`
(`demo-report.json/html/csv/sarif`, `demo-diff.json`, `demo-anonymize.json` e
`retorno-anonimizado.cnab`).

## Arquivo grande e limites de memória

A validação é de passagem única, em streaming: o arquivo é lido em blocos,
registro a registro, e nenhum detalhe fica guardado — só agregados do lote
aberto. Medido nesta máquina: arquivo válido de 1.000.042 registros
(242 MB) validou em cerca de 14 s com pico de memória da ferramenta abaixo
de 5 MB. Registro único gigante (linha sem quebra) é contado em blocos,
sem carregar a linha.

O que tem teto, explícito:

- **Problemas guardados:** `--max-issues` (padrão 10.000 por arquivo;
  `0` = sem limite). Acima do teto, os problemas são contados em
  `issues_omitted` e os totais de erros/alertas e o código de saída
  continuam exatos — só a lista detalhada é parcial, e o relatório avisa.
  Baseline com resultado truncado é recusada (seria incompleta): aumente
  `--max-issues` para usar baseline nesse arquivo.
- **Resumos por lote:** resumo financeiro e somatórios dos primeiros
  10.000 lotes; o resto é contado em `lote_summaries_omitted`. Contagens
  gerais continuam exatas.
- **Diff:** até 250.000 registros por arquivo. O pareamento guarda os dois
  arquivos e pode custar tempo quadrático no pior caso; acima do teto sai
  com código 2 e a orientação de validar cada versão e comparar os
  relatórios.
- **Anonimização:** também em streaming (duas passadas), com teto de
  8.192 bytes por registro — registro CNAB tem 240; acima disso é erro
  claro, não estouro de memória, e a saída parcial não substitui o destino.
- **Configuração e baseline:** arquivos de regras até 1 MB e baseline até
  64 MB; acima disso, erro de entrada.

Em lote de vários arquivos, cada arquivo respeita os tetos acima, mas os
resultados de todos ficam em memória para o relatório agregado.

## Limites

- Não é homologação bancária e não substitui o validador do banco.
- Não valida regra específica de banco, convênio, carteira, ocorrência de
  retorno, dígito verificador, código de barras, linha digitável ou conteúdo
  de segmento além dos valores citados. Campo que depende de manual de banco
  é fora de escopo, não chute de posição.
- Não corrige o arquivo. Não valida CNAB 400.
- Arquivo com layout de lote muito fora do padrão comum pode receber erro em
  campo reservado ou de empresa; confira o manual do banco antes de alterar a
  remessa.
- A baseline casa por fingerprint sem posição: trocar um problema por outro
  idêntico em outro registro não é detectado como novo.
- O diff pareia registros alterados por posição no bloco de mudança; mover
  registros de lugar aparece como remoção + adição.
- Anonimização reduz exposição, não é garantia formal: confira a cópia antes
  de enviar. A diferença exata de um somatório divergente não é preservada,
  só o fato de divergir; use `--keep-amounts` se o suporte precisar dela.
- Regra desligada não valida nada no lugar: problema suprimido por
  configuração não aparece como erro, só no contador `disabled_issues`.

## Desenvolvimento

```bash
python3 -m unittest discover -s tests -v
python3 scripts/generate_examples.py
python3 scripts/generate_readme_assets.py   # requer Pillow
```

Licença MIT.
