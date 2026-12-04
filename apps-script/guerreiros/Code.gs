/**
 * Reinos do Xadrez — Guerreiros G1.
 * Projeto Apps Script independente VINCULADO à planilha "Guerreiros — Humberto_M".
 * NUNCA instalar no arquivo "Campeonato de Xadrez".
 *
 * Coleta apenas partidas públicas, ranqueadas e encerradas do Lichess.
 * A planilha do jogador é a fonte durável; nenhuma credencial é necessária.
 * Configuracao!B4 fixa a data inicial dos últimos 24 meses na primeira execução.
 */
var G1_CONFIG = {
  spreadsheetId: '1klHzciIsyFdEEtDntK2vjOcLPj_yJ941hUcYT_bNt6E',
  username: 'Humberto_M',
  maxMonthsPerRun: 2,
  maxGamesPerRequest: 250,
  maxRequestsPerRun: 36,
  maxNdjsonChars: 3000000,
  maxSheetRows: 50000,
  refreshCurrentAfterMs: 24 * 60 * 60 * 1000,
  maxRunMs: 4 * 60 * 1000,
  batchRows: 150
};
var G1_PARTIDAS_HEADERS = [
  'id', 'createdAt', 'lastMoveAt', 'rated', 'status', 'result', 'color',
  'opponentId', 'opponentRating', 'rating', 'ratingDiff', 'speed', 'perf',
  'variant', 'eco', 'openingName', 'url'
];
var G1_CONTROLE_HEADERS = [
  'month', 'sinceMs', 'untilMs', 'checkedAtMs', 'totalGames', 'complete'
];
var G1_FINAL_WIN = {
  mate: 1, resign: 1, timeout: 1, outoftime: 1, cheat: 1,
  variantend: 1, unknownfinish: 1
};
var G1_FINAL_DRAW = { draw: 1, stalemate: 1 };
var G1_RATE_PROP = 'GUERREIROS_LICHESS_NO_REQUEST_BEFORE';

/** Primeira execução manual recomendada: importa no máximo um mês. */
function guerreirosTestarUmaJanela() {
  return g1Executar_(1, Date.now());
}

/** Sincronização manual ou via acionador temporal, no máximo 2 meses. */
function guerreirosSincronizar() {
  return g1Executar_(G1_CONFIG.maxMonthsPerRun, Date.now());
}

/** Instalar no próprio Apps Script após autorizar a primeira importação. */
function guerreirosInstalarAgendamento() {
  g1PlanilhaVerificada_();
  var handler = 'guerreirosSincronizar';
  ScriptApp.getProjectTriggers().forEach(function (trigger) {
    if (trigger.getHandlerFunction() === handler) ScriptApp.deleteTrigger(trigger);
  });
  ScriptApp.newTrigger(handler).timeBased().everyDays(1).atHour(3).create();
  Logger.log('Guerreiros: acionador diário instalado para ' + G1_CONFIG.username);
}

/** Desativa apenas os acionadores do coletor Guerreiros. */
function guerreirosDesativarAgendamento() {
  var handler = 'guerreirosSincronizar';
  ScriptApp.getProjectTriggers().forEach(function (trigger) {
    if (trigger.getHandlerFunction() === handler) ScriptApp.deleteTrigger(trigger);
  });
}

/** Status de leitura, sem chamar Lichess ou gravar. */
function guerreirosConsultarStatus() {
  var env = g1PlanilhaVerificada_();
  var estado = g1LerEstado_(env);
  var complete = 0;
  Object.keys(estado.controle).forEach(function (month) {
    if (estado.controle[month].complete) complete++;
  });
  var status = {
    jogador: G1_CONFIG.username,
    totalPartidas: Object.keys(estado.jogos).length,
    mesesRegistrados: Object.keys(estado.controle).length,
    mesesCompletos: complete,
    inicio: estado.sinceMs || null
  };
  Logger.log(JSON.stringify(status));
  return status;
}

