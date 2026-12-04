# Guerreiros — G1: piloto com Apps Script vinculado à planilha

## Objetivo e escopo

O histórico inicial de **Humberto**, conta Lichess **Humberto_M**, abrange os **24 meses de calendário anteriores à primeira execução**. A importação é incremental por mês, começando pelos meses mais recentes. São consideradas **exclusivamente partidas públicas, ranqueadas (rated) e terminadas**, de todas as modalidades; informações de variantes permanecem separadas dos jogos convencionais.

Esta implementação **não altera a planilha do campeonato** e não depende da PR #17 (login Lichess, em espera).

## Estrutura de arquivos e responsabilidade

- Pasta principal do Google Drive: [Reinos do Xadrez](https://drive.google.com/drive/folders/1pLrJhP0G_IcRoPXokXDs0aLN4lh8jI7T).
- Subpasta: [Guerreiros / Humberto_M](https://drive.google.com/drive/folders/1Yy2QjnJ0SDsqpK4alfWfOHrwq13doLLY).
- Arquivo destinado ao piloto: [Guerreiros — Humberto_M](https://docs.google.com/spreadsheets/d/1klHzciIsyFdEEtDntK2vjOcLPj_yJ941hUcYT_bNt6E/edit).
- Planilha oficial do campeonato: [Campeonato de Xadrez](https://docs.google.com/spreadsheets/d/1YlGQwfYdT_J633frIN_wPiW3ExYqjC1gcum2xi1KwGc/edit).

A planilha do piloto **já existe e está inicializada**, porém **a automação ainda precisa ser instalada e autorizada uma vez pelo proprietário**. Os arquivos do Apps Script no repositório são o código-fonte versionado; enviar a PR ao GitHub **não instala nem executa** automaticamente código no Apps Script do Google.

Abas da planilha do piloto:

| Aba | Conteúdo |
| --- | --- |
| Partidas | Uma linha por jogo, com ID, datas em epoch ms, resultado, cor, ratings, modalidade, variante, ECO, abertura, URL. ID é a chave lógica de deduplicação. |
| Controle | Uma linha por mês/intervalo processado, momento da consulta, contagem e sinalização de mês completo. |
| Configuracao | Nick, versão do esquema e data inicial fixa (sinceMs). |

**Não renomear** as abas ou cabeçalhos e não modificar as linhas de controle manualmente.

## Instalação inicial — passo a passo

A instalação usa **sua conta Google** e um novo projeto Apps Script **vinculado exclusivamente à planilha do jogador**. Não é preciso criar conta de serviço, gerar chave JSON ou configurar segredos no GitHub.

1. Abra a planilha [Guerreiros — Humberto_M](https://docs.google.com/spreadsheets/d/1klHzciIsyFdEEtDntK2vjOcLPj_yJ941hUcYT_bNt6E/edit) e selecione **Extensões → Apps Script**. Não abra o Apps Script a partir da planilha oficial.
2. No novo projeto, atribua o nome **Guerreiros — Coletor Lichess**.
3. No editor, abra **Código.gs / Code.gs** e substitua todo o conteúdo padrão pelo conteúdo integral do arquivo **[apps-script/guerreiros/Code.gs](https://github.com/leumattiello/SiteDoCampeonato/blob/feat/guerreiros-g1-coletor-rated-humberto/apps-script/guerreiros/Code.gs)**, da versão aprovada na PR #18.
4. Em **Configurações do projeto**, habilite **Mostrar arquivo de manifesto appsscript.json no editor**. No manifesto, substitua o conteúdo pelo **[apps-script/guerreiros/appsscript.json](https://github.com/leumattiello/SiteDoCampeonato/blob/feat/guerreiros-g1-coletor-rated-humberto/apps-script/guerreiros/appsscript.json)**. Salve.
5. Na lista de funções, selecione **guerreirosConsultarStatus** e clique em **Executar**. Autorize o script na sua própria conta Google, quando solicitado. Ele apenas consulta a estrutura e não escreve nem acessa o Lichess.
6. Selecione **guerreirosTestarUmaJanela** e execute manualmente. Essa função realiza **uma** janela de coleta real, começando pelo mês atual. Verifique na aba **Partidas** os IDs/resultado/rating, e na aba **Controle** a janela registrada. Use **Executions / Execuções** ou o histórico do editor para consultar logs e erros. Se o Lichess recusar a consulta, **não** marque o mês como concluído manualmente.
7. Quando o teste estiver homologado, selecione **guerreirosInstalarAgendamento** e execute **uma vez**. Um acionador temporal diário executará **guerreirosSincronizar**, até duas janelas por execução (incluindo atualização do mês corrente).
8. Para interromper a coleta, execute **guerreirosDesativarAgendamento** ou desative o acionador no editor. Para consultar o estado sem nova coleta, execute **guerreirosConsultarStatus**.

**Não execute o instalador de acionadores na planilha oficial.** O código verifica o ID da planilha em todas as operações de leitura e gravação, interrompendo se o projeto não estiver vinculado a `Guerreiros — Humberto_M`.

### Autorizações

O manifesto pede apenas:

- `spreadsheets.currentonly`: acesso à planilha à qual o projeto está vinculado;
- `script.external_request`: consulta à API pública Lichess pelo `UrlFetchApp`;
- `script.scriptapp`: criação/remoção do acionador temporal.

A autorização inicial é do usuário que executa o script, e o acionador instalado roda sob a autorização desse usuário.

## Como funciona e por que não perde jogos

- A própria planilha é a fonte persistente: **não depende de cache efêmero do GitHub Actions**.
- `Configuracao!B4` registra o marco inicial de 24 meses, na primeira execução, sem recalcular a origem nas próximas execuções.
- O coletor consulta o Lichess com `rated=true`, `finished=true`, `ongoing=false`, `moves=false`, `opening=true` e formato NDJSON. Jogos amistosos, abortados e não terminados são excluídos.
- `UrlFetchApp` recebe respostas em memória; por isso o coletor usa o limite **250 partidas por requisição** e **divide recursivamente a janela** se receber 250 jogos. Uma consulta cheia nunca é tratada como confirmação de cobertura completa. A janela só termina quando todas as subdivisões são processadas.
- A versão inicial limita as requisições por execução, o tempo e o tamanho dos dados. Se algum limite for alcançado, a janela não é marcada como concluída.
- A gravação é por blocos. O coletor verifica os IDs já existentes, acrescenta só os ausentes, relê a planilha e **somente então** marca o mês como concluído na aba Controle. Se o processo for interrompido antes do último passo, a próxima execução retoma sem duplicar registros.
- Meses históricos completos são preservados; o mês corrente é atualizado no máximo uma vez a cada 24 horas.
- Uma resposta HTTP 429 interrompe a coleta e impede novas consultas por pelo menos 60 segundos. A próxima execução agendada retoma naturalmente.
- Nenhum PGN, lance individual ou avaliação de computador é armazenado nesta entrega.
- O código usa `LockService` para evitar duas sincronizações simultâneas no mesmo projeto e verifica a identidade da planilha **antes** de tocar em dados.

## Testes e validação

Na raiz do repositório:

    npm test
    python3 -m unittest discover -s tests -p 'test_collect_guerreiros.py' -v

Os testes Node simulam as APIs do Google e do Lichess **sem fazer chamadas de rede**, e cobrem filtros rated, posição/resultado, idempotência e retomada após interrupção, paginação por subdivisão, limite de HTTP 429, marcadores mensais e bloqueio contra instalação na planilha oficial. Os testes Python mantêm verificações independentes sobre normalização e coleta pública.

A PR continua gerando uma amostra anônima do Lichess em um artefato de teste para conferir a disponibilidade da API; essa amostra não grava na planilha.

**Importante:** os testes de CI verificam a lógica, mas **não substituem a execução manual real do novo Apps Script**, que exige autorização do proprietário no editor do Google.

## Limitações / próximas entregas

- **G1:** coleta e persistência de Humberto, últimos 24 meses, ampliáveis progressivamente em trabalhos posteriores.
- **G2:** motor estatístico a partir dos registros, independente do Apps Script de gravação.
- **G3–G6:** ficha de Guerreiro, desempenho, repertório e recomendações justificadas.
- Um histórico muito volumoso pode exigir leitura paginada ou outra solução de armazenamento. O limite operacional de 50 mil linhas aplica-se **ao piloto atual**.
- O script vinculado fica no ambiente Google do proprietário; o repositório guarda a fonte versionada. Alterações futuras no repositório precisam ser atualizadas no projeto Apps Script para entrar em produção.

Referências: [Lichess API](https://lichess-org.github.io/api/#tag/Games/operation/apiGamesUser), [Cotas Apps Script](https://developers.google.com/apps-script/guides/services/quotas), [Acionadores temporais](https://developers.google.com/apps-script/guides/triggers/installable).
