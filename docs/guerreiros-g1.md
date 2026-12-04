# Guerreiros — Entrega G1: partidas ranqueadas com persistência no Google Sheets

## Escopo aprovado

- **Primeiro jogador:** Humberto, Lichess: `Humberto_M`.
- **Somente partidas públicas ranqueadas** (`rated=true`) e encerradas.
- Todas as modalidades; `variant`, `speed` e `perf` preservados separadamente.
- **Período inicial:** 24 meses de calendário contados da primeira execução bem-sucedida, com ampliação histórica planejada para entrega futura.
- Sem consulta ou alteração à planilha oficial **Campeonato de Xadrez**. Sem dependência de login OAuth do Lichess (PR #17 permanece em espera).

## Estrutura verificada no Google Drive

- Pasta principal: [Reinos do Xadrez](https://drive.google.com/drive/folders/1pLrJhP0G_IcRoPXokXDs0aLN4lh8jI7T)
- Subpasta: [Guerreiros](https://drive.google.com/drive/folders/1rfxKBcGcmnUMVceKa2jY7prbw5CFXssj)
- Subpasta: [Humberto_M](https://drive.google.com/drive/folders/1Yy2QjnJ0SDsqpK4alfWfOHrwq13doLLY)
- **Planilha do piloto:** [Guerreiros — Humberto_M](https://docs.google.com/spreadsheets/d/1klHzciIsyFdEEtDntK2vjOcLPj_yJ941hUcYT_bNt6E/edit)
- **Planilha oficial:** [Campeonato de Xadrez](https://docs.google.com/spreadsheets/d/1YlGQwfYdT_J633frIN_wPiW3ExYqjC1gcum2xi1KwGc/edit), separada, intocada por G1.

A planilha Guerreiros já foi criada sob a propriedade do usuário, sem compartilhar automaticamente com o público. Contém três abas:

1. `Partidas`: uma linha por partida, com ID Lichess, datas, ranqueada, status, resultado, cor, adversário, ratings, modalidade, variante e abertura. Os IDs são a chave lógica de deduplicação.
2. `Controle`: mês, início e fim exclusivo da janela, instante da consulta, número de partidas e flag de mês completo.
3. `Configuracao`: usuário, versão do esquema e o marcador `sinceMs` para manter a janela inicial fixa. **Não alterar manualmente** o nome das abas, cabeçalhos ou valores de controle.

## Funcionamento da sincronização

O workflow independente `Guerreiros — sincronizar Humberto no Google Sheets` executa `python -m scripts.sync_guerreiros_sheets`.

1. Autentica-se com uma conta de serviço Google, com autorização somente para a planilha do piloto.
2. Lê a própria planilha como **fonte autoritativa**, verifica cabeçalhos, jogador, versão, meses e duplicidade de IDs.
3. Reconstitui um cache temporário de meses concluídos. O cache do runner não é a fonte persistente.
4. Coleta a próxima janela mensal ainda não atualizada na API pública do Lichess, com filtros `rated=true`, `finished=true` e `ongoing=false`. Não baixa PGNs/lances nesta etapa.
5. Grava **apenas IDs ausentes** na aba `Partidas`, em lotes, e **relê** as partidas para confirmar a gravação.
6. Só depois confirma a quantidade e atualiza a linha correspondente em `Controle`. Uma falha antes da confirmação deixa o mês pendente; a execução seguinte relê e deduplica as linhas já gravadas.
7. Repete até o máximo de janelas configurado (2 por padrão), sem requisições paralelas. Trata HTTP 429 do Lichess com pausa mínima de um minuto.

O período e a cobertura são registrados na planilha; uma coleta parcial não deve ser confundida com o histórico completo. Os valores ausentes não são inferidos. O serviço **não grava em nenhum arquivo do campeonato**.

## Configuração necessária no Google Cloud e GitHub

**Atenção:** a sincronização automática só poderá gravar dados depois que uma credencial for configurada. A conexão Google Drive utilizada nesta conversa não é automaticamente uma credencial disponível no GitHub Actions.

1. No Google Cloud Console, crie ou selecione um projeto, ative a **Google Sheets API** e crie uma **conta de serviço**.
2. Gere uma credencial **JSON** dessa conta de serviço. Evite deixar cópias em diretórios compartilhados. Não envie a chave pelo chat.
3. No Google Sheets, abra **Guerreiros — Humberto_M** e compartilhe **somente essa planilha** com o endereço `client_email` da conta de serviço, como **Editor**. **Não** compartilhe a pasta principal, a planilha oficial ou a pasta Backups.
4. No repositório GitHub `leumattiello/SiteDoCampeonato`, abra **Settings → Secrets and variables → Actions → New repository secret**. Defina o nome exato **`GOOGLE_GUERREIROS_SERVICE_ACCOUNT_JSON`** e cole o conteúdo JSON completo. Não crie arquivo de chave no repositório.
5. Após o merge autorizado da PR #18, execute manualmente **Actions → Guerreiros — sincronizar Humberto no Google Sheets → Run workflow**, inicialmente com `max_windows = 1`. Confira `Controle` e `Partidas` antes de ampliar a coleta.
6. Só então deixe a execução diária completar gradualmente os demais meses; consulte o relatório da Action em caso de falhas.

O fluxo novo faz o próprio bloqueio quando o segredo estiver ausente, sem tocar nas demais planilhas.

## Testes

Todos os testes automatizados da persistência são offline: não precisam de credencial nem fazem alterações no Drive.

    python3 -m unittest discover -s tests -p 'test_collect_guerreiros.py' -v
    python3 -m unittest discover -s tests -p 'test_guerreiros_sheets.py' -v

Os testes abrangem a coleta somente de partidas ranqueadas; janelas mensais; meses completos e parciais; consistência de esquema; identificação e contagem de partidas; recuperação de escrita interrompida depois do envio das partidas, mas antes de marcar `Controle`; rejeição de IDs duplicados; e rejeição de planilha atribuída a outro usuário.

A PR continua gerando uma **amostra anônima de um mês**, separada da planilha, para validação de integração com a API do Lichess. Essa amostra **não** representa a persistência remota completa; gravar de fato no Google Sheets exige a credencial configurada.

## Limitações e próximas fases

- A planilha é adequada ao piloto, mas grandes coleções podem exigir leituras paginadas ou uma base analítica própria em vez de reler todas as linhas a cada coleta.
- Não persistimos PGNs nem avaliações de lances neste estágio. Os IDs públicos permitem buscar os jogos encerrados futuramente.
- Sem mecanismo de provisionamento automático de novos jogadores: cada um terá sua planilha na própria pasta; devem-se autorizar apenas os arquivos necessários.
- Ainda não é possível homologar a escrita real pelo GitHub Actions sem a permissão/credencial da conta de serviço.
- **G2:** cálculos e métricas a partir das partidas da planilha.
- **G3–G6:** gráficos, repertório e orientações de estudo.

Documentação oficial:
- https://lichess-org.github.io/api/#tag/Games/operation/apiGamesUser
- https://developers.google.com/workspace/guides/create-credentials
- https://developers.google.com/workspace/sheets/api/limits
