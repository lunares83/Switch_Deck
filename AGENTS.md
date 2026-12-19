# SwitchDeck — instruções de desenvolvimento

## Comunicação e escopo

- Responda sempre em português brasileiro.
- Altere apenas as funcionalidades incluídas no escopo solicitado.
- Documente as alterações relevantes e informe os riscos de regressão.
- Diferencie os testes realizados, com seus resultados, dos testes pendentes.

## Preservação da V1.0

- Consulte `docs/v1.0/README.md` antes de fazer alterações e respeite os critérios funcionais F01 a F20.
- Considere `source/` o diretório principal do código-fonte.
- Trate `Versions/` como acervo histórico imutável.
- Preserve a distribuição original da V1.0. Nunca sobrescreva os binários originais, inclusive as cópias na raiz, em `source/` e em `source/dist/`.
- Mantenha a compatibilidade com os perfis JSON existentes, inclusive os que não declaram uma versão de formato.

## Ambiente e implementação

- Use Python 3.12.10 como versão de referência e o ambiente devkitPro já instalado para o Nintendo Switch.
- Use diretórios separados para compilações de desenvolvimento e de testes. Mantenha as saídas fora dos caminhos dos binários originais.
- Priorize o desempenho e o baixo consumo de CPU, GPU, memória e bateria no Switch.
- Evite dependências desnecessárias e reescritas completas sem justificativa técnica.

## Git e autorizações

- Não modifique diretamente a branch `main`. Trabalhe em uma branch de desenvolvimento.
- Não faça commits, pushes ou merges sem autorização explícita do usuário.
- Não publique releases sem autorização explícita do usuário.
- Não instale nem atualize dependências sem autorização explícita do usuário.
- Não execute o Receiver nem acione ações reais configuradas no computador sem autorização explícita do usuário.
