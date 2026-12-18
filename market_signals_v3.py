import os
import json
import time
from pathlib import Path

from scanner_v3 import get_markets, get_bybit_candles, TIMEFRAMES
from telegram_alerts import send_message

STATE_DIR = Path("state")
CURSOR_FILE = STATE_DIR / "scan_cursor.json"
ALERT_FILE = STATE_DIR / "sent_alerts.json"

# هر اجرا حداکثر ۱۲ دقیقه و ۳۰ ثانیه برای دریافت و تحلیل داده وقت دارد.
SCAN_SECONDS = 750
MAX_ALERTS_PER_RUN = 12
MIN_SCORE = 70
MIN_VOLUME_RATIO = 1.15
MIN_TURNOVER = 2_000_000

STABLES = {
    "USDCUSDT", "BUSDUSDT", "FDUSDUSDT", "TUSDUSDT",
    "USDPUSDT", "DAIUSDT", "USDEUSDT", "USD1USDT",
    "EURUSDT", "USDSUSDT"
}


def read_json(path, default):
    try:
        return json.loads(path.read_text())
    except Exception:
        return default


def save_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False))
    temp.replace(path)


def ema(values, period):
    if len(values) < period:
        return None
    value = sum(values[:period]) / period
    alpha = 2 / (period + 1)
    for item in values[period:]:
        value = alpha * item + (1 - alpha) * value
    return value


def rsi(values, period=14):
    if len(values) <= period:
        return None
    changes = [values[i] - values[i - 1] for i in range(1, len(values))]
    gains = [max(x, 0) for x in changes]
    losses = [max(-x, 0) for x in changes]
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100 - 100 / (1 + rs)


def calculate_atr(candles, period=14):
    trs = []
    for i in range(1, len(candles)):
        c, p = candles[i], candles[i - 1]
        trs.append(max(
            c["high"] - c["low"],
            abs(c["high"] - p["close"]),
            abs(c["low"] - p["close"])
        ))
    if len(trs) < period:
        return None
    value = sum(trs[:period]) / period
    for tr in trs[period:]:
        value = (value * (period - 1) + tr) / period
    return value


def rsi_series(values, period=14):
    result = [None] * len(values)

    if len(values) <= period:
        return result

    changes = [values[i] - values[i - 1] for i in range(1, len(values))]
    gains = [max(x, 0) for x in changes]
    losses = [max(-x, 0) for x in changes]

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    def value():
        if avg_loss == 0:
            return 100.0
        rs = avg_gain / avg_loss
        return 100 - 100 / (1 + rs)

    result[period] = value()

    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
        result[i + 1] = value()

    return result


def confirmed_zigzag_pivots(candles, left=5, right=5):
    highs = [c["high"] for c in candles]
    lows = [c["low"] for c in candles]

    raw_pivots = []

    for i in range(left, len(candles) - right):
        high_window = highs[i-left:i+right+1]
        low_window = lows[i-left:i+right+1]

        if highs[i] == max(high_window) and high_window.count(highs[i]) == 1:
            raw_pivots.append((i, "HIGH", highs[i]))

        if lows[i] == min(low_window) and low_window.count(lows[i]) == 1:
            raw_pivots.append((i, "LOW", lows[i]))

    raw_pivots.sort(key=lambda x: x[0])

    cleaned = []

    for pivot in raw_pivots:
        if not cleaned:
            cleaned.append(pivot)
            continue

        previous = cleaned[-1]

        if pivot[1] == previous[1]:
            if pivot[1] == "HIGH" and pivot[2] > previous[2]:
                cleaned[-1] = pivot
            elif pivot[1] == "LOW" and pivot[2] < previous[2]:
                cleaned[-1] = pivot
        else:
            cleaned.append(pivot)

    pivot_highs = [i for i, kind, value in cleaned if kind == "HIGH"]
    pivot_lows = [i for i, kind, value in cleaned if kind == "LOW"]

    return pivot_highs, pivot_lows

