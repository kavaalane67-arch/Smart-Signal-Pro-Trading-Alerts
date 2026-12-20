"""Multi-timeframe price-action signal engine. Pure calculations; no exchange I/O."""
from __future__ import annotations
import math

def ema(values, period):
    if len(values) < period:
        return None
    v = sum(values[:period]) / period
    alpha = 2.0 / (period + 1)
    for x in values[period:]:
        v = alpha * x + (1 - alpha) * v
    return v

def rsi(values, period=14):
    if len(values) <= period:
        return None
    changes = [values[i] - values[i-1] for i in range(1, len(values))]
    gains = [max(x, 0) for x in changes]
    losses = [max(-x, 0) for x in changes]
    ag = sum(gains[:period]) / period
    al = sum(losses[:period]) / period
    for g, l in zip(gains[period:], losses[period:]):
        ag = (ag * (period-1) + g) / period
        al = (al * (period-1) + l) / period
    if al == 0:
        return 100.0
    return 100 - 100 / (1 + ag/al)

def _ema_series(values, period):
    if len(values) < period:
        return []
    result = [None] * (period - 1)
    current = sum(values[:period]) / period
    result.append(current)
    alpha = 2.0 / (period + 1)
    for value in values[period:]:
        current = value * alpha + current * (1 - alpha)
        result.append(current)
    return result


def macd_histogram(candles):
    """Return the latest MACD histogram from candle closes."""
    closes = [float(c["close"]) for c in candles]
    if len(closes) < 40:
        return None
    fast = _ema_series(closes, 12)
    slow = _ema_series(closes, 26)
    macd = [
        (a - b) if a is not None and b is not None else None
        for a, b in zip(fast, slow)
    ]
    valid = [x for x in macd if x is not None]
    signal = _ema_series(valid, 9)
    if not signal or signal[-1] is None:
        return None
    return valid[-1] - signal[-1]


def cci(candles, period=20):
    """Commodity Channel Index using typical price."""
    if len(candles) < period:
        return None
    typical = [
        (float(x["high"]) + float(x["low"]) + float(x["close"])) / 3
        for x in candles[-period:]
    ]
    mean = sum(typical) / period
    deviation = sum(abs(x - mean) for x in typical) / period
    if deviation == 0:
        return 0.0
    return (typical[-1] - mean) / (0.015 * deviation)


def atr(candles, period=14):
    tr = []
    for i in range(1, len(candles)):
        c, p = candles[i], candles[i-1]
        tr.append(max(c["high"]-c["low"], abs(c["high"]-p["close"]), abs(c["low"]-p["close"])))
    if len(tr) < period:
        return None
    value = sum(tr[:period])/period
    for x in tr[period:]:
        value = (value*(period-1)+x)/period
    return value

def pivots(candles, left=3, right=3):
    hi, lo = [], []
    for i in range(left, len(candles)-right):
        h = [x["high"] for x in candles[i-left:i+right+1]]
        l = [x["low"] for x in candles[i-left:i+right+1]]
        if candles[i]["high"] == max(h) and h.count(max(h)) == 1:
            hi.append((i, candles[i]["high"]))
        if candles[i]["low"] == min(l) and l.count(min(l)) == 1:
            lo.append((i, candles[i]["low"]))
    return hi, lo

def structure(candles):
    highs, lows = pivots(candles, 5, 5)
    if len(highs) < 2 or len(lows) < 2:
        return "NEUTRAL", None, None
    h1, h2 = highs[-2][1], highs[-1][1]
    l1, l2 = lows[-2][1], lows[-1][1]
    if h2 > h1 and l2 > l1:
        return "BULLISH", h2, l2
    if h2 < h1 and l2 < l1:
        return "BEARISH", h2, l2
    return "NEUTRAL", h2, l2

def _nearest(levels, price, direction):
    vals = sorted(set(float(x) for x in levels if x > 0))
    if direction == "above":
        return [x for x in vals if x > price * 1.001]
    return [x for x in vals if x < price * 0.999][::-1]

def _htf_levels(context):
    supports, resistances, trends = [], [], []
    for tf, candles in context.items():
        trend, _, _ = structure(candles)
        trends.append(trend)
        hs, ls = pivots(candles, 4, 4)
        resistances.extend(v for _, v in hs[-12:])
        supports.extend(v for _, v in ls[-12:])
    return supports, resistances, trends

