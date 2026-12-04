"""Guerreiros G1 — testes offline, sem chamadas reais ao Lichess."""
from datetime import datetime, timezone
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlparse

from scripts.collect_guerreiros import (
    CollectionError, collect, fetch_month, millis, minus_months, month_windows,
    normalize_game,
)

UTC = timezone.utc
DT = lambda y, m, d: datetime(y, m, d, 12, 0, tzinfo=UTC)


def fixture(*, created=None, rated=True, status="mate", winner="white",
            white="Humberto_M", black="OutraConta", gid="abcdefgh"):
    created = created if created is not None else millis(DT(2026, 11, 12))
    return {
        "id": gid, "rated": rated, "createdAt": created, "lastMoveAt": created + 1000,
        "status": status, "winner": winner, "variant": "standard",
        "speed": "rapid", "perf": "rapid",
        "players": {
            "white": {"user": {"id": white}, "rating": 1600, "ratingDiff": 7},
            "black": {"user": {"id": black}, "rating": 1520, "ratingDiff": -7},
        },
        "opening": {"eco": "C50", "name": "Italian Game"},
    }


class TestDateWindows(unittest.TestCase):
    def test_twenty_four_calendar_months_leap_day(self):
        self.assertEqual(minus_months(DT(2024, 2, 29), 24), DT(2022, 2, 28))
        self.assertEqual(minus_months(DT(2026, 12, 4), 24), DT(2024, 12, 4))

    def test_windows_do_not_overlap_and_use_exclusive_end(self):
        s = DT(2026, 10, 5)
        e = DT(2026, 12, 4)
        windows = list(month_windows(s, e))
        self.assertEqual([x[0] for x in windows],
                         ["2026-10", "2026-11", "2026-12"])
        self.assertEqual(windows[0][1], s)
        self.assertEqual(windows[-1][2], e)
        self.assertEqual(windows[0][2], windows[1][1])
        self.assertEqual(windows[1][2], windows[2][1])


class TestNormalize(unittest.TestCase):
    def setUp(self):
        self.start = millis(DT(2026, 11, 1))
        self.end = millis(DT(2026, 12, 1))

    def norm(self, data):
        return normalize_game(data, "Humberto_M",
                              start_ms=self.start, end_ms=self.end)

    def test_win_with_opening_and_rating(self):
        g = self.norm(fixture())
        self.assertEqual((g["id"], g["result"], g["color"]),
                         ("abcdefgh", "win", "white"))
        self.assertEqual(g["rating"], 1600)
        self.assertEqual(g["opponent"]["rating"], 1520)
        self.assertEqual(g["opening"], {"eco": "C50", "name": "Italian Game"})
        self.assertEqual(g["variant"], "standard")
        self.assertEqual(g["url"], "https://lichess.org/abcdefgh")
        self.assertNotIn("moves", g)

    def test_loss_playing_black_and_draw(self):
        black = self.norm(fixture(white="OutraConta", black="Humberto_M"))
        self.assertEqual((black["result"], black["color"]), ("loss", "black"))
        game = fixture(status="draw", winner=None)
        self.assertEqual(self.norm(game)["result"], "draw")

    def test_never_accept_casual_aborted_active_wrong_user_or_other_window(self):
        games = [
            fixture(rated=False), fixture(status="aborted", winner=None),
            fixture(status="started", winner=None),
            fixture(white="Outro", black="OutraConta"),
            fixture(created=millis(DT(2026, 10, 30))),
            fixture(gid="../bad"), fixture(status="mate", winner=None),
        ]
        for g in games:
            with self.subTest(game=g):
                self.assertIsNone(self.norm(g))

    def test_missing_opening_and_guest_not_fabricated(self):
        g = fixture()
        g.pop("opening")
        self.assertIsNone(self.norm(g)["opening"])
        g["players"]["white"].pop("user")
        self.assertIsNone(self.norm(g))

    def test_chess960_kept_separate_from_standard(self):
        g = fixture()
        g["variant"] = "chess960"
        self.assertEqual(self.norm(g)["variant"], "chess960")