def detect_market_structure(candles):
    highs, lows = confirmed_zigzag_pivots(candles)

    if len(highs) < 2 or len(lows) < 2:
        return {
            "trend": "NEUTRAL",
            "event": "NONE",
            "last_high": None,
            "last_low": None
        }

    h1 = candles[highs[-2]]["high"]
    h2 = candles[highs[-1]]["high"]
    l1 = candles[lows[-2]]["low"]
    l2 = candles[lows[-1]]["low"]

    price = candles[-1]["close"]

    bullish_structure = h2 > h1 and l2 > l1
    bearish_structure = h2 < h1 and l2 < l1

    event = "NONE"
    trend = "NEUTRAL"

    if bullish_structure:
        trend = "BULLISH"
        if price > h2:
            event = "BOS_BULLISH"
        elif price < l2:
            event = "CHOCH_BEARISH"

    elif bearish_structure:
        trend = "BEARISH"
        if price < l2:
            event = "BOS_BEARISH"
        elif price > h2:
            event = "CHOCH_BULLISH"

    return {
        "trend": trend,
        "event": event,
        "last_high": h2,
        "last_low": l2
    }


def detect_rsi_divergence(candles, atr):
    closes = [c["close"] for c in candles]
    rsi_values = rsi_series(closes)

    pivot_highs, pivot_lows = confirmed_zigzag_pivots(candles)

    recent_lows = [
        i for i in pivot_lows
        if i >= len(candles) - 80
    ]
    recent_highs = [
        i for i in pivot_highs
        if i >= len(candles) - 80
    ]

    bullish = False
    bearish = False

    # بررسی سه جفت آخر پیوت کف برای واگرایی مثبت
    for a, b in zip(recent_lows[-4:-1], recent_lows[-3:]):
        r1, r2 = rsi_values[a], rsi_values[b]

        if (
            r1 is not None and r2 is not None
            and b - a >= 5
            and candles[b]["low"] < candles[a]["low"] - 0.25 * atr
            and r2 > r1 + 3
        ):
            bullish = True
            break

    # بررسی سه جفت آخر پیوت سقف برای واگرایی منفی
    for a, b in zip(recent_highs[-4:-1], recent_highs[-3:]):
        r1, r2 = rsi_values[a], rsi_values[b]

        if (
            r1 is not None and r2 is not None
            and b - a >= 5
            and candles[b]["high"] > candles[a]["high"] + 0.25 * atr
            and r2 < r1 - 3
        ):
            bearish = True
            break

    return bullish, bearish