MIN_SCORE = 70
# Reject distant/unreliable structural levels instead of inventing targets.
MAX_TARGET_DISTANCE_PCT = 0.08
MIN_TARGET_GAP_PCT = 0.0015


def select_structural_targets(levels, entry, risk, direction, nearest_obstacle=None):
    """
    Select four ordered targets.
    TP1 must not jump over the nearest opposing obstacle.
    Later targets may use subsequent structural levels or risk multiples.
    """
    if entry <= 0 or risk <= 0:
        return []

    direction = str(direction).upper()
    if direction not in ("LONG", "SHORT"):
        return []

    obstacle = None
    if nearest_obstacle is not None:
        try:
            obstacle = float(nearest_obstacle)
        except (TypeError, ValueError):
            return []
        if not math.isfinite(obstacle) or obstacle <= 0:
            return []
        if direction == "LONG" and obstacle <= entry:
            return []
        if direction == "SHORT" and obstacle >= entry:
            return []

    clean_levels = set()
    for value in levels:
        try:
            x = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(x) and x > 0:
            clean_levels.add(x)

    def valid(x):
        distance = x - entry if direction == "LONG" else entry - x
        if distance < risk * 0.8:
            return False
        if distance / entry > MAX_TARGET_DISTANCE_PCT:
            return False
        if direction == "LONG" and x <= entry:
            return False
        if direction == "SHORT" and x >= entry:
            return False
        return True

    # Include real HTF pivots and risk-based fallback levels.
    candidates = [x for x in clean_levels if valid(x)]

    for multiple in (1.0, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0):
        x = entry + risk * multiple if direction == "LONG" else entry - risk * multiple
        if valid(x):
            candidates.append(x)

    # Nearest targets first; preserve correct directional ordering.
    candidates = sorted(
        set(candidates),
        reverse=(direction == "SHORT")
    )

    selected = []
    for x in candidates:
        if selected and abs(x - selected[-1]) / entry < MIN_TARGET_GAP_PCT:
            continue
        selected.append(x)
        if len(selected) == 4:
            break

    if len(selected) < 4:
        return []

    # TP1 must be at or before the nearest opposing obstacle.
    if obstacle is not None:
        first = selected[0]
        if direction == "LONG" and first > obstacle:
            return []
        if direction == "SHORT" and first < obstacle:
            return []

    return selected

def validate_live_price(signal, live_price):
    """Final pre-alert gate: live price must still be inside the planned entry zone."""
    try:
        price = float(live_price)
        entry = float(signal["entry"])
        entry2 = float(signal["entry2"])
        stop = float(signal["stop"])
    except (KeyError, TypeError, ValueError):
        return False, "داده قیمت یا محدوده ورود نامعتبر است"
    if not all(math.isfinite(x) and x > 0 for x in (price, entry, entry2, stop)):
        return False, "قیمت زنده یا سطوح سیگنال نامعتبر است"

    direction = str(signal.get("direction", "")).upper()
    if direction == "LONG":
        if not stop < entry2 <= entry:
            return False, "ترتیب ورود و حد ضرر خرید نامعتبر است"
        if price <= stop:
            return False, "قیمت زنده به حد ضرر خرید رسیده یا از آن عبور کرده است"
        if price < entry2 or price > entry:
            return False, "قیمت زنده خارج از محدوده ورود خرید است؛ از تعقیب قیمت جلوگیری شد"
        return True, "قیمت زنده داخل محدوده ورود خرید و بالاتر از حد ضرر است"

    if direction == "SHORT":
        if not entry <= entry2 < stop:
            return False, "ترتیب ورود و حد ضرر فروش نامعتبر است"
        if price >= stop:
            return False, "قیمت زنده به حد ضرر فروش رسیده یا از آن عبور کرده است"
        if price < entry or price > entry2:
            return False, "قیمت زنده خارج از محدوده ورود فروش است؛ از تعقیب قیمت جلوگیری شد"
        return True, "قیمت زنده داخل محدوده ورود فروش و پایین‌تر از حد ضرر است"

    return False, "جهت سیگنال نامعتبر است"

