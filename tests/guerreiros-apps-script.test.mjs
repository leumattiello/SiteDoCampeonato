import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';

const script = readFileSync(new URL('../apps-script/guerreiros/Code.gs', import.meta.url), 'utf8');
const NOW = Date.UTC(2026, 11, 4, 16, 0, 0);
const OFFICIAL_ID = '1YlGQwfYdT_J633frIN_wPiW3ExYqjC1gcum2xi1KwGc';
const PLAYER_ID = '1klHzciIsyFdEEtDntK2vjOcLPj_yJ941hUcYT_bNt6E';
const P_HEADERS = [
  'id', 'createdAt', 'lastMoveAt', 'rated', 'status', 'result', 'color',
  'opponentId', 'opponentRating', 'rating', 'ratingDiff', 'speed', 'perf',
  'variant', 'eco', 'openingName', 'url'
];
const C_HEADERS = ['month', 'sinceMs', 'untilMs', 'checkedAtMs', 'totalGames', 'complete'];

class FakeSheet {
  constructor(name, rows) {
    this.name = name;
    this.rows = structuredClone(rows);
    this.maxRows = 1000;
    this.failNextSet = false;
    this.plainText = new Set();
  }
  getName() { return this.name; }
  getMaxRows() { return this.maxRows; }
  getLastRow() {
    for (let r = this.rows.length - 1; r >= 0; r--) {
      if (this.rows[r].some(v => v !== '' && v != null)) return r + 1;
    }
    return 0;
  }
  insertRowsAfter(row, n) { this.maxRows += n; }
  getRange(row, col, height=1, width=1) {
    assert.ok(row >= 1 && col >= 1 && height >= 1 && width >= 1);
    return {
      getValues: () => Array.from({length: height}, (_, dr) =>
        Array.from({length: width}, (_, dc) =>
          this.rows[row - 1 + dr]?.[col - 1 + dc] ?? '')),
      setNumberFormat: (format) => {
        if (format === '@') {
          for (let dr=0; dr<height; dr++) for (let dc=0; dc<width; dc++)
            this.plainText.add((row+dr)+':'+(col+dc));
        }
      },
      setValues: (values) => {
        assert.equal(values.length, height);
        if (this.failNextSet) {
          this.failNextSet = false;
          throw Error('Interrupção simulada antes do marcador de controle');
        }
        values.forEach((cells, dr) => {
          assert.equal(cells.length, width);
          const idx = row - 1 + dr;
          while (this.rows.length <= idx) this.rows.push([]);
          cells.forEach((value, dc) => {
            // Sheets transforma texto YYYY-MM em data automaticamente, exceto em texto puro.
            const cellKey = (idx+1)+':'+(col+dc);
            if (this.name === 'Controle' && col + dc === 1 &&
                typeof value === 'string' && /^\d{4}-\d{2}$/.test(value) &&
                !this.plainText.has(cellKey)) {
              this.rows[idx][col - 1 + dc] = new Date(value+'-01T03:00:00.000Z');
            } else {
              this.rows[idx][col - 1 + dc] = value;
            }
          });
        });
      }
    };
  }
}
function sample({id='abcd1234', created=Date.UTC(2026,11,2), rated=true,
                 status='mate', winner='white', white='Humberto_M', black='Rival_1',
                 variant='standard'}={}) {
  return {
    id, rated, createdAt:created, lastMoveAt: created+5000, winner, status,
    perf:'rapid', speed:'rapid', variant,
    players: {
      white:{user:{id:white},rating:1600,ratingDiff:7},
      black:{user:{id:black},rating:1510,ratingDiff:-7}
    },
    opening:{eco:'C50',name:'Italian Game'}
  };
}
function boot({games=[], sheetId=PLAYER_ID, apiStatus=200}={}) {
  const sheets = Object.fromEntries([
    ['Partidas', new FakeSheet('Partidas', [P_HEADERS])],
    ['Controle', new FakeSheet('Controle', [C_HEADERS])],
    ['Configuracao', new FakeSheet('Configuracao', [
      ['key','value'], ['username','humberto_m'], ['schemaVersion',1], ['sinceMs','']
    ])]
  ]);
  const calls=[], logs=[], properties = new Map();
  let locked = false;
  const env = {
    module: {exports:{}},
    Logger: {log: text => logs.push(String(text))},
    Utilities: {
      formatDate(date, zone, pattern) {
        assert.equal(pattern, 'yyyy-MM');
        const pieces = new Intl.DateTimeFormat('en-CA', {
          timeZone: zone, year: 'numeric', month: '2-digit'
        }).formatToParts(date);
        return pieces.find(p=>p.type==='year').value+'-'+
               pieces.find(p=>p.type==='month').value;
      }
    },
    SpreadsheetApp: {
      getActiveSpreadsheet: () => ({
        getId: () => sheetId,
        getSpreadsheetTimeZone: () => 'America/Sao_Paulo',
        getSheetByName: name => sheets[name] ?? null
      }),
      flush: () => {}
    },
    LockService: {
      getDocumentLock: () => ({
        tryLock: () => !locked && (locked = true),
        releaseLock: () => {locked = false;}
      })
    },
    PropertiesService: {
      getScriptProperties: () => ({
        getProperty: name => properties.get(name) ?? null,
        setProperty: (name,val) => properties.set(name,String(val))
      })
    },
    UrlFetchApp: {
      fetch(url) {
        calls.push(url);
        const u = new URL(url);
        const since = Number(u.searchParams.get('since'));
        const end = Number(u.searchParams.get('until')) + 1;
        const max = Number(u.searchParams.get('max'));
        const list = games.filter(x => x.createdAt >= since && x.createdAt < end)
          .sort((a,b) => b.createdAt-a.createdAt).slice(0,max);
        return {
          getResponseCode: () => apiStatus,
          getContentText: () => list.map(x=>JSON.stringify(x)).join('\n') +
            (list.length ? '\n' : '')
        };
      }
    },
    ScriptApp: {getProjectTriggers:()=>[],newTrigger:()=>({timeBased(){return this},
      everyDays(){return this},atHour(){return this},create(){return this}})},
  };
  runInNewContext(script, env, {filename:'Code.gs'});
  return {api:env.module.exports, calls, logs, sheets, properties, env};
}
function records(sheet){ return sheet.rows.slice(1).filter(r=>r.some(x=>x!==''&&x!==null)); }

