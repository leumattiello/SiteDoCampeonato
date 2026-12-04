#!/usr/bin/env python3
"""Guerreiros G1: coleta incremental das partidas públicas *ranqueadas* do Lichess.

Piloto: Humberto_M, inicialmente 24 meses. Somente leitura: não consulta/edita
Google Sheets nem altera o fluxo de publicação do campeonato. Usa NDJSON em
streaming, janelas mensais, cache local e um JSON normalizado com cobertura
explícita. Execuções futuras ampliam o histórico sem baixar meses concluídos.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
USER = "Humberto_M"
USERNAME = re.compile(r"^[A-Za-z0-9_-]{2,30}$")
GAME_ID = re.compile(r"^[A-Za-z0-9]{8}$")
ECO = re.compile(r"^[A-E][0-9]{2}$", re.I)
WIN_STATUSES = {"mate", "resign", "timeout", "outoftime", "cheat",
                "variantend", "unknownfinish"}
DRAW_STATUSES = {"draw", "stalemate"}
MAX_LINE_BYTES = 256_000
MAX_GAMES_PER_MONTH = 50_000
REFRESH_CURRENT_AFTER_SECONDS = 24 * 3600
API_URL = "https://lichess.org/api/games/user/"
USER_AGENT = "ReinosDoXadrez-Guerreiros/1.0 (public rated games; github.com/leumattiello/SiteDoCampeonato)"


class CollectionError(Exception):
    """Erro de coleta: a janela não é marcada como concluída."""


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def millis(dt: datetime) -> int:
    if dt.tzinfo is None:
        raise ValueError("Data deve incluir fuso horario")
    return int(dt.timestamp() * 1000)


def from_millis(value: int) -> datetime:
    return datetime.fromtimestamp(value / 1000, timezone.utc)


def minus_months(dt: datetime, count: int) -> datetime:
    """Volta meses de calendário; mantém hora, reduz dia em meses curtos."""
    if count < 0:
        raise ValueError("count deve ser positivo")
    import calendar
    month0 = dt.year * 12 + dt.month - 1 - count
    year, month = divmod(month0, 12)
    month += 1
    return dt.replace(year=year, month=month,
                      day=min(dt.day, calendar.monthrange(year, month)[1]))


def next_month(dt: datetime) -> datetime:
    if dt.month == 12:
        return dt.replace(year=dt.year + 1, month=1, day=1)
    return dt.replace(month=dt.month + 1, day=1)


def month_windows(since: datetime, until: datetime):
    """(YYYY-MM, início inclusivo, fim exclusivo) em ordem cronológica."""
    if since.tzinfo is None or until.tzinfo is None or since >= until:
        raise ValueError("Intervalo invalido")
    cur = since.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    while cur < until:
        end = next_month(cur)
        yield (cur.strftime("%Y-%m"), max(since, cur), min(until, end))
        cur = end


def _player_id(entry):
    if not isinstance(entry, dict):
        return None
    user = entry.get("user")
    value = (user.get("id") or user.get("name")) if isinstance(user, dict) else None
    value = value or entry.get("userId")
    return value.casefold() if isinstance(value, str) and USERNAME.fullmatch(value) else None


def _safe_int(value):
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def normalize_game(raw: dict, username: str, *, start_ms: int, end_ms: int):
    """Normaliza só jogos públicos, ranqueados e terminados do usuário correto.

    Retorna None para partidas não elegíveis; nunca infere resultado/rating/abertura.
    """
    if not isinstance(raw, dict) or raw.get("rated") is not True:
        return None
    gid = raw.get("id")
    if not isinstance(gid, str) or not GAME_ID.fullmatch(gid):
        return None
    created = _safe_int(raw.get("createdAt"))
    if created is None or not start_ms <= created < end_ms:
        return None
    players = raw.get("players")
    if not isinstance(players, dict):
        return None
    w, b = players.get("white"), players.get("black")
    wid, bid = _player_id(w), _player_id(b)
    if not wid or not bid or wid == bid:
        return None
    me = username.casefold()
    if wid == me:
        side, mine, opponent, opponent_id = "white", w, b, bid
    elif bid == me:
        side, mine, opponent, opponent_id = "black", b, w, wid
    else:
        return None
    status = str(raw.get("status") or "").casefold()
    winner = raw.get("winner")
    if status in WIN_STATUSES and winner in ("white", "black"):
        result = "win" if winner == side else "loss"
    elif status in DRAW_STATUSES and winner is None:
        result = "draw"
    else:
        return None
    opening = raw.get("opening")
    opening_data = None
    if isinstance(opening, dict):
        eco = opening.get("eco")
        name = opening.get("name")
        eco = eco.upper() if isinstance(eco, str) and ECO.fullmatch(eco) else None
        name = name.strip() if isinstance(name, str) and 0 < len(name.strip()) <= 150 else None
        if eco or name:
            opening_data = {"eco": eco, "name": name}
    speed = raw.get("speed")
    variant = raw.get("variant")
    perf = raw.get("perf")
    last_move = _safe_int(raw.get("lastMoveAt"))
    return {
        "id": gid,
        "url": f"https://lichess.org/{gid}",
        "createdAt": created,
        "lastMoveAt": last_move if last_move is not None and last_move >= created else None,
        "rated": True,
        "status": status,
        "result": result,
        "color": side,
        "opponent": {"id": opponent_id,
                     "rating": _safe_int(opponent.get("rating"))},
        "rating": _safe_int(mine.get("rating")),
        "ratingDiff": _safe_int(mine.get("ratingDiff")),
        "speed": speed if isinstance(speed, str) and len(speed) <= 32 else None,
        "perf": perf if isinstance(perf, str) and len(perf) <= 32 else None,
        "variant": variant if isinstance(variant, str) and len(variant) <= 40 else None,
        "opening": opening_data,
    }


def _backoff_seconds(error):
    retry = error.headers.get("Retry-After") if error.headers else None
    try:
        seconds = float(retry)
    except (TypeError, ValueError):
        seconds = 60
    return max(60, min(seconds, 600))


def fetch_month(username, start_ms, end_ms, *, opener=urlopen, sleep=time.sleep, attempts=2):
    """Baixa uma janela NDJSON sem carregar toda a resposta na memória.

    Não usa 'max' no Lichess: truncar um mês silenciosamente comprometeria
    o histórico. O limite local falha explicitamente, sem gravar janela parcial.
    """
    if not USERNAME.fullmatch(username):
        raise ValueError("Nome de usuário inválido")
    if start_ms >= end_ms:
        raise ValueError("Janela inválida")
    params = urlencode({
        "since": start_ms, "until": end_ms - 1,
        "rated": "true", "ongoing": "false", "finished": "true",
        "moves": "false", "clocks": "false", "evals": "false",
        "opening": "true", "sort": "dateDesc",
    })
    request = Request(
        API_URL + quote(username, safe="") + "?" + params,
        headers={"Accept": "application/x-ndjson", "User-Agent": USER_AGENT})
    for attempt in range(attempts):
        try:
            with opener(request, timeout=60) as response:
                items = {}
                count = 0
                while True:
                    line = response.readline(MAX_LINE_BYTES + 1)
                    if not line:
                        break
                    if len(line) > MAX_LINE_BYTES:
                        raise CollectionError("Linha NDJSON maior que o limite")
                    if not line.strip():
                        continue
                    count += 1
                    if count > MAX_GAMES_PER_MONTH:
                        raise CollectionError("Quantidade mensal excedeu o limite local")
                    raw = json.loads(line.decode("utf-8"))
                    record = normalize_game(raw, username, start_ms=start_ms, end_ms=end_ms)
                    if record:
                        items[record["id"]] = record
                return sorted(items.values(), key=lambda x: (x["createdAt"], x["id"]))
        except HTTPError as exc:
            if exc.code == 429:
                delay = _backoff_seconds(exc)
                if attempt + 1 < attempts:
                    print(f"Guerreiros: HTTP 429; pausa de {delay:g}s antes da única nova tentativa.",
                          file=sys.stderr)
                    sleep(delay)
                    continue
                raise CollectionError("HTTP 429: interrompido para respeitar o limite do Lichess") from exc
            raise CollectionError(f"HTTP {exc.code} na exportação de partidas") from exc
        except (URLError, OSError, TimeoutError, UnicodeError, ValueError) as exc:
            raise CollectionError(f"Falha de transporte/NDJSON: {type(exc).__name__}") from exc
    raise CollectionError("Sem resposta válida")


def atomic_json(path: Path, obj):
    """Grava JSON com substituição atômica; arquivos incompletos não são aceitos."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    try:
        temporary.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n",
                             encoding="utf-8")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def load_state(cache_dir: Path, username: str, now: datetime):
    file = cache_dir / "state.json"
    if file.exists():
        state = json.loads(file.read_text(encoding="utf-8"))
        if state.get("version") != 1 or state.get("username") != username.casefold():
            raise CollectionError("Cache de outro usuário ou versão: não reutilizar")
        start = state.get("sinceMs")
        if not isinstance(start, int) or start <= 0 or start > millis(now):
            raise CollectionError("Marco inicial do cache inválido")
        return state
    state = {"version": 1, "username": username.casefold(),
             "sinceMs": millis(minus_months(now, 24))}
    atomic_json(file, state)
    return state