function g1Erro_(message) { throw new Error('Guerreiros G1: ' + message); }
function g1Numero_(value, optional) {
  if (optional && (value === '' || value === null || value === undefined)) return null;
  var n = Number(value);
  if (value === '' || value === null || value === undefined ||
      typeof value === 'boolean' || !isFinite(n) || Math.floor(n) !== n) {
    g1Erro_('Número inteiro inválido na planilha/API');
  }
  return n;
}
function g1TextoSeguro_(value, max) {
  return typeof value === 'string' && value.length <= max && !/^[=+\-@]/.test(value);
}
function g1IdUsuario_(player) {
  if (!player || typeof player !== 'object') return null;
  var u = player.user;
  var id = u && typeof u === 'object' ? (u.id || u.name) : null;
  id = id || player.userId;
  return typeof id === 'string' && /^[A-Za-z0-9_-]{2,30}$/.test(id) ?
    id.toLowerCase() : null;
}
function g1MesAntes_(now, count) {
  var d = new Date(now);
  var first = new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() - count, 1));
  var lastDay = new Date(Date.UTC(first.getUTCFullYear(),
      first.getUTCMonth() + 1, 0)).getUTCDate();
  return Date.UTC(first.getUTCFullYear(), first.getUTCMonth(),
      Math.min(d.getUTCDate(), lastDay), d.getUTCHours(),
      d.getUTCMinutes(), d.getUTCSeconds(), d.getUTCMilliseconds());
}
function g1Janelas_(since, now) {
  if (!Number.isSafeInteger(since) || since <= 0 || since >= now) {
    g1Erro_('Marco inicial inválido');
  }
  var date = new Date(since), year = date.getUTCFullYear(), month = date.getUTCMonth();
  var windows = [];
  while (true) {
    var start = Date.UTC(year, month, 1);
    if (start >= now) break;
    var fullEnd = Date.UTC(year, month + 1, 1);
    windows.push({
      key: new Date(start).toISOString().slice(0, 7),
      since: Math.max(start, since),
      until: Math.min(now, fullEnd),
      fullEnd: fullEnd
    });
    month++;
    if (month === 12) { month = 0; year++; }
    if (windows.length > 400) g1Erro_('Janela histórica excessiva');
  }
  return windows;
}
function g1Normalizar_(raw, window) {
  if (!raw || raw.rated !== true || !/^[A-Za-z0-9]{8}$/.test(raw.id || '')) return null;
  var created = raw.createdAt;
  if (!Number.isSafeInteger(created) || created < window.since || created >= window.until) return null;
  var players = raw.players;
  if (!players || typeof players !== 'object') return null;
  var white = players.white, black = players.black;
  var whiteId = g1IdUsuario_(white), blackId = g1IdUsuario_(black);
  if (!whiteId || !blackId || whiteId === blackId) return null;
  var me = G1_CONFIG.username.toLowerCase(), color, mine, rival, rivalId;
  if (whiteId === me) { color = 'white'; mine = white; rival = black; rivalId = blackId; }
  else if (blackId === me) { color = 'black'; mine = black; rival = white; rivalId = whiteId; }
  else return null;
  var status = String(raw.status || '').toLowerCase();
  var result;
  if (G1_FINAL_WIN[status] && (raw.winner === 'white' || raw.winner === 'black')) {
    result = raw.winner === color ? 'win' : 'loss';
  } else if (G1_FINAL_DRAW[status] && (raw.winner == null)) {
    result = 'draw';
  } else return null;
  var eco = raw.opening && raw.opening.eco;
  eco = typeof eco === 'string' && /^[A-E][0-9]{2}$/i.test(eco) ? eco.toUpperCase() : '';
  var opening = raw.opening && raw.opening.name;
  opening = g1TextoSeguro_(opening, 150) ? opening : '';
  function rating(value) {
    return Number.isSafeInteger(value) ? value : '';
  }
  function short(value, max) {
    return g1TextoSeguro_(value, max) ? value : '';
  }
  return [
    raw.id, created, Number.isSafeInteger(raw.lastMoveAt) && raw.lastMoveAt >= created ?
      raw.lastMoveAt : '', true, status, result, color, rivalId,
    rating(rival.rating), rating(mine.rating), rating(mine.ratingDiff),
    short(raw.speed, 32), short(raw.perf, 32), short(raw.variant, 40),
    eco, opening, 'https://lichess.org/' + raw.id
  ];
}
function g1ValidaLinha_(row) {
  if (!row || row.length !== G1_PARTIDAS_HEADERS.length ||
      !/^[A-Za-z0-9]{8}$/.test(row[0] || '') ||
      !Number.isSafeInteger(row[1]) || row[1] <= 0 ||
      row[3] !== true || ['win', 'loss', 'draw'].indexOf(row[5]) < 0 ||
      ['white', 'black'].indexOf(row[6]) < 0 ||
      !/^[a-z0-9_-]{2,30}$/.test(row[7] || '') ||
      row[16] !== 'https://lichess.org/' + row[0]) {
    g1Erro_('Partida inválida ou não ranqueada na aba Partidas');
  }
}
function g1Cabecalho_(sheet, header) {
  if (!sheet || sheet.getLastRow() < 1) g1Erro_('Aba obrigatória vazia');
  var actual = sheet.getRange(1, 1, 1, header.length).getValues()[0];
  if (actual.join('\u0001') !== header.join('\u0001')) {
    g1Erro_('Cabeçalho incompatível na aba ' + sheet.getName());
  }
}
function g1PlanilhaVerificada_() {
  var ss = SpreadsheetApp.getActiveSpreadsheet();
  if (!ss || ss.getId() !== G1_CONFIG.spreadsheetId) {
    g1Erro_('Script deve estar VINCULADO à planilha Guerreiros — Humberto_M; não à planilha oficial');
  }
  var partidas = ss.getSheetByName('Partidas');
  var controle = ss.getSheetByName('Controle');
  var configuracao = ss.getSheetByName('Configuracao');
  g1Cabecalho_(partidas, G1_PARTIDAS_HEADERS);
  g1Cabecalho_(controle, G1_CONTROLE_HEADERS);
  g1Cabecalho_(configuracao, ['key', 'value']);
  return {ss: ss, partidas: partidas, controle: controle, configuracao: configuracao};
}
/**
 * Planilhas convertem automaticamente "2026-12" em data: getValues()
 * então devolve Date, apesar de getDisplayValues() exibir "2026-12".
 * Aceitar esse estado legado sem considerar o controle duplicado/inválido.
 */
