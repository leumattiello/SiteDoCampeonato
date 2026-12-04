"""Testes de persistência de Guerreiros em planilha (100% offline)."""
from copy import deepcopy
from datetime import datetime, timezone
import re
import tempfile
from pathlib import Path
import unittest

from scripts.collect_guerreiros import millis, normalize_game
from scripts.guerreiros_sheets import (
    C_HEADERS, P_HEADERS, SheetStore, SheetsError, decode_game, encode_game,
)
from scripts.sync_guerreiros_sheets import synchronize, DEFAULT_SHEET_ID

UTC = timezone.utc
NOW = datetime(2026, 12, 4, 16, 0, tzinfo=UTC)


class MemorySheets:
    """Simula API values, inclusive falha após escrita parcial em Partidas."""

    def __init__(self):
        self.tables = {
            "Partidas": [P_HEADERS[:]],
            "Controle": [C_HEADERS[:]],
            "Configuracao": [
                ["key", "value"], ["username", "humberto_m"],
                ["schemaVersion", 1], ["sinceMs", ""],
            ],
        }
        self.writes = []
        self.fail_control = False

    def values(self, sheet, area):
        return deepcopy(self.tables[sheet])

    def ensure_capacity(self, sheet, required_row):
        pass

    def update(self, sheet, area, rows):
        self.writes.append((sheet, area))
        if sheet == "Controle" and self.fail_control:
            self.fail_control = False
            raise SheetsError("Falha simulada ao marcar mês")
        match = re.fullmatch(r"([A-Z]+)(\d+):([A-Z]+)(\d+)", area)
        if not match:
            raise ValueError("Área inválida")
        first = int(match.group(2))
        col = 0
        for letter in match.group(1):
            col = col * 26 + ord(letter) - 64
        col -= 1
        table = self.tables[sheet]
        for idx, row in enumerate(rows, first - 1):
            while len(table) <= idx:
                table.append([])
            while len(table[idx]) < col + len(row):
                table[idx].append("")
            for offset, value in enumerate(row):
                table[idx][col + offset] = deepcopy(value)


def game_for(start_ms, gid):
    game = {
        "id": gid, "rated": True, "createdAt": start_ms + 1000,
        "lastMoveAt": start_ms + 2000, "status": "mate", "winner": "white",
        "speed": "rapid", "perf": "rapid", "variant": "standard",
        "opening": {"eco": "C50", "name": "Italian Game"},
        "players": {"white": {"user": {"id": "Humberto_M"}, "rating": 1600},
                    "black": {"user": {"id": "Rival_123"}, "rating": 1500}},
    }
    return normalize_game(game, "Humberto_M",
                          start_ms=start_ms, end_ms=start_ms + 90000)


class Tests(unittest.TestCase):
    def test_schema_roundtrip_preserves_missing_and_rated(self):
        g = game_for(millis(datetime(2026, 12, 1, tzinfo=UTC)), "abcdefgh")
        g["opening"] = None
        restored = decode_game(encode_game(g))
        self.assertEqual(g, restored)
        row = encode_game(g)
        row[3] = False
        with self.assertRaises(SheetsError):
            decode_game(row)
        g["rated"] = False
        with self.assertRaises(SheetsError):
            encode_game(g)

    def test_initial_synchronization_writes_two_months(self):
        api = MemorySheets()
        calls = []
        def fetch(username, since, until):
            calls.append((since, until))
            return [game_for(since, f"g{len(calls):07d}")]
        result = synchronize(api=api, max_windows=2,
                             now=NOW, fetcher=fetch, sleep=lambda n: None)
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(result["games"]), 2)
        self.assertEqual(set(result["months"]), {"2026-11", "2026-12"})
        self.assertEqual(result["months"]["2026-11"]["complete"], True)
        self.assertEqual(result["months"]["2026-12"]["complete"], False)
        self.assertEqual(int(api.tables["Configuracao"][3][1]),
                         millis(datetime(2024, 12, 4, 16, tzinfo=UTC)))
        # Não há interface de escrita para a planilha oficial.
        self.assertNotEqual(DEFAULT_SHEET_ID,
                            "1YlGQwfYdT_J633frIN_wPiW3ExYqjC1gcum2xi1KwGc")

    def test_crash_after_game_append_is_idempotently_recovered(self):
        api = MemorySheets()
        api.fail_control = True
        attempts = []
        def fetch(username, since, until):
            attempts.append(since)
            return [game_for(since, "abcd1234")]
        with self.assertRaises(SheetsError):
            synchronize(api=api, max_windows=1, now=NOW,
                        fetcher=fetch, sleep=lambda n: None)
        self.assertEqual(len(api.tables["Partidas"]), 2)
        self.assertEqual(len(api.tables["Controle"]), 1)
        synchronize(api=api, max_windows=1, now=NOW,
                    fetcher=fetch, sleep=lambda n: None)
        self.assertEqual(len(api.tables["Partidas"]), 2)
        self.assertEqual(len(api.tables["Controle"]), 2)
        self.assertEqual(api.tables["Controle"][1][4], 1)

    def test_wrong_username_blocks_all_writes(self):
        api = MemorySheets()
        api.tables["Configuracao"][1][1] = "outra_conta"
        with self.assertRaises(SheetsError):
            synchronize(api=api, max_windows=1, now=NOW,
                        fetcher=lambda *args: [], sleep=lambda n: None)
        self.assertEqual(api.writes, [])

    def test_duplicate_ids_in_remote_abort_early(self):
        api = MemorySheets()
        game = game_for(millis(datetime(2026, 12, 1, tzinfo=UTC)), "abcdefgh")
        api.tables["Partidas"].extend([encode_game(game), encode_game(game)])
        with self.assertRaises(SheetsError):
            synchronize(api=api, max_windows=1, now=NOW,
                        fetcher=lambda *args: [], sleep=lambda n: None)
        self.assertEqual(api.writes, [])

    def test_false_month_count_fails_closed(self):
        api = MemorySheets()
        start = millis(datetime(2026, 12, 1, tzinfo=UTC))
        end = millis(NOW)
        api.tables["Configuracao"][3][1] = millis(
            datetime(2024, 12, 4, 16, tzinfo=UTC))
        api.tables["Controle"].append(
            ["2026-12", start, end, end, 500, False])
        with self.assertRaises(SheetsError):
            synchronize(api=api, max_windows=1, now=NOW,
                        fetcher=lambda *args: [], sleep=lambda n: None)
        self.assertEqual(api.writes, [])

if __name__ == "__main__":
    unittest.main()