def analyze(candles, market="FUTURES"):
    if len(candles) < 205:
        return None

    market = str(market).upper()
    closes = [c["close"] for c in candles]
    volumes = [c["volume"] for c in candles]
    price = closes[-1]

    e20 = ema(closes, 20)
    e50 = ema(closes, 50)
    e200 = ema(closes, 200)
    strength = rsi(closes)
    volatility = calculate_atr(candles)

    if not all(x is not None for x in
               (e20, e50, e200, strength, volatility)):
        return None

    if price <= 0 or volatility <= 0:
        return None

    avg_volume = sum(volumes[-21:-1]) / 20
    volume_ratio = (
        volumes[-1] / avg_volume if avg_volume > 0 else 0
    )

    macd_now = ema(closes, 12) - ema(closes, 26)
    macd_prev = ema(closes[:-1], 12) - ema(closes[:-1], 26)

    bullish_div, bearish_div = detect_rsi_divergence(
        candles, volatility
    )

    structure = detect_market_structure(candles)
    event = structure["event"]

    bullish_bos = event == "BOS_BULLISH"
    bearish_bos = event == "BOS_BEARISH"
    bullish_choch = event == "CHOCH_BULLISH"
    bearish_choch = event == "CHOCH_BEARISH"

    candle = candles[-1]
    body = abs(candle["close"] - candle["open"])

    bullish_candle = (
        candle["close"] > candle["open"]
        and body >= 0.25 * volatility
    )
    bearish_candle = (
        candle["close"] < candle["open"]
        and body >= 0.25 * volatility
    )

    long_trend = 0
    short_trend = 0
    long_reversal = 0
    short_reversal = 0

    long_trend_reasons = []
    short_trend_reasons = []
    long_reversal_reasons = []
    short_reversal_reasons = []

    # ادامه روند صعودی
    if price > e20:
        long_trend += 10
        long_trend_reasons.append("قیمت بالای EMA20")

    if e20 > e50:
        long_trend += 15
        long_trend_reasons.append("EMA20 بالای EMA50")

    if e50 > e200:
        long_trend += 15
        long_trend_reasons.append("روند میان‌مدت صعودی")

    if 50 <= strength <= 70:
        long_trend += 10
        long_trend_reasons.append(
            f"RSI مناسب صعود: {strength:.1f}"
        )

    if macd_now > macd_prev and macd_now > 0:
        long_trend += 15
        long_trend_reasons.append("شتاب MACD صعودی")

    if bullish_bos:
        long_trend += 15
        long_trend_reasons.append("BOS صعودی")

    if volume_ratio >= MIN_VOLUME_RATIO:
        long_trend += 10
        long_trend_reasons.append(
            f"حجم {volume_ratio:.2f} برابر میانگین"
        )

    # ادامه روند نزولی
    if price < e20:
        short_trend += 10
        short_trend_reasons.append("قیمت زیر EMA20")

    if e20 < e50:
        short_trend += 15
        short_trend_reasons.append("EMA20 زیر EMA50")

    if e50 < e200:
        short_trend += 15
        short_trend_reasons.append("روند میان‌مدت نزولی")

    if 30 <= strength <= 50:
        short_trend += 10
        short_trend_reasons.append(
            f"RSI مناسب نزول: {strength:.1f}"
        )

    if macd_now < macd_prev and macd_now < 0:
        short_trend += 15
        short_trend_reasons.append("شتاب MACD نزولی")

    if bearish_bos:
        short_trend += 15
        short_trend_reasons.append("BOS نزولی")

    if volume_ratio >= MIN_VOLUME_RATIO:
        short_trend += 10
        short_trend_reasons.append(
            f"حجم {volume_ratio:.2f} برابر میانگین"
        )

    # برگشت صعودی
    if bullish_div:
        long_reversal += 25
        long_reversal_reasons.append("واگرایی مثبت RSI و ZigZag")

    if price > e20:
        long_reversal += 15
        long_reversal_reasons.append("بازپس‌گیری EMA20")

    if strength >= 50:
        long_reversal += 10
        long_reversal_reasons.append("RSI بالای ۵۰")

    if macd_now > macd_prev:
        long_reversal += 15
        long_reversal_reasons.append("بهبود مومنتوم MACD")

    if bullish_candle:
        long_reversal += 15
        long_reversal_reasons.append("کندل تأییدی صعودی")

    if volume_ratio >= MIN_VOLUME_RATIO:
        long_reversal += 10
        long_reversal_reasons.append("افزایش حجم")

    if bullish_choch:
        long_reversal += 10
        long_reversal_reasons.append("CHoCH صعودی")

    # برگشت نزولی
    if bearish_div:
        short_reversal += 25
        short_reversal_reasons.append("واگرایی منفی RSI و ZigZag")

    if price < e20:
        short_reversal += 15
        short_reversal_reasons.append("از دست رفتن EMA20")

    if strength <= 50:
        short_reversal += 10
        short_reversal_reasons.append("RSI زیر ۵۰")

    if macd_now < macd_prev:
        short_reversal += 15
        short_reversal_reasons.append("ضعف مومنتوم MACD")

    if bearish_candle:
        short_reversal += 15
        short_reversal_reasons.append("کندل تأییدی نزولی")

    if volume_ratio >= MIN_VOLUME_RATIO:
        short_reversal += 10
        short_reversal_reasons.append("افزایش حجم")

    if bearish_choch:
        short_reversal += 10
        short_reversal_reasons.append("CHoCH نزولی")

    candidates = [
        ("LONG", "TREND", long_trend, long_trend_reasons),
        ("SHORT", "TREND", short_trend, short_trend_reasons),
        ("LONG", "REVERSAL", long_reversal, long_reversal_reasons),
        ("SHORT", "REVERSAL", short_reversal, short_reversal_reasons),
    ]

    if market == "SPOT":
        candidates = [
            item for item in candidates if item[0] == "LONG"
        ]

    valid = []

    for direction, setup, score, reasons in candidates:
        threshold = 60 if setup == "REVERSAL" else 65

        if score < threshold:
            continue

        if setup == "REVERSAL":
            is_long = direction == "LONG"

            divergence = bullish_div if is_long else bearish_div
            candle_ok = bullish_candle if is_long else bearish_candle
            choch = bullish_choch if is_long else bearish_choch
            macd_ok = (
                macd_now > macd_prev if is_long
                else macd_now < macd_prev
            )

            confirmations = sum([
                divergence,
                candle_ok,
                choch,
                macd_ok
            ])

            structural_confirmation = divergence or choch

            if not structural_confirmation:
                continue

            if confirmations < 2:
                continue

        valid.append((direction, setup, score, reasons))

    if not valid:
        return None

    direction, setup, score, reasons = max(
        valid, key=lambda x: x[2]
    )

    entry = price

    if direction == "LONG":
        stop = min(
            entry - 1.5 * volatility,
            min(c["low"] for c in candles[-10:])
            - 0.15 * volatility
        )

        risk = entry - stop

        if risk <= 0 or risk > 2.5 * volatility:
            return None

        targets = [
            entry + risk * n for n in (1, 2, 3, 4)
        ]

    else:
        stop = max(
            entry + 1.5 * volatility,
            max(c["high"] for c in candles[-10:])
            + 0.15 * volatility
        )

        risk = stop - entry

        if risk <= 0 or risk > 2.5 * volatility:
            return None

        targets = [
            entry - risk * n for n in (1, 2, 3, 4)
        ]

    return {
        "direction": direction,
        "setup": setup,
        "score": min(100, score),
        "entry": entry,
        "stop": stop,
        "targets": targets,
        "rsi": strength,
        "volume": volume_ratio,
        "reasons": reasons,
        "candle_time": candles[-1]["time"]
    }