function g1MesControle_(raw, timezone) {
  if (Object.prototype.toString.call(raw) === '[object Date]' &&
      isFinite(raw.getTime())) {
    return Utilities.formatDate(raw, timezone, 'yyyy-MM');
  }
  return typeof raw === 'string' ? raw : null;
}
function g1LerEstado_(env) {
  var config = env.configuracao.getRange(2, 1, 3, 2).getValues();
  if (config[0][0] !== 'username' || config[0][1] !== G1_CONFIG.username.toLowerCase() ||
      config[1][0] !== 'schemaVersion' || config[1][1] !== 1 ||
      config[2][0] !== 'sinceMs') {
    g1Erro_('Configuração inválida ou de outro jogador');
  }
  var sinceMs = g1Numero_(config[2][1], true);
  var jogos = Object.create(null), monthGames = Object.create(null);
  var rows = Math.max(0, env.partidas.getLastRow() - 1);
  if (rows > G1_CONFIG.maxSheetRows) g1Erro_('Base ultrapassou limite operacional do piloto');
  if (rows > 0) {
    var data = env.partidas.getRange(2, 1, rows, G1_PARTIDAS_HEADERS.length).getValues();
    data.forEach(function (row) {
      g1ValidaLinha_(row);
      if (Object.prototype.hasOwnProperty.call(jogos, row[0])) g1Erro_('ID duplicado: ' + row[0]);
      jogos[row[0]] = row;
      var key = new Date(row[1]).toISOString().slice(0, 7);
      if (!monthGames[key]) monthGames[key] = [];
      monthGames[key].push(row);
    });
  }
  var controle = Object.create(null);
  var cRows = Math.max(0, env.controle.getLastRow() - 1);
  if (cRows > 400) g1Erro_('Controle com número excessivo de janelas');
  if (cRows) env.controle.getRange(2, 1, cRows, G1_CONTROLE_HEADERS.length)
    .getValues().forEach(function (row, index) {
      var key = g1MesControle_(row[0], env.ss.getSpreadsheetTimeZone());
      if (!/^\d{4}-(0[1-9]|1[0-2])$/.test(key || '') ||
          Object.prototype.hasOwnProperty.call(controle, key)) g1Erro_('Controle duplicado ou inválido');
      var rec = {
        since: g1Numero_(row[1]), until: g1Numero_(row[2]),
        checked: g1Numero_(row[3]), count: g1Numero_(row[4]),
        complete: row[5], line: index + 2
      };
      if (rec.since <= 0 || rec.until <= rec.since || rec.checked <= 0 ||
          rec.count < 0 || typeof rec.complete !== 'boolean') g1Erro_('Controle inconsistente');
      var found = (monthGames[key] || []).filter(function (g) {
        return g[1] >= rec.since && g[1] < rec.until;
      });
      if (found.length !== rec.count) g1Erro_('Quantidade inconsistente no mês ' + key);
      controle[key] = rec;
    });
  return {sinceMs: sinceMs, jogos: jogos, monthGames: monthGames, controle: controle};
}
function g1ControleElegivel_(window, old, now) {
  if (!old) return true;
  if (old.since !== window.since || old.until > window.until) g1Erro_('Janela Controle divergente');
  if (old.complete && old.until === window.until && window.until === window.fullEnd) return false;
  if (window.until < window.fullEnd && now - old.checked < G1_CONFIG.refreshCurrentAfterMs &&
      old.until <= window.until) return false;
  return true;
}
function g1LimiteDeTempo_(ctx) {
  if (Date.now() - ctx.startedAt > G1_CONFIG.maxRunMs) g1Erro_('Limite de tempo próximo; retomada no próximo ciclo');
}
function g1Lichess_(since, until, depth, ctx) {
  g1LimiteDeTempo_(ctx);
  if (++ctx.requests > G1_CONFIG.maxRequestsPerRun) g1Erro_('Muitas consultas; mês não concluído');
  var props = PropertiesService.getScriptProperties();
  var notBefore = Number(props.getProperty(G1_RATE_PROP) || '0');
  if (Date.now() < notBefore) g1Erro_('Aguardar pelo menos 60 segundos após HTTP 429');
  var query = [
    'since=' + since, 'until=' + (until - 1),
    'max=' + G1_CONFIG.maxGamesPerRequest,
    'rated=true', 'finished=true', 'ongoing=false',
    'moves=false', 'clocks=false', 'evals=false', 'opening=true',
    'sort=dateDesc'
  ].join('&');
  var url = 'https://lichess.org/api/games/user/' +
    encodeURIComponent(G1_CONFIG.username) + '?' + query;
  var response;
  try {
    response = UrlFetchApp.fetch(url, {
      headers: {Accept: 'application/x-ndjson'},
      muteHttpExceptions: true
    });
  } catch (err) {
    g1Erro_('Falha de rede consultando Lichess; ' + String(err && err.name || 'erro'));
  }
  var http = response.getResponseCode();
  if (http === 429) {
    props.setProperty(G1_RATE_PROP, String(Date.now() + 60000));
    g1Erro_('Lichess HTTP 429; nenhuma nova requisição antes de 60 segundos');
  }
  if (http !== 200) g1Erro_('Lichess HTTP ' + http + '; mês não concluído');
  var body = response.getContentText('UTF-8');
  if (body.length > G1_CONFIG.maxNdjsonChars) g1Erro_('Resposta NDJSON maior que o limite de segurança');
  var lines = body.trim() ? body.trim().split(/\r?\n/) : [];
  if (lines.length > G1_CONFIG.maxGamesPerRequest) g1Erro_('Resposta excedeu o limite solicitado');
  if (lines.length >= G1_CONFIG.maxGamesPerRequest) {
    if (until - since <= 1 || depth > 24) g1Erro_('Intervalo não pode ser dividido sem perda');
    var mid = since + Math.floor((until - since) / 2);
    var left = g1Lichess_(since, mid, depth + 1, ctx);
    var right = g1Lichess_(mid, until, depth + 1, ctx);
    return left.concat(right);
  }
  var win = {since: since, until: until};
  var games = [];
  lines.forEach(function (line) {
    var raw;
    try { raw = JSON.parse(line); }
    catch (err) { g1Erro_('NDJSON inválido; mês não concluído'); }
    var normalized = g1Normalizar_(raw, win);
    if (normalized) games.push(normalized);
  });
  return games;
}
function g1GravarMes_(env, window, fetched, checkedAt) {
  var ids = Object.create(null);
  fetched.forEach(function (game) {
    g1ValidaLinha_(game);
    if (game[1] < window.since || game[1] >= window.until ||
        Object.prototype.hasOwnProperty.call(ids, game[0])) {
      g1Erro_('ID repetido ou fora do mês; nenhuma gravação');
    }
    ids[game[0]] = game;
  });
  var state = g1LerEstado_(env);
  var existing = state.monthGames[window.key] || [];
  // Se uma partida anteriormente conhecida não aparece mais na API, não apaga dados.
  existing.forEach(function (game) {
    if (game[1] >= window.since && game[1] < window.until &&
        !Object.prototype.hasOwnProperty.call(ids, game[0])) {
      g1Erro_('Lichess não devolveu partida já armazenada no mês ' + window.key);
    }
  });
  var missing = fetched.filter(function (game) {
    var present = state.jogos[game[0]];
    if (present && present[1] !== game[1]) g1Erro_('ID com data divergente');
    return !present;
  });
  for (var i = 0; i < missing.length; i += G1_CONFIG.batchRows) {
    var chunk = missing.slice(i, i + G1_CONFIG.batchRows);
    var row = env.partidas.getLastRow() + 1;
    if (row + chunk.length - 1 > G1_CONFIG.maxSheetRows + 1) g1Erro_('Limite de linhas do piloto');
    g1Expandir_(env.partidas, row + chunk.length - 1);
    env.partidas.getRange(row, 1, chunk.length, G1_PARTIDAS_HEADERS.length).setValues(chunk);
  }
  SpreadsheetApp.flush();
  var confirmed = g1LerEstado_(env);
  var monthGames = (confirmed.monthGames[window.key] || []).filter(function (g) {
    return g[1] >= window.since && g[1] < window.until;
  });
  if (monthGames.length !== fetched.length ||
      !monthGames.every(function (g) {return Object.prototype.hasOwnProperty.call(ids, g[0]);})) {
    g1Erro_('Releitura da planilha divergiu; mês não marcado como concluído');
  }
  var old = confirmed.controle[window.key];
  var cRow = old ? old.line : env.controle.getLastRow() + 1;
  g1Expandir_(env.controle, cRow);
  // Impede que o Google Sheets converta o identificador YYYY-MM em uma data.
  // Define texto ANTES do setValues, inclusive para linhas antigas reparadas.
  env.controle.getRange(cRow, 1).setNumberFormat('@');
  env.controle.getRange(cRow, 1, 1, G1_CONTROLE_HEADERS.length).setValues([[
    window.key, window.since, window.until, checkedAt,
    monthGames.length, window.until === window.fullEnd
  ]]);
  SpreadsheetApp.flush();
  var finalState = g1LerEstado_(env);
  var marker = finalState.controle[window.key];
  if (!marker || marker.until !== window.until ||
      marker.count !== fetched.length || marker.checked !== checkedAt) {
    g1Erro_('Falha ao confirmar marcador do mês ' + window.key);
  }
  Logger.log('Guerreiros: ' + window.key + ': ' + fetched.length +
             ' partidas; novas=' + missing.length +
             '; completo=' + marker.complete);
}
function g1Expandir_(sheet, requiredRow) {
  if (requiredRow > sheet.getMaxRows()) {
    sheet.insertRowsAfter(sheet.getMaxRows(), requiredRow - sheet.getMaxRows() + 100);
  }
}
function g1Executar_(maxMonths, now) {
  var env = g1PlanilhaVerificada_(); // Bloqueio obrigatório contra planilha oficial.
  if (!Number.isInteger(maxMonths) || maxMonths < 1 || maxMonths > 12) {
    g1Erro_('Número de meses por execução inválido');
  }
  var lock = LockService.getDocumentLock();
  if (!lock || !lock.tryLock(10000)) g1Erro_('Já existe outra sincronização em andamento');
  try {
    var state = g1LerEstado_(env);
    var since = state.sinceMs;
    if (since === null) {
      since = g1MesAntes_(now, 24);
      env.configuracao.getRange(4, 2, 1, 1).setValues([[since]]);
      SpreadsheetApp.flush();
      if (g1LerEstado_(env).sinceMs !== since) g1Erro_('Não foi possível confirmar o início');
    }
    var windows = g1Janelas_(since, now).reverse();
    var ctx = {requests: 0, startedAt: Date.now()};
    var count = 0;
    for (var i = 0; i < windows.length && count < maxMonths; i++) {
      g1LimiteDeTempo_(ctx);
      var window = windows[i];
      state = g1LerEstado_(env);
      if (!g1ControleElegivel_(window, state.controle[window.key], now)) continue;
      var games = g1Lichess_(window.since, window.until, 0, ctx);
      var unique = Object.create(null);
      games.forEach(function (game) {
        if (Object.prototype.hasOwnProperty.call(unique, game[0])) g1Erro_('ID repetido na exportação Lichess');
        unique[game[0]] = 1;
      });
      g1GravarMes_(env, window, games, Date.now());
      count++;
    }
    var finalState = g1LerEstado_(env);
    var report = {
      player: G1_CONFIG.username,
      processedMonths: count,
      totalGames: Object.keys(finalState.jogos).length,
      savedMonths: Object.keys(finalState.controle).length,
      initialSinceMs: since
    };
    Logger.log(JSON.stringify(report));
    return report;
  } finally {
    lock.releaseLock();
  }
}
// Expor funções puras para testes offline sem alterar o funcionamento do Apps Script.
if (typeof module !== 'undefined' && module.exports) {
  module.exports = {
    G1_CONFIG: G1_CONFIG, g1Janelas_: g1Janelas_, g1MesAntes_: g1MesAntes_,
    g1Normalizar_: g1Normalizar_, g1Lichess_: g1Lichess_,
    g1Executar_: g1Executar_, g1GravarMes_: g1GravarMes_,
    guerreirosConsultarStatus: guerreirosConsultarStatus,
    guerreirosTestarUmaJanela: guerreirosTestarUmaJanela,
    guerreirosSincronizar: guerreirosSincronizar,
    guerreirosInstalarAgendamento: guerreirosInstalarAgendamento
  };
}
