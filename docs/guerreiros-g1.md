# Guerreiros — G1: coleta de partidas ranqueadas (piloto)

**Escopo aprovado:** somente partidas públicas **ranqueadas** de Humberto_M (Humberto), independentemente da modalidade Lichess. Partidas casuais/amistosas, abortadas e em andamento ficam fora dos indicadores. Xadrez tradicional e variantes são identificados separadamente, sem misturar métricas.

**Período:** os 24 meses de calendário anteriores à primeira execução, em UTC; o primeiro marco (sinceMs) fica fixado no cache. Cada execução futura acrescenta as partidas do mês corrente e permite aumentar a cobertura histórica, sem abandonar o histórico já coletado. Após G1, a estratégia de ampliação para anos anteriores será um trabalho separado. Uma nova coleta sem cache estabelece novo marco de 24 meses e não recupera automaticamente os meses antigos.

## O que G1 entrega

- Script scripts/collect_guerreiros.py, independente de Apps Script, Google Sheets e login OAuth.
- Exportação pública Lichess: GET /api/games/user/Humberto_M, Accept application/x-ndjson, com rated=true, ongoing=false, finished=true, opening=true, moves=false, clocks=false, evals=false.
- Janelas mensais em UTC, mais recentes primeiro; a execução padrão consulta no máximo 2 meses.
- Cada mês é gravado atomicamente em .cache/guerreiros/humberto_m/YYYY-MM.json. Meses passados concluídos não são consultados de novo; o mês corrente pode ser atualizado uma vez a cada 24 horas.
- Arquivo consolidado data/guerreiros/humberto_m.json com jogos normalizados, IDs únicos e metadados de cobertura (monthsAvailable, monthsRequested, complete, monthDetails). **Nunca interprete o total enquanto complete=false como todas as partidas do período.**
- Sem PGN, lances, tokens, análises de computador ou credenciais nos JSONs desta fase. Os IDs preservados permitem ampliar a coleta de lances no futuro.
- Em HTTP 429: a primeira repetição é feita depois de pelo menos 60 segundos; se continuar, a execução é interrompida. A janela não é salva como concluída. As requisições não são paralelas.
- Os campos ausentes (abertura, rating, modalidade etc.) permanecem nulos; a origem não é completada por suposições.

**Atenção:** o cache de GitHub Actions é um mecanismo de aceleração e pode ser descartado pela plataforma. A execução salva também um artefato contendo o estado e os dados para auditoria, mas esse artefato também tem prazo de retenção. Para a versão definitiva, será necessário escolher armazenamento durável e recuperação de snapshots antes de incluir os demais jogadores. G1 não publica automaticamente esses dados no site.

## Teste local

Comando de testes:

    python3 -m unittest discover -s tests -p 'test_collect_guerreiros.py' -v

Para uma coleta pública controlada (sem token), execute a partir da raiz do repositório:

    python3 scripts/collect_guerreiros.py --username Humberto_M --max-windows 2

A opção --max-windows aceita 1 a 36 meses por execução. Não significa quantidade de jogos por mês: cada resposta mensal é processada integralmente; uma resposta grande demais provoca erro, nunca truncamento silencioso. Os meses ainda não coletados constam como indisponíveis no JSON.

**Não execute em paralelo** nem tente contornar pausas ou limites da API. O Lichess recomenda uma única requisição por vez e pausa de um minuto ao receber HTTP 429.

## Execução no GitHub Actions

Workflow separado: Guerreiros — coletar Humberto (piloto).

- workflow_dispatch: execução manual depois que o workflow estiver disponível na branch principal.
- Agendamento diário: processa 2 janelas por execução para avançar gradualmente até concluir os 24 meses.
- Usa actions/cache para recuperar o cache anterior, com chaves específicas por execução.
- Publica artefato guerreiros-humberto-piloto contendo o JSON consolidado e cópias das janelas/cache.
- Não edita planilha, site, PR #17, histórico oficial ou dados do campeonato.

O workflow de validação de PR pode fazer uma pequena consulta real de 1 janela mensal na branch G1, com relatório separado e falha não bloqueante; testes de unidade são **sempre offline**.

## Próximas entregas (não incluídas na G1)

- **G2:** motor estatístico com filtros por modalidade, cor, período, perfis e confiabilidade da amostra.
- **G3–G6:** interface Guerreiros, visualizações, repertório de aberturas e recomendações justificadas.
- **Fase futura:** avaliação de lances apenas em partidas encerradas e armazenamento de dados de análise separado.

Documentação da API: https://lichess-org.github.io/api/#tag/Games/operation/apiGamesUser .
