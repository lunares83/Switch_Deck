# SwitchDeck V1.0 — referência de preservação

Registro de 19/12/2026, etapa 0. A distribuição local de referência está em
[`Versions/V_1.0/`](../../Versions/V_1.0/). O [manifesto SHA-256](SHA256SUMS)
identifica seus 22 arquivos pelos bytes observados nessa data. Os caminhos
partem da raiz do projeto.

O repositório apontava para `main` em
`7e93663fcbc2b38de892d9e46bd6aef4cc68dca7`. Esse identificador situa a
leitura dos fontes. A origem exata dos binários publicados ainda precisa
ser confirmada por um processo de reprodução independente.

## Distribuição de referência

| Arquivo relativo a `Versions/V_1.0/` | Bytes | SHA-256 |
|---|---:|---|
| `PC/configurator.exe` | 46.218.940 | `4669bf69abdf0d3cdff342f693097509584361bb6a5b8fbc9098a474337a8547` |
| `PC/receiver.exe` | 21.209.654 | `97203ee420d97d31906bbbef1957ed4e68a0f65a8e151d2d2fecc2f9da9857c2` |
| `SD_SWITCH/switch/streamdeck_proto/streamdeck_proto.nro` | 7.517.635 | `81696d80e978c575c1200e76f075462ab8874bc96bbc35c1b3eea51a592ff082` |
| `Switchdeck_V1.0.rar` | 70.058.969 | `5af4432077fba948fb8be79db58eda78add493234fd22c12af60ada2079a3fee` |

### Conferências realizadas

- Os 21 arquivos lidos em memória do RAR coincidiram por SHA-256 com os
  arquivos correspondentes nas pastas `PC/` e `SD_SWITCH/`. O manifesto
  cobre também o próprio RAR.
- Os dois executáveis de `PC/` coincidiram com os respectivos arquivos em
  `source/` e `source/dist/`. O NRO coincidiu com `streamdeck_proto.nro`
  na raiz.
- O `config.json` e os oito PNG de `icons/` coincidiram entre PC, Switch
  e `source/`. As cópias de trabalho ficam fora do manifesto para que a
  evolução do código não invalide a conferência do acervo.
- A conferência foi local. Não houve comparação com um download público,
  compilação ou execução dos aplicativos. Os critérios funcionais abaixo
  permanecem pendentes de testes.

## Como conferir a integridade

Na raiz do projeto, use o PowerShell abaixo. Ele lê os arquivos soltos e
o RAR como um único arquivo compactado. Uma divergência no RAR exige nova
conferência do conteúdo interno. O procedimento não sobrescreve arquivos.

```powershell
$linhas = @(Get-Content -LiteralPath 'docs/v1.0/SHA256SUMS' -ErrorAction Stop)
if ($linhas.Count -ne 22) { throw 'Quantidade inesperada de registros' }
$vistos = @{}
foreach ($linha in $linhas) {
    if ($linha -cnotmatch '^([0-9a-f]{64})  (Versions/V_1\.0/.+)$') {
        throw "Registro inválido em SHA256SUMS — $linha"
    }
    $esperado = $Matches[1]
    $caminho = $Matches[2]
    if ($vistos.ContainsKey($caminho)) { throw "Registro duplicado — $caminho" }
    $vistos[$caminho] = $true
    $atual = Get-FileHash -LiteralPath $caminho -Algorithm SHA256 -ErrorAction Stop
    if ($atual.Hash -ne $esperado) { throw "Conteúdo divergente — $caminho" }
}
'22 arquivos conferidos com sucesso.'
```

Se um arquivo estiver ausente, confira se a cópia local contém a distribuição
completa. O padrão `*.nro` consta no [`.gitignore`](../../.gitignore).
Em caso de divergência, preserve o manifesto e investigue em uma cópia
separada. Alterações de fim de linha no JSON também mudam o hash.
O manifesto permite detectar diferenças, mas a recuperação exige uma cópia
íntegra dos arquivos. Para testar futuras versões, use pastas independentes
e mantenha o acervo original sem alterações.

## Contrato funcional da V1.0

Os comportamentos abaixo foram identificados nos fontes
[`main.cpp`](../../source/main.cpp), [`configurator.py`](../../source/configurator.py)
e [`receiver.py`](../../source/receiver.py). Cada linha descreve uma verificação
de regressão para uma futura sessão de testes.

