import unittest
from signal_engine_v5 import ema, rsi, atr, pivots, structure

def make_candles(n=240):
    rows=[]
    price=100.0
    for i in range(n):
        # deterministic smooth rising wave with alternating local swings
        price += 0.08 + (0.35 if i % 9 == 0 else -0.12 if i % 7 == 0 else 0)
        rows.append({
            "time": i*900000, "open": price-0.1,
            "high": price+0.5+(0.1 if i%5==0 else 0),
            "low": price-0.5-(0.1 if i%6==0 else 0),
            "close": price, "volume": 1000+(100 if i%4==0 else 0)
        })
    return rows

class EngineTests(unittest.TestCase):
    def test_ema_returns_number(self):
        self.assertIsInstance(ema([float(i) for i in range(1,60)],20), float)

    def test_rsi_range(self):
        value=rsi([100+i for i in range(40)])
        self.assertGreaterEqual(value,0)
        self.assertLessEqual(value,100)

    def test_atr_positive(self):
        self.assertGreater(atr(make_candles()),0)

    def test_pivots_return_lists(self):
        highs,lows=pivots(make_candles())
        self.assertIsInstance(highs,list)
        self.assertIsInstance(lows,list)

    def test_structure_is_known_value(self):
        trend, high, low=structure(make_candles())
        self.assertIn(trend,("BULLISH","BEARISH","NEUTRAL"))

if __name__ == "__main__":
    unittest.main()