def format_signal(symbol, market, timeframe, result):
    targets = result["targets"]
    direction_fa = "خرید / LONG" if result["direction"] == "LONG" else "فروش / SHORT"
    setup_fa = "برگشت روند / REVERSAL" if result.get("setup") == "REVERSAL" else "ادامه روند / TREND"
    reasons = "\n".join("• " + x for x in result["reasons"])

    return (
        "🚨 SMART SIGNAL PRO V3\n\n"
        f"📡 منبع داده و تحلیل: Bybit\n"
        f"📊 بازار: {market}\n"
        f"🪙 نماد: {symbol}\n"
        f"⏱ تایم‌فریم: {timeframe}\n"
        f"📍 جهت: {direction_fa}\n"
        f"🧭 نوع تحلیل: {setup_fa}\n"
        f"⭐ امتیاز: {result['score']}/100\n\n"
        f"🎯 ورود: {result['entry']:.8g}\n"
        f"🛑 حد ضرر: {result['stop']:.8g}\n"
        f"هدف ۱: {targets[0]:.8g}\n"
        f"هدف ۲: {targets[1]:.8g}\n"
        f"هدف ۳: {targets[2]:.8g}\n"
        f"هدف ۴: {targets[3]:.8g}\n\n"
        f"RSI: {result['rsi']:.1f}\n"
        f"حجم نسبی: {result['volume']:.2f}x\n\n"
        f"دلایل:\n{reasons}\n\n"
        "⚠️ هشدار خودکار تکنیکال؛ تضمین سود نیست."
    )