def read_month(cache_dir: Path, key: str, start_ms: int, end_ms: int, *,
               allow_earlier_end=False):
    file = cache_dir / f"{key}.json"
    if not file.exists():
        return None
    data = json.loads(file.read_text(encoding="utf-8"))
    previous_end = data.get("untilMs")
    if (data.get("version") != 1 or data.get("month") != key or
            data.get("sinceMs") != start_ms or not isinstance(previous_end, int) or
            previous_end > end_ms or
            (previous_end != end_ms and not allow_earlier_end) or
            not isinstance(data.get("games"), list)):
        return None
    return data


def build_output(username, cache_dir, now, windows):
    all_games = {}
    window_status = []
    for key, start, end in windows:
        cached = read_month(cache_dir, key, millis(start), millis(end),
                            allow_earlier_end=True)
        if cached:
            for g in cached["games"]:
                if not isinstance(g, dict) or not GAME_ID.fullmatch(str(g.get("id", ""))):
                    raise CollectionError(f"Cache inválido na janela {key}")
                all_games[g["id"]] = g
        window_status.append({
            "month": key, "complete": bool(cached and cached["untilMs"] == millis(end)),
            "available": cached is not None,
            "games": len(cached["games"]) if cached else 0,
        })
    games = sorted(all_games.values(), key=lambda x: (x["createdAt"], x["id"]))
    return {
        "schemaVersion": 1,
        "source": "Lichess - exportação pública de partidas ranqueadas",
        "player": username,
        "generatedAt": now.isoformat(timespec="seconds"),
        "coverage": {
            "requestedFrom": from_millis(millis(windows[0][1])).date().isoformat(),
            "requestedUntil": now.date().isoformat(),
            "monthsAvailable": sum(x["available"] for x in window_status),
            "monthsRequested": len(window_status),
            "complete": all(x["complete"] for x in window_status),
            "monthDetails": window_status,
            "dateBasis": "createdAt",
            "limitations": "Somente jogos publicos, ranqueados e terminados; historico parcial enquanto meses estiverem faltando.",
        },
        "totalGames": len(games),
        "games": games,
    }


