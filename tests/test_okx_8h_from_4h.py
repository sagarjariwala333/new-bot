"""OKX has no 8H candle (owner 2026-11-25: "ok lets try"): the bot builds it from two native 4H candles.
Checks: the joined candle is correct, it lines up with Binance / TradingView (00:00, 08:00, 16:00 UTC), the still-forming
last candle is kept as the LAST row (the bot drops its last row as the forming one), a wrong or holey series raises
instead of guessing, and the adapter really asks OKX for 4H and nothing else."""
import os
import random
import sys
import unittest

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import tests._aiohttp_stub  # noqa: F401,E402
import tests._pydantic_stub  # noqa: F401,E402
import tests._fastapi_stub  # noqa: F401,E402

from app.okx_futures import OKXFuturesClient, build_8h_from_4h, EIGHT_H_MS, FOUR_H_MS  # noqa: E402
from app import default_settings as ds  # noqa: E402
from tests.test_okx_futures import _install_fake_session  # noqa: E402

H = 3_600_000
T0 = 1_700_000_000_000 - (1_700_000_000_000 % 86_400_000)      # a real 00:00 UTC (start of a day, so also an 8H boundary)


def row(t, o, h, l, c, v):
    """A normalized OKX row (the shape get_klines returns)."""
    return [int(t), str(o), str(h), str(l), str(c), str(v), int(t), "0", 0, "0", "0", "0"]


def raw4h(t, o, h, l, c, v, confirm="1"):
    """A raw OKX candle: [ts,o,h,l,c,vol,volCcy,volCcyQuote,confirm]."""
    return [str(int(t)), str(o), str(h), str(l), str(c), str(v), "0", "0", confirm]


class TestBuild8h(unittest.TestCase):
    def test_two_4h_make_one_8h(self):
        rows = [row(T0, 100, 110, 95, 105, 2), row(T0 + FOUR_H_MS, 105, 120, 101, 90, 3)]
        out = build_8h_from_4h(rows, 10)
        self.assertEqual(len(out), 1)
        r = out[0]
        self.assertEqual(r[0], T0)                       # starts on the 8H boundary
        self.assertEqual(r[1], "100")                    # open of the FIRST 4H
        self.assertEqual(r[2], "120")                    # highest high
        self.assertEqual(r[3], "95")                     # lowest low
        self.assertEqual(r[4], "90")                     # close of the LAST 4H
        self.assertEqual(float(r[5]), 5.0)               # volume adds up
        self.assertEqual(len(r), 12)

    def test_boundaries_are_00_08_16_utc(self):
        rows = [row(T0 + i * FOUR_H_MS, 1, 1, 1, 1, 1) for i in range(6)]
        out = build_8h_from_4h(rows, 10)
        self.assertEqual([int(r[0]) % 86_400_000 for r in out], [0, 8 * H, 16 * H])
        self.assertEqual([int(r[0]) for r in out], [T0, T0 + EIGHT_H_MS, T0 + 2 * EIGHT_H_MS])

    def test_last_row_forming_with_only_first_4h_is_kept(self):
        rows = [row(T0 + i * FOUR_H_MS, 1, 1, 1, 1, 1) for i in range(5)]      # 5th = first half of a new 8H candle
        out = build_8h_from_4h(rows, 10)
        self.assertEqual(len(out), 3)
        self.assertEqual(int(out[-1][0]), T0 + 2 * EIGHT_H_MS)                 # forming 8H is the LAST row

    def test_last_row_forming_with_both_4h_is_kept(self):
        rows = [row(T0 + i * FOUR_H_MS, 1, 1, 1, 1, 1) for i in range(4)]
        out = build_8h_from_4h(rows, 10)
        self.assertEqual(len(out), 2)

    def test_history_starting_in_the_middle_of_an_8h_is_left_out(self):
        rows = [row(T0 + FOUR_H_MS, 1, 1, 1, 1, 1)] + [row(T0 + (2 + i) * FOUR_H_MS, 1, 1, 1, 1, 1) for i in range(4)]
        out = build_8h_from_4h(rows, 10)
        self.assertEqual([int(r[0]) for r in out], [T0 + EIGHT_H_MS, T0 + 2 * EIGHT_H_MS])

    def test_limit_keeps_the_newest(self):
        rows = [row(T0 + i * FOUR_H_MS, i, i, i, i, 1) for i in range(20)]
        out = build_8h_from_4h(rows, 3)
        self.assertEqual(len(out), 3)
        self.assertEqual(int(out[-1][0]), T0 + 9 * EIGHT_H_MS)

    def test_missing_4h_inside_raises(self):
        rows = [row(T0, 1, 1, 1, 1, 1), row(T0 + FOUR_H_MS, 1, 1, 1, 1, 1),
                row(T0 + EIGHT_H_MS, 1, 1, 1, 1, 1),                           # second half of this 8H missing
                row(T0 + 2 * EIGHT_H_MS, 1, 1, 1, 1, 1), row(T0 + 2 * EIGHT_H_MS + FOUR_H_MS, 1, 1, 1, 1, 1)]
        with self.assertRaises(RuntimeError):
            build_8h_from_4h(rows, 10)

    def test_lone_last_4h_that_is_a_second_half_raises(self):
        rows = [row(T0, 1, 1, 1, 1, 1), row(T0 + FOUR_H_MS, 1, 1, 1, 1, 1), row(T0 + EIGHT_H_MS + FOUR_H_MS, 1, 1, 1, 1, 1)]
        with self.assertRaises(RuntimeError):
            build_8h_from_4h(rows, 10)

    def test_not_on_a_4h_boundary_raises(self):
        with self.assertRaises(RuntimeError):
            build_8h_from_4h([row(T0 + 3_600_000, 1, 1, 1, 1, 1)], 10)

    def test_same_result_as_building_8h_straight_from_1h(self):
        """Independent check: 1h -> 4h -> 8h must equal 1h -> 8h."""
        rnd = random.Random(7)
        price, hours = 100.0, []
        for i in range(8 * 40):
            o = price
            c = o + rnd.uniform(-2, 2)
            h = max(o, c) + rnd.uniform(0, 1)
            l = min(o, c) - rnd.uniform(0, 1)
            hours.append((T0 + i * H, o, h, l, c, rnd.uniform(1, 9)))
            price = c

        def join(items, n):
            out = []
            for k in range(0, len(items), n):
                g = items[k:k + n]
                out.append((g[0][0], g[0][1], max(x[2] for x in g), min(x[3] for x in g), g[-1][4], sum(x[5] for x in g)))
            return out
        four = join(hours, 4)
        direct8 = join(hours, 8)
        out = build_8h_from_4h([row(*x) for x in four], 1000)
        self.assertEqual(len(out), len(direct8))
        for a, b in zip(out, direct8):
            self.assertEqual(int(a[0]), b[0])
            for i in range(1, 5):
                self.assertAlmostEqual(float(a[i]), b[i], places=9)
            self.assertAlmostEqual(float(a[5]), b[5], places=9)


