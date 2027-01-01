# Changelog

## 4.0.0

### Adicionado

- Validação em streaming, de passagem única: arquivo lido em blocos,
  registro a registro, sem guardar linhas nem detalhes — só agregados do
  lote aberto. Arquivo válido de 1.000.042 registros (242 MB) validou em
  cerca de 14 s com pico de memória abaixo de 5 MB nesta máquina.
- `--max-issues N` (padrão 10.000, `0` = sem limite): teto de problemas
  guardados por arquivo. Totais de erros/alertas e código de saída
  continuam exatos; o excedente é contado em `issues_omitted` e o
  relatório avisa. Baseline com resultado truncado é recusada.
- Resumo financeiro/somatórios limitados aos primeiros 10.000 lotes
  (`lote_summaries_omitted` conta o resto).
- Anonimização em streaming em duas passadas (`anonymize_path`), com
  teto de 8.192 bytes por registro e saída gravada via temporário
  renomeado só no fim.
- Tetos claros onde antes havia risco de memória/tempo: diff até
  250.000 registros por arquivo, configuração até 1 MB, baseline até
  64 MB — acima disso, erro de entrada com orientação, não travamento.
- Fuzzing/property tests na suíte: arquivos mutados (troca, corte,
  inserção, duplicação, truncamento, bytes de controle) em todos os
  pontos de entrada, com invariantes de anonimização conferidas.

### Corrigido

- Anonimização quebrava com exceção em letra como `ÿ`/`µ` (maiúscula fora
  do latin-1) e mudava comprimento com `ß`; campo de valor com dígito
  Unicode (`²`) também podia quebrar. Agora é tratado sem exceção e sem
  mudar o comprimento do registro.
- Anonimização perdia o `\r` final de arquivo sem quebra de linha final,
  mudando número/comprimento de registros. `\r` final sem `\n` é
  conteúdo e é preservado.
- Contagens do trailer de arquivo precoce eram conferidas contra os
  lotes vistos até ali; agora são conferidas contra o arquivo inteiro.

### Alterado (quebra de compatibilidade)

- Schema do relatório JSON: `3.0` → `4.0`. Resumo ganha `issues_stored`,
  `issues_omitted`, `max_issues` e `lote_summaries_omitted`;
  `sum_checks` ganha `items`, `min_cents`, `max_cents` e `average_cents`.
  Schema do diff: `2.0` → `3.0`, com `issues_truncated` no resumo.

## 3.0.0

### Adicionado

- Catálogo de códigos com `cnab-veritas explain CODIGO`, `explain --list` e
  saída JSON: significado, causa comum, correção, grupo, severidade e
  posições. Código desconhecido sugere o mais próximo. Regras do SARIF
  passam a trazer título, descrição e ajuda do catálogo.
- `cnab-veritas anonymize entrada saida`: cópia para suporte preservando
  registros, comprimentos, classes de caractere, estrutura, contagens,
  quebras de linha e problemas estruturais. Empresa, conta, nomes e payload
  dos detalhes viram fictícios consistentes; valores dos somatórios seguros
  são fictícios com trailer recalculado. Opções `--keep-bank`,
  `--keep-amounts` e `--report`.
- Regras ligáveis/desligáveis por `--config` JSON/TOML e por
  `--disable`/`--enable` de código ou grupo, com precedência documentada e
  contador de problemas suprimidos no relatório.
- Resumo financeiro por lote em texto, JSON e HTML: itens, calculado,
  declarado, diferença, menor, maior e média, só nos somatórios seguros;
  lote fora deles entra como `skipped`, sem valor inventado.
- Exemplos de configuração, arquivo anonimizado e relatório de anonimização;
  imagem nova no README gerada da saída real.

### Alterado (quebra de compatibilidade)

- Schema do relatório JSON: `2.0` → `3.0`. Resumo ganha `financial_summary`,
  `rules` e `disabled_issues`; campos anteriores continuam presentes.

## 2.0.0

### Adicionado

- Relatório SARIF 2.1.0 (`--sarif`) para CI/code scanning, com regras por
  código de problema, localização linha/coluna e fingerprint estável.
- Baseline para CI (`--write-baseline`, `--baseline`,
  `--fail-on-stale-baseline`): problema conhecido não quebra o build, problema
  novo quebra; entrada obsoleta é relatada.
- Validação em lote: vários arquivos e/ou diretórios (`--pattern`,
  `--recursive`), com relatórios agregados.
- `cnab-veritas diff antigo novo`: registros adicionados/removidos/alterados
  por intervalo de colunas e delta de problemas (novos x resolvidos), em
  texto, JSON e HTML.
- Validações estruturais novas, documentadas: consistência do bloco de
  empresa entre header de arquivo e de lote (`empresa_divergente`), BOM UTF-8
  (`bom_detectado`) e alertas de quebra de linha mista, ausência de quebra
  final e nome do banco vazio.
- Fingerprint por problema nos relatórios JSON/CSV/SARIF.
- `--format json` para imprimir o relatório JSON no terminal.

### Corrigido

- Campo numérico com caractere como `²` (latin-1) não quebra mais com
  exceção: dígitos são estritamente ASCII e o problema é apontado.
- CSV neutraliza injeção de fórmula em planilha (célula começando com
  `=`, `+`, `-` ou `@`).
- Direção remessa/retorno vem só do header de arquivo da linha 1; header
  duplicado não sobrescreve o resumo.

### Alterado (quebra de compatibilidade)

- Schema do relatório JSON: `1.0` → `2.0`. Em lote, o JSON é um objeto com
  `files`; arquivo único mantém os campos de topo e ganha
  `suppressed_issues`.
- CSV ganha as colunas `file` e `fingerprint`.
- Arquivo que a v1 aceitava pode passar a apontar `empresa_divergente` ou
  `bom_detectado`, e a gerar alertas novos (alertas não mudam o código de
  saída).

## 1.0.0

- Validação estrutural CNAB 240 de remessa e retorno.
- Conferência de tamanho de registro, ordem de header/lotes/trailer, sequência
  de lote e detalhe, banco consistente e campos comuns de header.
- Contagens de lote e arquivo.
- Somatório de pagamento no segmento A e de cobrança no serviço 01, segmento P.
- Relatórios em texto, JSON, HTML e CSV.
- Exemplos sintéticos reproduzíveis e CI em Python 3.10, 3.11 e 3.12.