| ID | Comportamento a preservar | Critério de aceitação |
|---|---|---|
| F01 | Grade | Configurator e Switch mostram cinco colunas e três linhas. |
| F02 | Posições | Os 15 botões seguem a ordem por linha, de cima para baixo e da esquerda para a direita. |
| F03 | Páginas | O Configurator permite editar as páginas 1 a 10 de forma independente. |
| F04 | Toque | O primeiro contato aciona o botão uma vez. Manter o dedo pressionado não repete a ação. |
| F05 | Aplicativos | `open_app` usa o destino de `path` da posição escolhida no PC. |
| F06 | URLs | `open_url` solicita a abertura da URL configurada. Conferir também os parâmetros. |
| F07 | Atalhos | `hotkey` usa a combinação de teclas de `keys` na ordem configurada. |
| F08 | Navegação | `goto_page` exibe a página indicada em `page`, inclusive no retorno à primeira página. |
| F09 | Ícones | O ícone escolhido aparece no editor e na posição correspondente no Switch após a exportação. |
| F10 | Endereço | O IP salvo em `pc_ip` é utilizado pelo Switch na inicialização. |
| F11 | Salvamento local | Reabrir o Configurator preserva páginas, ações, ícones, IP e página selecionada. |
| F12 | Exportação | A pasta selecionada no SD recebe `config.json` e os ícones utilizados. |
| F13 | Portabilidade | Os executáveis localizam a configuração ao lado do EXE mesmo quando iniciados de outro diretório. |
| F14 | Transporte | O Receiver reconhece `BTN_PRESS <página> <botão>` com terminador LF sobre TCP IPv4 na porta 5555. |
| F15 | Estado visual | A conexão inicial bem-sucedida produz fundo verde e a falha inicial produz fundo vermelho. |
| F16 | Botão Y | O Switch relê o JSON e invalida o cache de texturas. Ícones atualizados aparecem sem reiniciar. |
| F17 | Botão + | O loop principal termina e libera os recursos do aplicativo. |
| F18 | Compatibilidade | Perfis legados sem versão explícita mantêm o mapeamento das ações após leitura. |
| F19 | Uso offline | A navegação entre páginas funciona mesmo sem o Receiver conectado. |
| F20 | Estrutura do SD | O NRO encontra o perfil e os ícones em `sdmc:/switch/streamdeck_proto/`. |

### Perfil de exemplo e limitações conhecidas

O [perfil distribuído](../../Versions/V_1.0/PC/config.json) usa `pc_ip`,
`current_page` e `pages`. As chaves seguem o padrão `p1` a `p10` e
`b1` a `b15`. A opção `empty` do editor remove a entrada. Posições sem
entrada são válidas. Os caminhos de ícones são relativos à pasta do perfil.

| Página | b1 | b2 | b3 | b15 |
|---|---|---|---|---|
| p1 | Bloco de Notas | Calculadora | Ir para p2 | URL de doação |
| p2 | URL do site | Ctrl + Shift + Esc | Voltar a p1 | URL de doação |

O Switch envia os índices ao PC antes de avaliar a navegação. O Receiver
consulta o perfil carregado na inicialização. Perfis diferentes podem
associar ações distintas à mesma posição. O protocolo da V1.0 não autentica
o dispositivo nem confirma a execução. O fundo reflete o descritor local e
pode ficar desatualizado após perda de conexão. O botão Y não reaplica o IP
nem a página inicial. Essas limitações documentam a versão e podem ser
corrigidas sem comprometer os critérios acima.

## Ambiente local de referência

Versões identificadas durante o reconhecimento e a auditoria. A cadeia
original de geração dos binários ainda não foi comprovada.

| Área | Componentes |
|---|---|
| Windows | Python 3.12.10, pip 26.0.1, PySide6 6.10.2, PyAutoGUI 0.9.54, Pillow 12.2.0 |
| Empacotamento | PyInstaller 6.20.0, receitas locais `source/configurator.spec` e `source/receiver.spec` |
| Switch | devkitPro com devkitA64 r29.2-1, GCC AArch64 15.2.0, libnx 4.12.0-1, switch-tools 1.13.1-1 |
| Gráficos e build | SDL2 2.28.5, SDL2_image 2.0.4, GNU Make 4.4.1, MSYS2, [Makefile](../../Makefile) |

O launcher `py` e o comando `python` apontavam para versões diferentes.
Para futura reprodução, selecionar explicitamente Python 3.12.10.
Os arquivos `.spec` estão ignorados pelo Git. O nome de saída do Makefile
deriva do diretório de compilação, originalmente `streamdeck_proto`.
Ficam pendentes a reprodução em ambiente isolado e os testes funcionais
no Windows e no Nintendo Switch físico.
