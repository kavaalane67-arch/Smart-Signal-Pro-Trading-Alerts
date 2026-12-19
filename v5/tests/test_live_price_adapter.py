import importlib
import sys
import types
import unittest

# Keep this adapter test runnable even in an offline test environment without CCXT.
if "ccxt" not in sys.modules:
    sys.modules["ccxt"] = types.ModuleType("ccxt")
scanner = importlib.import_module("scanner_v5")

class FakeExchange:
    def __init__(self, market, ticker, now=1_000_000):
        self._market = market
        self._ticker = ticker
        self._now = now

    def market(self, symbol):
        return self._market

    def fetch_ticker(self, symbol):
        return self._ticker

    def milliseconds(self):
        return self._now

class LivePriceAdapterTests(unittest.TestCase):
    def test_reads_exact_live_ticker(self):
        ex = FakeExchange(
            {"swap": True, "linear": True, "quote": "USDT", "settle": "USDT"},
            {"last": 65.7, "timestamp": 999_000},
        )
        self.assertEqual(scanner.fetch_live_price(ex, "HYPE/USDT:USDT", "FUTURES"), 65.7)

    def test_rejects_wrong_market_type(self):
        ex = FakeExchange(
            {"spot": True, "quote": "USDT"}, {"last": 65.7, "timestamp": 999_000}
        )
        with self.assertRaisesRegex(RuntimeError, "market mismatch"):
            scanner.fetch_live_price(ex, "HYPE/USDT", "FUTURES")

    def test_rejects_stale_ticker(self):
        ex = FakeExchange(
            {"spot": True, "quote": "USDT"}, {"last": 65.7, "timestamp": 700_000}
        )
        with self.assertRaisesRegex(RuntimeError, "Stale/future"):
            scanner.fetch_live_price(ex, "HYPE/USDT", "SPOT")

if __name__ == "__main__":
    unittest.main()
