#!/usr/bin/env python3
"""Guerreiros G1 — Google Sheets como fonte persistente do histórico mensal.

A planilha pertence ao jogador, e NÃO à planilha oficial do campeonato.
A API do Google Sheets é usada com credenciais de serviço guardadas em
GitHub Secrets. Nunca grava credenciais no Drive, no código ou em artefatos.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import time
from urllib.parse import quote

from scripts.collect_guerreiros import (
    GAME_ID, USERNAME, atomic_json, millis, minus_months, month_windows, next_month,
)

SCHEMA = 1
P_HEADERS = [
    "id", "createdAt", "lastMoveAt", "rated", "status", "result", "color",
    "opponentId", "opponentRating", "rating", "ratingDiff", "speed", "perf",
    "variant", "eco", "openingName", "url",
]
C_HEADERS = ["month", "sinceMs", "untilMs", "checkedAtMs", "totalGames", "complete"]
CONFIG_HEADERS = ["key", "value"]
MONTH_KEY = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
SPREADSHEET_ID = re.compile(r"^[A-Za-z0-9_-]{20,100}$")
MAX_BATCH_ROWS = 250


class SheetsError(Exception):
    """Falha de sincronização: não declarar janela como concluída."""


def _int(value, *, nullable=False):
    if value in (None, "") and nullable:
        return None
    if isinstance(value, bool):
        raise SheetsError("Valor numérico inválido")
    if isinstance(value, (int, float)) and int(value) == value:
        return int(value)
    if isinstance(value, str) and re.fullmatch(r"-?\d+", value):
        return int(value)
    raise SheetsError("Valor numérico inválido")


def _bool(value):
    if value is True or value == "TRUE":
        return True
    if value is False or value == "FALSE":
        return False
    raise SheetsError("Valor booleano inválido")


def encode_game(game):
    if game.get("rated") is not True:
        raise SheetsError("Somente partidas ranqueadas podem ser gravadas")
    opening = game.get("opening") or {}
    opponent = game.get("opponent") or {}
    return [
        game["id"], game["createdAt"], game.get("lastMoveAt") or "",
        True, game["status"], game["result"], game["color"],
        opponent["id"], opponent.get("rating") if opponent.get("rating") is not None else "",
        game.get("rating") if game.get("rating") is not None else "",
        game.get("ratingDiff") if game.get("ratingDiff") is not None else "",
        game.get("speed") or "", game.get("perf") or "", game.get("variant") or "",
        opening.get("eco") or "", opening.get("name") or "", game["url"],
    ]


def decode_game(row):
    row = list(row) + [""] * max(0, len(P_HEADERS) - len(row))
    if len(row) > len(P_HEADERS):
        raise SheetsError("Linha de partida com colunas extras")
    (gid, created, end, rated, status, result, color, opponent_id,
     opponent_rating, rating, rating_diff, speed, perf, variant, eco, name, url) = row
    if not isinstance(gid, str) or not GAME_ID.fullmatch(gid):
        raise SheetsError("ID inválido na aba Partidas")
    if _bool(rated) is not True:
        raise SheetsError("Partida não ranqueada na base Guerreiros")
    if result not in ("win", "loss", "draw") or color not in ("white", "black"):
        raise SheetsError("Resultado ou cor inválidos na aba Partidas")
    if not isinstance(opponent_id, str) or not USERNAME.fullmatch(opponent_id):
        raise SheetsError("Adversário inválido na aba Partidas")
    if url != "https://lichess.org/" + gid:
        raise SheetsError("URL divergente do ID na aba Partidas")
    created = _int(created)
    if created <= 0:
        raise SheetsError("Data inválida na aba Partidas")
    op = {"eco": eco or None, "name": name or None} if eco or name else None
    return {
        "id": gid, "url": url, "createdAt": created,
        "lastMoveAt": _int(end, nullable=True), "rated": True,
        "status": status, "result": result, "color": color,
        "opponent": {"id": opponent_id, "rating": _int(opponent_rating, nullable=True)},
        "rating": _int(rating, nullable=True),
        "ratingDiff": _int(rating_diff, nullable=True),
        "speed": speed or None, "perf": perf or None, "variant": variant or None,
        "opening": op,
    }


def decode_control(row, index):
    row = list(row) + [""] * max(0, len(C_HEADERS) - len(row))
    if len(row) > len(C_HEADERS):
        raise SheetsError("Colunas extras na aba Controle")
    key, start, until, checked, count, complete = row
    if not isinstance(key, str) or not MONTH_KEY.fullmatch(key):
        raise SheetsError("Mês inválido na aba Controle")
    start, until, checked, count = (_int(x) for x in (start, until, checked, count))
    if min(start, checked) <= 0 or until <= start or count < 0:
        raise SheetsError("Intervalo ou contagem inválida na aba Controle")
    return {
        "month": key, "sinceMs": start, "untilMs": until, "checkedAtMs": checked,
        "totalGames": count, "complete": _bool(complete), "rowIndex": index,
    }


class SheetsApi:
    """Cliente REST. Importa dependências de autenticação apenas em produção."""

    def __init__(self, spreadsheet_id, session=None):
        if not SPREADSHEET_ID.fullmatch(spreadsheet_id):
            raise SheetsError("ID de planilha inválido")
        self.spreadsheet_id = spreadsheet_id
        if session is None:
            raw = os.environ.get("GOOGLE_GUERREIROS_SERVICE_ACCOUNT_JSON")
            if not raw:
                raise SheetsError(
                    "Falta GitHub Secret GOOGLE_GUERREIROS_SERVICE_ACCOUNT_JSON")
            try:
                from google.oauth2.service_account import Credentials
                from google.auth.transport.requests import AuthorizedSession
                info = json.loads(raw)
                creds = Credentials.from_service_account_info(
                    info, scopes=["https://www.googleapis.com/auth/spreadsheets"])
                session = AuthorizedSession(creds)
            except (ImportError, ValueError, TypeError, KeyError) as exc:
                raise SheetsError(
                    "Credencial de serviço inválida ou dependência ausente") from exc
        self.session = session

    def _call(self, method, suffix, *, params=None, payload=None):
        url = ("https://sheets.googleapis.com/v4/spreadsheets/" +
               self.spreadsheet_id + suffix)
        try:
            response = self.session.request(
                method, url, params=params, json=payload, timeout=60)
        except Exception as exc:
            # A escrita pode ter sido aceita. Não reenvie sem reler a planilha.
            raise SheetsError("Falha de rede na API Google Sheets; reexecutar com verificação") from exc
        if not 200 <= response.status_code < 300:
            raise SheetsError(f"Google Sheets HTTP {response.status_code}; "
                              "conferir permissão e cotas; segredo não exibido")
        try:
            return response.json()
        except ValueError as exc:
            raise SheetsError("Resposta JSON inválida da API Google Sheets") from exc

    def values(self, sheet, area):
        location = quote(sheet + "!" + area, safe="!:$")
        response = self._call(
            "GET", "/values/" + location,
            params={"valueRenderOption": "UNFORMATTED_VALUE"})
        return response.get("values") or []

    def update(self, sheet, area, rows):
        location = quote(sheet + "!" + area, safe="!:$")
        self._call("PUT", "/values/" + location,
                   params={"valueInputOption": "RAW"},
                   payload={"range": sheet + "!" + area, "majorDimension": "ROWS",
                            "values": rows})

    def ensure_capacity(self, sheet, required_row):
        metadata = self._call(
            "GET", "", params={"fields": "sheets(properties(sheetId,title,gridProperties(rowCount)))"})
        properties = next((x["properties"] for x in metadata.get("sheets", [])
                           if x["properties"].get("title") == sheet), None)
        if properties is None:
            raise SheetsError(f"Aba obrigatória não encontrada: {sheet}")
        current = properties["gridProperties"]["rowCount"]
        if required_row > current:
            self._call(
                "POST", ":batchUpdate",
                payload={"requests": [{"appendDimension": {
                    "sheetId": properties["sheetId"], "dimension": "ROWS",
                    "length": required_row - current + 100,
                }}]})


class SheetStore:
    """Persistência verificada: grava jogos antes do marcador de conclusão."""

    def __init__(self, api, username):
        if not USERNAME.fullmatch(username):
            raise SheetsError("Nick inválido")
        self.api = api
        self.username = username.casefold()

    def snapshot(self):
        conf = self.api.values("Configuracao", "A1:B10")
        pr = self.api.values("Partidas", "A1:Q")
        co = self.api.values("Controle", "A1:F")
        if not conf or conf[0] != CONFIG_HEADERS:
            raise SheetsError("Cabeçalho inválido em Configuracao")
        if not pr or pr[0] != P_HEADERS:
            raise SheetsError("Cabeçalho inválido em Partidas")
        if not co or co[0] != C_HEADERS:
            raise SheetsError("Cabeçalho inválido em Controle")
        config = {}
        for row in conf[1:]:
            if not row or not row[0]:
                continue
            if row[0] in config or (len(row) < 2 and row[0] != "sinceMs"):
                raise SheetsError("Configuração duplicada ou vazia")
            config[str(row[0])] = row[1] if len(row) > 1 else ""
        if config.get("username") != self.username or _int(
                config.get("schemaVersion")) != SCHEMA:
            raise SheetsError("Planilha não corresponde ao jogador/versão esperados")
        since = _int(config.get("sinceMs"), nullable=True)
        existing = {}
        for idx, row in enumerate(pr[1:], 2):
            if not row or not row[0]:
                continue
            g = decode_game(row)
            if g["id"] in existing:
                raise SheetsError(f"ID duplicado na linha {idx}; corrigir manualmente")
            existing[g["id"]] = g
        months = {}
        for idx, row in enumerate(co[1:], 2):
            if not row or not row[0]:
                continue
            c = decode_control(row, idx)
            if c["month"] in months:
                raise SheetsError("Mês duplicado na aba Controle")
            months[c["month"]] = c
        return {"since": since, "games": existing,
                "months": months, "nextGameRow": len(pr) + 1,
                "nextControlRow": len(co) + 1}

    def hydrate(self, cache_dir: Path, now: datetime):
        """Estado remoto é autoritativo; nunca confia no cache efêmero da Action."""
        cache_dir.mkdir(parents=True, exist_ok=True)
        remote = self.snapshot()
        since = remote["since"]
        if since is None:
            since = millis(minus_months(now, 24))
            self.api.update("Configuracao", "B4:B4", [[since]])
            if self.snapshot()["since"] != since:
                raise SheetsError("Falha ao confirmar sinceMs na Configuracao")
        if since <= 0 or since > millis(now):
            raise SheetsError("Marco temporal inválido na Configuracao")
        atomic_json(cache_dir / "state.json", {
            "version": SCHEMA, "username": self.username, "sinceMs": since,
        })
        windows = {key: (millis(start), millis(end))
                   for key, start, end in month_windows(
                       datetime.fromtimestamp(since / 1000, timezone.utc), now)}
        games_by_month = defaultdict(list)
        for g in remote["games"].values():
            key = datetime.fromtimestamp(
                g["createdAt"] / 1000, timezone.utc).strftime("%Y-%m")
            if key not in windows:
                raise SheetsError("Partida fora do período configurado")
            games_by_month[key].append(g)
        for key, month in remote["months"].items():
            if key not in windows:
                raise SheetsError("Controle com mês fora do período configurado")
            start, target_end = windows[key]
            if month["sinceMs"] != start or not start < month["untilMs"] <= target_end:
                raise SheetsError("Intervalos de Controle não coincidem com a janela")
            records = games_by_month.pop(key, [])
            if len(records) != month["totalGames"]:
                raise SheetsError(f"Quantidade de partidas divergente em {key}")
            if any(not start <= g["createdAt"] < month["untilMs"] for g in records):
                raise SheetsError("Partida fora da cobertura declarada")
            atomic_json(cache_dir / (key + ".json"), {
                "version": 1, "month": key, "username": self.username,
                "sinceMs": start, "untilMs": month["untilMs"],
                "checkedAtMs": month["checkedAtMs"], "games": records,
            })
        # Linhas sem Controle podem resultar de escrita interrompida. Elas
        # continuam na planilha e serão deduplicadas na próxima coleta.
        return remote

    def persist(self, cache_dir: Path, now: datetime):
        """Confere a escrita das linhas antes de declarar mês disponível."""
        remote = self.snapshot()
        since = remote["since"]
        if since is None:
            raise SheetsError("Configuração temporal ausente")
        changed = 0
        for key, start, end in month_windows(
                datetime.fromtimestamp(since / 1000, timezone.utc), now):
            month_path = cache_dir / (key + ".json")
            if not month_path.exists():
                continue
            payload = json.loads(month_path.read_text(encoding="utf-8"))
            if (payload.get("version") != 1 or payload.get("month") != key or
                    payload.get("sinceMs") != millis(start) or
                    not isinstance(payload.get("games"), list)):
                raise SheetsError(f"Cache inválido na janela {key}")
            old = remote["months"].get(key)
            until = payload.get("untilMs")
            if not isinstance(until, int) or not millis(start) < until <= millis(end):
                raise SheetsError(f"Fim inválido na janela {key}")
            if old and old["untilMs"] == until and old["checkedAtMs"] >= payload["checkedAtMs"]:
                continue
            games = payload["games"]
            ids = [g["id"] for g in games]
            if len(set(ids)) != len(ids):
                raise SheetsError(f"IDs duplicados na janela {key}")
            if any(not millis(start) <= g["createdAt"] < until for g in games):
                raise SheetsError(f"Partida fora da janela {key}")
            # Se houve append parcial e falha antes de registrar Controle,
            # reler a aba evita escrever duplicatas após retomada.
            remote = self.snapshot()
            new = [g for g in games if g["id"] not in remote["games"]]
            for offset in range(0, len(new), MAX_BATCH_ROWS):
                chunk = new[offset:offset + MAX_BATCH_ROWS]
                first = remote["nextGameRow"]
                last = first + len(chunk) - 1
                self.api.ensure_capacity("Partidas", last)
                self.api.update(
                    "Partidas", f"A{first}:Q{last}",
                    [encode_game(g) for g in chunk])
                remote = self.snapshot()
                if not all(g["id"] in remote["games"] for g in chunk):
                    raise SheetsError("Gravação de partidas não confirmada")
            # Os registros já existentes da janela também devem estar presentes.
            actual = [g for g in remote["games"].values()
                      if millis(start) <= g["createdAt"] < until]
            if len(actual) != len(games) or set(x["id"] for x in actual) != set(ids):
                raise SheetsError(f"Verificação final de quantidade falhou: {key}")
            month = remote["months"].get(key)
            row_idx = month["rowIndex"] if month else remote["nextControlRow"]
            complete = until == millis(
                next_month(start.replace(day=1, hour=0, minute=0,
                                         second=0, microsecond=0)))
            self.api.ensure_capacity("Controle", row_idx)
            self.api.update("Controle", f"A{row_idx}:F{row_idx}", [[
                key, millis(start), until, payload["checkedAtMs"], len(games),
                complete,
            ]])
            confirmed = self.snapshot()["months"].get(key)
            if (not confirmed or confirmed["untilMs"] != until or
                    confirmed["totalGames"] != len(games)):
                raise SheetsError("Falha ao confirmar Controle")
            changed += 1
        return changed