def analyze_candidate(c15, c5, context, peer_confirmations=0, peer_total=0, market_type="FUTURES", diagnostics=None):
    """Returns a fully explained signal dict or None. Requires closed candles."""
    def record(reason):
        if diagnostics is not None:
            diagnostics[reason] = diagnostics.get(reason, 0) + 1

    if min(len(c15), len(c5)) < 110 or not context:
        record("insufficient candles or context")
        return None
    price = c15[-1]["close"]
    a15, a5 = atr(c15), atr(c5)
    if not a15 or not a5 or price <= 0:
        record("invalid ATR or price")
        return None

    c15close = [c["close"] for c in c15]
    c5close = [c["close"] for c in c5]
    e20_15, e50_15 = ema(c15close,20), ema(c15close,50)
    e20_5, e50_5 = ema(c5close,20), ema(c5close,50)
    r15, r5 = rsi(c15close), rsi(c5close)
    if None in (e20_15,e50_15,e20_5,e50_5,r15,r5):
        record("indicators unavailable")
        return None

    trend15, last_high, last_low = structure(c15)
    supports, resistances, htf_trends = _htf_levels(context)
    # Use only the nearest structural zones around current price.
    support_candidates = _nearest(supports + [x[1] for x in pivots(c5)[1]], price, "below")
    resistance_candidates = _nearest(resistances + [x[1] for x in pivots(c5)[0]], price, "above")
    nearest_support = support_candidates[0] if support_candidates else None
    nearest_resistance = resistance_candidates[0] if resistance_candidates else None

    vol_avg = sum(c["volume"] for c in c15[-21:-1]) / 20
    vol_ratio = c15[-1]["volume"] / vol_avg if vol_avg > 0 else 0
    macd_hist = macd_histogram(c15)
    cci_value = cci(c15)
    volume_anomaly = vol_ratio >= 2.0
    candle5 = c5[-1]
    body5 = abs(candle5["close"] - candle5["open"])
    bullish5 = candle5["close"] > candle5["open"] and body5 >= 0.15*a5 and candle5["close"] > e20_5
    bearish5 = candle5["close"] < candle5["open"] and body5 >= 0.15*a5 and candle5["close"] < e20_5

    # Entry must be near a real lower-timeframe swing zone, not in the middle of a range.
    long_zone_ok = nearest_support is not None and 0 <= (price-nearest_support) <= 1.25*a5
    short_zone_ok = nearest_resistance is not None and 0 <= (nearest_resistance-price) <= 1.25*a5

    # Higher timeframe directional alignment. Neutral context is not treated as confirmation.
    bullish_htf = sum(t == "BULLISH" for t in htf_trends)
    bearish_htf = sum(t == "BEARISH" for t in htf_trends)
    peer_ratio = (peer_confirmations / peer_total) if peer_total else 0.0

    candidates = []
    directions = ("LONG",) if str(market_type).upper() == "SPOT" else ("LONG", "SHORT")
    for direction in directions:
        # Require at least two aligned higher timeframes.
        if direction == "LONG" and bullish_htf < 2:
            record("insufficient bullish higher-timeframe alignment")
            continue
        if direction == "SHORT" and bearish_htf < 2:
            record("insufficient bearish higher-timeframe alignment")
            continue
        score, reasons = 0, []
        if direction == "LONG":
            if macd_hist is not None and macd_hist > 0:
                score += 4
                reasons.append("هیستوگرام MACD مثبت")
            if cci_value is not None and cci_value > 0:
                score += 4
                reasons.append("CCI به نفع خریداران")
        else:
            if macd_hist is not None and macd_hist < 0:
                score += 4
                reasons.append("هیستوگرام MACD منفی")
            if cci_value is not None and cci_value < 0:
                score += 4
                reasons.append("CCI به نفع فروشندگان")
        if volume_anomaly:
            reasons.append(f"هشدار جهش غیرعادی حجم: {vol_ratio:.2f}x")
        if direction == "LONG":
            if e20_15 > e50_15 and price > e20_15:
                score += 15; reasons.append("ساختار EMA در 15M صعودی")
            if trend15 == "BULLISH":
                score += 15; reasons.append("ساختار سقف و کف صعودی در 15M")
            if bullish_htf:
                score += min(15, 5*bullish_htf); reasons.append(f"هم‌جهتی {bullish_htf} تایم‌فریم بالاتر")
            if long_zone_ok:
                score += 15; reasons.append("ورود نزدیک حمایت/تقاضای تایم پایین")
            if bullish5:
                score += 15; reasons.append("کندل برگشتی و بازپس‌گیری EMA20 در 5M")
            if 48 <= r15 <= 68 and r5 < 72:
                score += 8; reasons.append("RSI بدون اشباع خرید شدید")
            if vol_ratio >= 1.2:
                score += 7; reasons.append(f"حجم نسبی {vol_ratio:.2f}x")
            if peer_total and peer_ratio >= 0.5:
                score += 10; reasons.append(f"تأیید قیمت از {peer_confirmations}/{peer_total} صرافی همتا")
            if not (e20_15 > e50_15 and long_zone_ok and bullish5):
                record("long entry conditions not met")
                continue
        else:
            if e20_15 < e50_15 and price < e20_15:
                score += 15; reasons.append("ساختار EMA در 15M نزولی")
            if trend15 == "BEARISH":
                score += 15; reasons.append("ساختار سقف و کف نزولی در 15M")
            if bearish_htf:
                score += min(15, 5*bearish_htf); reasons.append(f"هم‌جهتی {bearish_htf} تایم‌فریم بالاتر")
            if short_zone_ok:
                score += 15; reasons.append("ورود نزدیک مقاومت/عرضه تایم پایین")
            if bearish5:
                score += 15; reasons.append("کندل برگشتی و از دست‌رفتن EMA20 در 5M")
            if 32 <= r15 <= 52 and r5 > 28:
                score += 8; reasons.append("RSI بدون اشباع فروش شدید")
            if vol_ratio >= 1.2:
                score += 7; reasons.append(f"حجم نسبی {vol_ratio:.2f}x")
            if peer_total and peer_ratio >= 0.5:
                score += 10; reasons.append(f"تأیید قیمت از {peer_confirmations}/{peer_total} صرافی همتا")
            if not (e20_15 < e50_15 and short_zone_ok and bearish5):
                record("short entry conditions not met")
                continue

        if score < MIN_SCORE:
            record("score below minimum 70")
            continue

        entry = price
        if direction == "LONG":
            zone = nearest_support
            stop = min(zone - 0.25*a5, entry - 1.0*a5)
            risk = entry-stop
            entry2 = min(entry, max(zone + 0.10*a5, entry - 0.50*a5))
            # All four targets must be real 1H/4H/1D pivot resistances,
            # ordered, distinct, risk-adjusted, and no more than 8% away.
            targets = select_structural_targets(
                resistances, entry, risk, "LONG", nearest_obstacle=nearest_resistance
            )
            if len(targets) != 4 or nearest_resistance is None:
                record("long lacks four structural targets")
                continue
        else:
            zone = nearest_resistance
            stop = max(zone + 0.25*a5, entry + 1.0*a5)
            risk = stop-entry
            entry2 = max(entry, min(zone - 0.10*a5, entry + 0.50*a5))
            # All four targets must be real 1H/4H/1D pivot supports,
            # ordered, distinct, risk-adjusted, and no more than 8% away.
            targets = select_structural_targets(
                supports, entry, risk, "SHORT", nearest_obstacle=nearest_support
            )
            if len(targets) != 4 or nearest_support is None:
                record("short lacks four structural targets")
                continue

        if risk <= 0 or risk/entry > 0.04:
            record("risk invalid or above 4 percent")
            continue
        # Require targets to be ordered and avoid duplicate/near-identical levels.
        clean = []
        for target in targets:
            if not clean or abs(target-clean[-1])/entry > 0.002:
                clean.append(target)
        if len(clean) < 4:
            record("fewer than four distinct targets")
            continue

        candidates.append({
            "direction": direction, "score": min(100, score),
            "entry": entry, "entry2": entry2, "stop": stop, "targets": clean,
            "suggested_leverage": (
                max(1, min(5, int(0.02 / (risk / entry))))
                if str(market_type).upper() in ("FUTURES", "SWAP") else None
            ),
            "market_type": str(market_type).upper(),
            "support": nearest_support, "resistance": nearest_resistance,
            "rsi_15m": r15, "rsi_5m": r5, "volume_ratio": vol_ratio,
            "macd_histogram": macd_hist, "cci": cci_value,
            "volume_anomaly": volume_anomaly,
            "bullish_htf": bullish_htf, "bearish_htf": bearish_htf,
            "trend_15m": trend15, "htf_trends": htf_trends,
            "entry_time": c5[-1]["time"], "signal_time": c15[-1]["time"],
            "reasons": reasons, "peer_confirmations": peer_confirmations,
            "peer_total": peer_total,
        })
    return max(candidates, key=lambda x:x["score"]) if candidates else None