class TestGetKlines8h(unittest.IsolatedAsyncioTestCase):
    async def test_8h_asks_okx_for_4h_only_and_returns_joined_rows(self):
        client = OKXFuturesClient(api_key="k", api_secret="s", passphrase="p")
        newest_first = [raw4h(T0 + i * FOUR_H_MS, 100 + i, 110 + i, 90 + i, 105 + i, 1) for i in range(5, -1, -1)]
        fake = _install_fake_session(client, [(200, {"code": "0", "msg": "", "data": newest_first})])
        rows = await client.get_klines("BTC-USDT-SWAP", "8h", limit=2)
        self.assertEqual(len(fake.calls), 1)
        self.assertIn("bar=4H", fake.calls[0]["url"])
        self.assertNotIn("bar=8H", fake.calls[0]["url"])
        self.assertEqual(len(rows), 2)
        self.assertEqual([r[0] for r in rows], [T0 + EIGHT_H_MS, T0 + 2 * EIGHT_H_MS])
        for r in rows:
            self.assertEqual(len(r), 12)
        df = pd.DataFrame(rows, columns=["open_time", "open", "high", "low", "close", "volume", "close_time",
                                         "qav", "trades", "tbbav", "tbqav", "ignore"])
        for col in ["open", "high", "low", "close"]:
            df[col] = df[col].astype(float)
        df["open_time"] = df["open_time"].astype("int64")
        self.assertEqual(df["open"].tolist(), [102.0, 104.0])         # open of the first 4H of each 8H
        self.assertEqual(df["close"].tolist(), [108.0, 110.0])        # close of the last 4H of each 8H

    async def test_other_timeframes_are_still_native(self):
        client = OKXFuturesClient(api_key="k", api_secret="s", passphrase="p")
        data = [raw4h(T0 + FOUR_H_MS, 1, 1, 1, 1, 1), raw4h(T0, 1, 1, 1, 1, 1)]
        fake = _install_fake_session(client, [(200, {"code": "0", "msg": "", "data": data})])
        rows = await client.get_klines("BTC-USDT-SWAP", "4h", limit=2)
        self.assertIn("bar=4H", fake.calls[0]["url"])
        self.assertEqual(len(rows), 2)
        with self.assertRaises(ValueError):
            await client.get_klines("BTC-USDT-SWAP", "7h", limit=2)

    async def test_candle_cache_works_with_the_joined_8h(self):
        from app.candle_cache import cached_klines
        client = OKXFuturesClient(api_key="k", api_secret="s", passphrase="p")
        data = [raw4h(T0 + i * FOUR_H_MS, 1, 1, 1, 1, 1) for i in range(59, -1, -1)]      # 60 x 4h >= 2 x 20 + 2 asked
        _install_fake_session(client, [(200, {"code": "0", "msg": "", "data": data})])
        rows = await cached_klines(client, "BTC-USDT-SWAP", "8h", 20)
        self.assertEqual(len(rows), 20)
        self.assertEqual(int(rows[-1][0]) - int(rows[-2][0]), EIGHT_H_MS)


class TestOkx8hAllowed(unittest.TestCase):
    def test_settings_accept_8h_for_okx(self):
        self.assertIn("8h", ds.OKX_VALID_TIMEFRAMES)
        self.assertNotIn("7h", ds.OKX_VALID_TIMEFRAMES)

    def test_api_schema_accepts_8h_for_okx(self):
        from app.api import schemas
        self.assertEqual(schemas._validate_okx_timeframe("8h"), "8h")
        with self.assertRaises(ValueError):
            schemas._validate_okx_timeframe("7h")


if __name__ == "__main__":
    unittest.main()
