import unittest
from signal_engine_v5 import ema, rsi, atr, pivots, structure, select_structural_targets, validate_live_price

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


    def test_targets_reject_extreme_outlier(self):
        # A 47% distant target must never be accepted as part of the target ladder.
        targets = select_structural_targets(
            [100.5, 101.5, 102.5, 103.5, 147.6],
            entry=100.0, risk=0.4, direction="LONG"
        )
        self.assertEqual(len(targets), 4)
        self.assertNotIn(147.6, targets)

    def test_targets_are_ordered_and_within_eight_percent(self):
        targets = select_structural_targets(
            [100.5, 101.2, 102.0, 103.0, 110.0],
            entry=100.0, risk=0.4, direction="LONG"
        )
        self.assertEqual(len(targets), 4)
        self.assertEqual(targets, sorted(targets))
        self.assertTrue(all((x-100.0)/100.0 <= 0.08 for x in targets))

    def test_short_targets_are_descending(self):
        targets = select_structural_targets(
            [96.5, 97.5, 98.5, 99.5],
            entry=100.0, risk=0.4, direction="SHORT"
        )
        self.assertEqual(len(targets), 4)
        self.assertEqual(targets, sorted(targets, reverse=True))

    def test_live_long_rejects_price_below_stop(self):
        signal = {"direction":"LONG", "entry":66.48, "entry2":66.40, "stop":66.31}
        ok, reason = validate_live_price(signal, 65.78)
        self.assertFalse(ok)
        self.assertIn("حد ضرر", reason)

    def test_live_long_accepts_price_inside_entry_zone(self):
        signal = {"direction":"LONG", "entry":100.0, "entry2":99.5, "stop":99.0}
        self.assertTrue(validate_live_price(signal, 99.8)[0])

    def test_live_long_rejects_chasing_above_entry(self):
        signal = {"direction":"LONG", "entry":100.0, "entry2":99.5, "stop":99.0}
        self.assertFalse(validate_live_price(signal, 100.2)[0])

    def test_live_short_rejects_price_above_stop(self):
        signal = {"direction":"SHORT", "entry":100.0, "entry2":100.5, "stop":101.0}
        ok, reason = validate_live_price(signal, 101.2)
        self.assertFalse(ok)
        self.assertIn("حد ضرر", reason)

    def test_live_short_accepts_price_inside_entry_zone(self):
        signal = {"direction":"SHORT", "entry":100.0, "entry2":100.5, "stop":101.0}
        self.assertTrue(validate_live_price(signal, 100.3)[0])

    def test_live_price_rejects_outside_entry_zone(self):
        signal = {"direction":"SHORT", "entry":100.0, "entry2":100.5, "stop":101.0}
        self.assertFalse(validate_live_price(signal, 99.8)[0])

    def test_structure_is_known_value(self):
        trend, high, low=structure(make_candles())
        self.assertIn(trend,("BULLISH","BEARISH","NEUTRAL"))

if __name__ == "__main__":
    unittest.main()
