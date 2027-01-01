# Changelog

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