test('histórico inicial fixa os últimos 24 meses; calendários sem sobreposições', () => {
  const {api} = boot();
  assert.equal(api.g1MesAntes_(NOW,24),Date.UTC(2024,11,4,16));
  const periods=api.g1Janelas_(api.g1MesAntes_(NOW,24),NOW);
  assert.equal(periods.length,25);
  assert.equal(periods[0].key,'2024-12');
  assert.equal(periods.at(-1).key,'2026-12');
  for(let i=1;i<periods.length;i++) assert.equal(periods[i-1].until,periods[i].since);
});

test('grava somente partidas públicas ranqueadas finalizadas do jogador', () => {
  const games=[
    sample(), sample({id:'casu1234',rated:false}),
    sample({id:'ongo1234',status:'started',winner:null}),
    sample({id:'outs1234',white:'OtherUser'}),
    sample({id:'dark1234',white:'Rival_1',black:'Humberto_M',winner:'white'}),
    sample({id:'draw1234',status:'draw',winner:null,variant:'chess960'})
  ];
  const {api,calls,sheets}=boot({games});
  const report=api.g1Executar_(1,NOW);
  const data=records(sheets.Partidas), ctrl=records(sheets.Controle);
  assert.equal(report.totalGames,3);
  assert.equal(data.length,3);
  assert.equal(ctrl.length,1);
  assert.equal(ctrl[0][0],'2026-12');
  assert.equal(ctrl[0][4],3);
  assert.equal(ctrl[0][5],false);
  assert.equal(data.find(r=>r[0]==='dark1234')[5],'loss');
  assert.equal(data.find(r=>r[0]==='draw1234')[13],'chess960');
  assert.ok(data.every(row=>row[3]===true && row[16]==='https://lichess.org/'+row[0]));
  assert.equal(calls.length,1);
  const params=new URL(calls[0]).searchParams;
  assert.equal(params.get('rated'),'true');
  assert.equal(params.get('finished'),'true');
  assert.equal(params.get('ongoing'),'false');
  assert.equal(params.get('moves'),'false');
  assert.equal(params.get('opening'),'true');
});

test('reanuda importação após escrita de jogos mas falha do marcador, sem duplicação', () => {
  const {api,sheets}=boot({games:[sample()]});
  sheets.Controle.failNextSet=true;
  assert.throws(()=>api.g1Executar_(1,NOW),/Interrupção simulada/);
  assert.equal(records(sheets.Partidas).length,1);
  assert.equal(records(sheets.Controle).length,0);
  const result=api.g1Executar_(1,NOW);
  assert.equal(result.totalGames,1);
  assert.equal(records(sheets.Partidas).length,1);
  assert.equal(records(sheets.Controle).length,1);
});

