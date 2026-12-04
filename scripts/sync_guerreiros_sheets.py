#!/usr/bin/env python3
"""Guerreiros G1 — persistência incremental no Google Sheets de Humberto_M.

A planilha Google é a única fonte persistente de jogos e janelas concluídas.
O diretório local usado pelo coletor é temporário e sempre reconstituído
a partir da planilha antes de fazer qualquer consulta à API Lichess.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import os
from pathlib import Path
import sys
import tempfile
import time

from scripts.collect_guerreiros import CollectionError, collect, fetch_month
from scripts.guerreiros_sheets import SheetStore, SheetsApi, SheetsError

DEFAULT_USER = "Humberto_M"
DEFAULT_SHEET_ID = "1klHzciIsyFdEEtDntK2vjOcLPj_yJ941hUcYT_bNt6E"


def synchronize(*, spreadsheet_id=DEFAULT_SHEET_ID, username=DEFAULT_USER,
                max_windows=2, api=None, fetcher=fetch_month, sleep=time.sleep,
                now=None):
    if not isinstance(max_windows, int) or not 1 <= max_windows <= 12:
        raise ValueError("max_windows deve estar entre 1 e 12")
    now = now or datetime.now(timezone.utc)
    store = SheetStore(api or SheetsApi(spreadsheet_id), username)
    with tempfile.TemporaryDirectory(prefix="guerreiros-g1-") as work:
        base = Path(work)
        cache_dir = base / "cache"
        output = base / "guerreiro.json"
        store.hydrate(cache_dir, now)
        previous = None
        synced = 0
        for cycle in range(max_windows):
            if cycle:
                sleep(2)
            result = collect(
                username=username, cache_dir=cache_dir, output=output,
                now=now, max_windows=1, fetcher=fetcher, sleep=sleep)
            # Esta etapa só atualiza o marcador de conclusão DEPOIS
            # de ler novamente e confirmar os IDs e o volume gravados.
            updated = store.persist(cache_dir, now)
            synced += updated
            if updated == 0:
                break
            previous = result
        print(f"Guerreiros G1: {synced} janela(s) persistida(s) na planilha "
              f"{spreadsheet_id}; não modifica a planilha oficial.")
        return store.snapshot()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spreadsheet-id", default=os.environ.get(
        "GOOGLE_GUERREIROS_SHEET_ID", DEFAULT_SHEET_ID))
    parser.add_argument("--username", default=DEFAULT_USER)
    parser.add_argument("--max-windows", type=int, default=2)
    args = parser.parse_args(argv)
    try:
        synchronize(spreadsheet_id=args.spreadsheet_id,
                    username=args.username, max_windows=args.max_windows)
    except (CollectionError, SheetsError, ValueError, OSError) as exc:
        print(f"Guerreiros G1: sincronização interrompida: {exc}",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