def build_tasks(markets):
    futures_tasks = []
    spot_tasks = []

    for market_key, market_name, target in (
        ("futures", "FUTURES", futures_tasks),
        ("spot", "SPOT", spot_tasks)
    ):
        coins = markets.get(market_key, [])

        symbols = sorted({
            c["symbol"] for c in coins
            if c.get("symbol", "").endswith("USDT")
            and c["symbol"] not in STABLES
            and float(c.get("turnover", 0)) >= MIN_TURNOVER
        })

        for symbol in symbols:
            for timeframe in TIMEFRAMES:
                target.append((symbol, market_name, timeframe))

    # اولویت فیوچرز: سه وظیفه فیوچرز در برابر یک وظیفه اسپات
    tasks = []
    fi = si = 0

    while fi < len(futures_tasks) or si < len(spot_tasks):
        for _ in range(3):
            if fi < len(futures_tasks):
                tasks.append(futures_tasks[fi])
                fi += 1

        if si < len(spot_tasks):
            tasks.append(spot_tasks[si])
            si += 1

    print(
        f"Task priority: FUTURES={len(futures_tasks)} "
        f"SPOT={len(spot_tasks)}"
    )

    return tasks


def run_scan():
    started = time.monotonic()
    print("SMART SIGNAL PRO V3 - BYBIT")
    print("Loading all eligible USDT markets...")

    markets = get_markets()
    tasks = build_tasks(markets)

    if not tasks:
        raise RuntimeError("No eligible Bybit USDT markets returned")

    cursor_data = read_json(CURSOR_FILE, {"cursor": 0})
    cursor = int(cursor_data.get("cursor", 0)) % len(tasks)
    sent_alerts = read_json(ALERT_FILE, {})

    print("Eligible scan tasks:", len(tasks))
    print("Starting task:", cursor + 1)

    scanned = 0
    errors = 0
    sent = 0
    alerts = []

    while scanned < len(tasks):
        if time.monotonic() - started >= SCAN_SECONDS:
            break

        symbol, market, timeframe = tasks[cursor]

        try:
            candles = get_bybit_candles(symbol, timeframe, market)
            result = analyze(candles, market)

            if result:
                key = f"{market}:{symbol}:{timeframe}"
                fingerprint = f"{result['candle_time']}:{result['direction']}"

                if sent_alerts.get(key) != fingerprint:
                    alerts.append((key, fingerprint, format_signal(
                        symbol, market, timeframe, result
                    )))
        except Exception as error:
            errors += 1
            print(
                "DATA ERROR:",
                market, symbol, timeframe,
                str(error)[:140]
            )

        scanned += 1
        cursor = (cursor + 1) % len(tasks)

        if scanned % 25 == 0:
            elapsed = int(time.monotonic() - started)
            print(
                f"Progress: {scanned} tasks | "
                f"alerts found: {len(alerts)} | "
                f"errors: {errors} | elapsed: {elapsed}s"
            )

    # ابتدا وضعیت چرخه ذخیره می‌شود تا اجرای بعدی از همین نقطه ادامه دهد.
    save_json(CURSOR_FILE, {"cursor": cursor, "updated": int(time.time())})

    for key, fingerprint, message in alerts[:MAX_ALERTS_PER_RUN]:
        try:
            send_message(message)
            sent_alerts[key] = fingerprint
            sent += 1
            print("TELEGRAM SENT:", key)
            time.sleep(0.4)
        except Exception as error:
            print("TELEGRAM ERROR:", key, str(error)[:150])

    # نگهداری محدود سوابق هشدار برای جلوگیری از بزرگ‌شدن فایل وضعیت
    if len(sent_alerts) > 5000:
        sent_alerts = dict(list(sent_alerts.items())[-4000:])

    save_json(ALERT_FILE, sent_alerts)

    elapsed = int(time.monotonic() - started)
    print("\n===== SCAN SUMMARY =====")
    print("Tasks scanned:", scanned)
    print("Tasks total:", len(tasks))
    print("Data errors:", errors)
    print("New alerts found:", len(alerts))
    print("Telegram messages sent:", sent)
    print("Next cursor:", cursor)
    print("Elapsed seconds:", elapsed)


if __name__ == "__main__":
    run_scan()