class TestFetch(unittest.TestCase):
    def test_ndjson_request_is_rated_finished_and_unbounded(self):
        start = millis(DT(2026, 11, 1))
        end = millis(DT(2026, 12, 1))
        recorded = []
        body = ((json.dumps(fixture()) + "\n") +
                json.dumps(fixture(rated=False, gid="bbbbbbbb")) + "\n").encode()
        def opener(request, timeout):
            recorded.append((request, timeout))
            return BytesIO(body)
        games = fetch_month("Humberto_M", start, end, opener=opener)
        self.assertEqual(len(games), 1)
        req, _ = recorded[0]
        self.assertEqual(req.get_header("Accept"), "application/x-ndjson")
        query = parse_qs(urlparse(req.full_url).query)
        for field, value in [("rated", "true"), ("ongoing", "false"),
                             ("finished", "true"), ("moves", "false"),
                             ("opening", "true")]:
            self.assertEqual(query[field], [value])
        self.assertNotIn("max", query)
        self.assertEqual(int(query["since"][0]), start)
        self.assertEqual(int(query["until"][0]), end - 1)

    def test_429_waits_at_least_sixty_seconds_before_retry(self):
        calls, delays = [], []
        start, end = millis(DT(2026, 11, 1)), millis(DT(2026, 12, 1))
        def opener(req, timeout):
            calls.append(1)
            if len(calls) == 1:
                raise HTTPError(req.full_url, 429, "rate limit",
                                {"Retry-After": "5"}, None)
            return BytesIO((json.dumps(fixture()) + "\n").encode())
        games = fetch_month("Humberto_M", start, end, opener=opener,
                            sleep=delays.append)
        self.assertEqual(len(games), 1)
        self.assertEqual(delays, [60])

    def test_429_second_attempt_stops_without_partial_cache(self):
        delays = []
        def opener(req, timeout):
            raise HTTPError(req.full_url, 429, "rate limit", {}, None)
        with self.assertRaises(CollectionError):
            fetch_month("Humberto_M", millis(DT(2026, 11, 1)),
                        millis(DT(2026, 12, 1)), opener=opener,
                        sleep=delays.append)
        self.assertEqual(delays, [60])

    def test_corrupt_ndjson_aborts_window(self):
        with self.assertRaises(CollectionError):
            fetch_month("Humberto_M", millis(DT(2026, 11, 1)),
                        millis(DT(2026, 12, 1)),
                        opener=lambda req, timeout: BytesIO(b"{bad json}\n"))


class TestCollection(unittest.TestCase):
    def test_progressive_collection_uses_cache_and_marks_partial(self):
        now = DT(2026, 12, 4)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            calls = []
            def fetcher(username, start, end):
                calls.append((username, start, end))
                return [normalize_game(
                    fixture(created=start + 1000, gid=f"{len(calls):08d}"),
                    username, start_ms=start, end_ms=end)]
            first = collect(now=now, cache_dir=root / "cache",
                            output=root / "data.json", fetcher=fetcher,
                            max_windows=2, sleep=lambda t: None)
            self.assertEqual(len(calls), 2)
            self.assertEqual(first["totalGames"], 2)
            self.assertFalse(first["coverage"]["complete"])
            self.assertEqual(first["coverage"]["monthsAvailable"], 2)
            self.assertEqual(first["coverage"]["monthsRequested"], 25)
            self.assertTrue((root / "cache" / "state.json").exists())
            second = collect(now=now, cache_dir=root / "cache",
                             output=root / "data.json", fetcher=fetcher,
                             max_windows=2, sleep=lambda t: None)
            self.assertEqual(len(calls), 4)
            self.assertEqual(second["totalGames"], 4)
            self.assertEqual(second["coverage"]["monthsAvailable"], 4)
            self.assertEqual(second["coverage"]["requestedFrom"], "2024-12-04")
            self.assertEqual(json.loads((root / "data.json").read_text())
                             ["totalGames"], 4)

    def test_month_not_marked_complete_when_failed(self):
        now = DT(2026, 12, 4)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            def bad(username, start, end):
                raise CollectionError("HTTP 403")
            with self.assertRaises(CollectionError):
                collect(now=now, cache_dir=root / "cache",
                        output=root / "data.json", fetcher=bad)
            self.assertTrue((root / "cache" / "state.json").exists())
            self.assertEqual(list((root / "cache").glob("????-??.json")), [])

    def test_current_month_refreshed_after_one_day(self):
        now = DT(2026, 12, 4)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            calls = []
            def fetcher(username, start, end):
                calls.append((start, end))
                return []
            opts = dict(cache_dir=root / "cache", output=root / "out.json",
                        fetcher=fetcher, max_windows=1, sleep=lambda t: None)
            collect(now=now, **opts)
            self.assertEqual(len(calls), 1)
            collect(now=now, **opts)
            self.assertEqual(len(calls), 2)  # passa a consultar novembro
            collect(now=DT(2026, 12, 6), **opts)
            self.assertEqual(len(calls), 3)  # volta a consultar dezembro


if __name__ == "__main__":
    unittest.main()