test('recupera Controle!A2 convertido em data pelo Google Sheets sem duplicar jogos', () => {
  const {api, sheets, calls} = boot({games: [sample()]});
  const result = api.g1Executar_(1, NOW);
  assert.equal(result.totalGames, 1);
  assert.equal(sheets.Controle.rows[1][0], '2026-12');
  assert.ok(sheets.Controle.plainText.has('2:1'), 'identificador escrito como texto');
  // Simula arquivo gerado antes da correção: Sheets converteu 2026-12 para Date.
  sheets.Controle.rows[1][0] = new Date('2026-12-01T03:00:00.000Z');
  const status = api.guerreirosConsultarStatus();
  assert.equal(status.totalPartidas, 1);
  assert.equal(status.mesesRegistrados, 1);
  const second = api.g1Executar_(1,NOW);
  assert.equal(second.totalGames, 1);
  assert.equal(sheets.Partidas.rows.length, 2, 'sem regravar partidas');
  assert.equal(sheets.Controle.rows.length, 3, 'prossegue para novembro');
  assert.equal(calls.length, 2);
});

test('pula mês corrente atualizado recentemente, recupera mês anterior completo', () => {
  const data=[sample(),sample({id:'prev1234',created:Date.UTC(2026,10,16)})];
  const {api,sheets,calls}=boot({games:data});
  let result=api.g1Executar_(2,NOW);
  assert.equal(result.totalGames,2);
  const control=records(sheets.Controle);
  assert.equal(control.length,2);
  assert.deepEqual(control.map(x=>x[0]),['2026-12','2026-11']);
  assert.equal(control[0][5],false);
  assert.equal(control[1][5],true);
  assert.equal(calls.length,2);
  api.g1Executar_(1,NOW);
  assert.equal(records(sheets.Partidas).length,2);
  assert.equal(calls.length,3);
  assert.equal(new URL(calls[2]).searchParams.get('since'),
               String(Date.UTC(2026,9,1)));
});

test('subdivide janela com limite cheio sem truncar partidas', () => {
  const {api,sheets,calls}=boot({games:[
    sample({id:'part1111',created:Date.UTC(2026,11,1)}),
    sample({id:'part2222',created:Date.UTC(2026,11,2)}),
    sample({id:'part3333',created:Date.UTC(2026,11,3)})
  ]});
  api.G1_CONFIG.maxGamesPerRequest=2;
  const result=api.g1Executar_(1,NOW);
  assert.equal(result.totalGames,3);
  assert.ok(calls.length>1);
  assert.equal(records(sheets.Controle)[0][4],3);
});

test('não consulta Lichess nem escreve se o script estiver na planilha oficial', () => {
  const {api,calls,sheets}=boot({sheetId:OFFICIAL_ID,games:[sample()]});
  assert.throws(()=>api.g1Executar_(1,NOW),/VINCULADO.*Guerreiros/);
  assert.equal(calls.length,0);
  assert.equal(records(sheets.Partidas).length,0);
  assert.equal(sheets.Configuracao.rows[3][1],'');
});

test('HTTP 429 impede novas requisições e nunca marca mês concluído', () => {
  const {api,calls,sheets,properties}=boot({apiStatus:429});
  assert.throws(()=>api.g1Executar_(1,NOW),/HTTP 429/);
  assert.equal(calls.length,1);
  assert.equal(records(sheets.Partidas).length,0);
  assert.equal(records(sheets.Controle).length,0);
  assert.ok(Number(properties.get('GUERREIROS_LICHESS_NO_REQUEST_BEFORE'))>Date.now());
  assert.throws(()=>api.g1Executar_(1,NOW),/Aguardar pelo menos 60 segundos/);
  assert.equal(calls.length,1);
});

test('rejeita planilha que pertence a outro jogador e IDs duplicados', () => {
  let b=boot();
  b.sheets.Configuracao.rows[1][1]='other';
  assert.throws(()=>b.api.g1Executar_(1,NOW),/outro jogador/);
  assert.equal(b.calls.length,0);
  b=boot();
  b.sheets.Partidas.rows.push(['abcd1234',Date.UTC(2026,11,2),5,true,'mate','win',
    'white','rival_1',1510,1600,7,'rapid','rapid','standard','C50','Italian Game',
    'https://lichess.org/abcd1234']);
  b.sheets.Partidas.rows.push(structuredClone(b.sheets.Partidas.rows[1]));
  assert.throws(()=>b.api.g1Executar_(1,NOW),/ID duplicado/);
  assert.equal(b.calls.length,0);
});

test('ativação da automação só usa a aba do jogador, não o Apps Script oficial', () => {
  const {api}=boot();
  const status=api.guerreirosConsultarStatus();
  assert.equal(status.totalPartidas,0);
  assert.equal(status.inicio,null);
  assert.match(script,/guerreirosInstalarAgendamento/);
  assert.match(script,/getDocumentLock/);
});