def collect(*, username=USER, cache_dir=None, output=None, now=None,
            max_windows=2, fetcher=fetch_month, sleep=time.sleep):
    if not USERNAME.fullmatch(username):
        raise ValueError("Usuário Lichess inválido")
    if not isinstance(max_windows, int) or not 1 <= max_windows <= 36:
        raise ValueError("max_windows deve estar entre 1 e 36")
    now = now or utc_now()
    cache_dir = Path(cache_dir) if cache_dir is not None else (
        ROOT / ".cache" / "guerreiros" / username.casefold())
    output = Path(output) if output is not None else (
        ROOT / "data" / "guerreiros" / (username.casefold() + ".json"))
    state = load_state(cache_dir, username, now)
    since = from_millis(state["sinceMs"])
    windows = list(month_windows(since, now))
    candidates = []
    for key, start, end in reversed(windows):  # Prioriza dados recentes.
        cached = read_month(cache_dir, key, millis(start), millis(end),
                            allow_earlier_end=True)
        # Mês atual pode ganhar partidas novas, portanto não é congelado.
        full_month = end == next_month(start.replace(day=1, hour=0, minute=0,
                                                     second=0, microsecond=0))
        if cached and full_month and cached["untilMs"] == millis(end):
            continue
        # Não reconsultar o mês atual continuamente.
        checked = cached.get("checkedAtMs") if cached else None
        if cached and checked and millis(now) - checked < REFRESH_CURRENT_AFTER_SECONDS * 1000:
            continue
        candidates.append((key, start, end))
    for index, (key, start, end) in enumerate(candidates[:max_windows]):
        if index > 0:
            sleep(2)  # Uma requisição por vez, com intervalo discreto.
        print(f"Guerreiros: coletando {username}, {key} (somente ranked).")
        games = fetcher(username, millis(start), millis(end))
        if not isinstance(games, list):
            raise CollectionError("Coletor retornou conteúdo inválido")
        atomic_json(cache_dir / f"{key}.json", {
            "version": 1, "month": key, "username": username.casefold(),
            "sinceMs": millis(start), "untilMs": millis(end),
            "checkedAtMs": millis(now), "games": games,
        })
        print(f"Guerreiros: janela {key}: {len(games)} partida(s) válidas.")
    result = build_output(username, cache_dir, now, windows)
    atomic_json(output, result)
    cov = result["coverage"]
    print(f"Guerreiros: {result['totalGames']} jogos únicos, "
          f"{cov['monthsAvailable']}/{cov['monthsRequested']} meses disponíveis, "
          f"completo={cov['complete']}. Saída: {output}")
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--username", default=USER)
    parser.add_argument("--max-windows", type=int, default=2,
                        help="quantidade máxima de meses consultados nesta execução")
    parser.add_argument("--cache-dir", type=Path, default=None)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)
    try:
        collect(username=args.username, max_windows=args.max_windows,
                cache_dir=args.cache_dir, output=args.output)
    except (CollectionError, ValueError, OSError, json.JSONDecodeError) as exc:
        print(f"Guerreiros: coleta interrompida ({exc}). Cache anterior preservado.",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
