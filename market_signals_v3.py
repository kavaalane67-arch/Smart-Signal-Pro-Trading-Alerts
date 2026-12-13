import os
import json
import time
from pathlib import Path

from scanner_v3 import get_markets, get_bitget_candles, TIMEFRAMES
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


def analyze(candles):
    if len(candles) < 205:
        return None

    closes = [c["close"] for c in candles]
    volumes = [c["volume"] for c in candles]
    price = closes[-1]

    e20 = ema(closes, 20)
    e50 = ema(closes, 50)
    e200 = ema(closes, 200)
    strength = rsi(closes)
    volatility = calculate_atr(candles)

    if not all(x is not None for x in (e20, e50, e200, strength, volatility)):
        return None
    if price <= 0 or volatility <= 0:
        return None

    avg_volume = sum(volumes[-21:-1]) / 20
    volume_ratio = volumes[-1] / avg_volume if avg_volume > 0 else 0

    macd_now = ema(closes, 12) - ema(closes, 26)
    macd_prev = ema(closes[:-1], 12) - ema(closes[:-1], 26)

    previous = candles[-21:-1]
    resistance = max(c["high"] for c in previous)
    support = min(c["low"] for c in previous)

    long_score = 0
    short_score = 0
    long_reasons = []
    short_reasons = []

    if price > e20:
        long_score += 10
        long_reasons.append("قیمت بالای EMA20")
    if e20 > e50:
        long_score += 15
        long_reasons.append("EMA20 بالای EMA50")
    if e50 > e200:
        long_score += 15
        long_reasons.append("روند میان‌مدت صعودی")
    if 50 <= strength <= 70:
        long_score += 15
        long_reasons.append(f"RSI مناسب: {strength:.1f}")
    if macd_now > macd_prev and macd_now > 0:
        long_score += 15
        long_reasons.append("شتاب MACD صعودی")
    if volume_ratio >= MIN_VOLUME_RATIO:
        long_score += 15
        long_reasons.append(f"حجم {volume_ratio:.2f} برابر میانگین")
    if price > resistance:
        long_score += 15
        long_reasons.append("شکست سقف ۲۰ کندل")

    if price < e20:
        short_score += 10
        short_reasons.append("قیمت زیر EMA20")
    if e20 < e50:
        short_score += 15
        short_reasons.append("EMA20 زیر EMA50")
    if e50 < e200:
        short_score += 15
        short_reasons.append("روند میان‌مدت نزولی")
    if 30 <= strength <= 50:
        short_score += 15
        short_reasons.append(f"RSI مناسب: {strength:.1f}")
    if macd_now < macd_prev and macd_now < 0:
        short_score += 15
        short_reasons.append("شتاب MACD نزولی")
    if volume_ratio >= MIN_VOLUME_RATIO:
        short_score += 15
        short_reasons.append(f"حجم {volume_ratio:.2f} برابر میانگین")
    if price < support:
        short_score += 15
        short_reasons.append("شکست کف ۲۰ کندل")

    direction = "LONG" if long_score >= short_score else "SHORT"
    score = max(long_score, short_score)
    reasons = long_reasons if direction == "LONG" else short_reasons

    if score < MIN_SCORE or volume_ratio < MIN_VOLUME_RATIO:
        return None

    entry = price
    if direction == "LONG":
        stop = min(
            entry - 1.5 * volatility,
            min(c["low"] for c in candles[-10:]) - 0.15 * volatility
        )
        risk = entry - stop
        if risk <= 0 or risk > 4 * volatility:
            stop = entry - 1.5 * volatility
            risk = entry - stop
        targets = [entry + risk * n for n in (1, 2, 3, 4)]
    else:
        stop = max(
            entry + 1.5 * volatility,
            max(c["high"] for c in candles[-10:]) + 0.15 * volatility
        )
        risk = stop - entry
        if risk <= 0 or risk > 4 * volatility:
            stop = entry + 1.5 * volatility
            risk = stop - entry
        targets = [entry - risk * n for n in (1, 2, 3, 4)]

    return {
        "direction": direction,
        "score": score,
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
    reasons = "\n".join("• " + x for x in result["reasons"])

    return (
        "🚨 SMART SIGNAL PRO V3\n\n"
        f"🏦 صرافی: Bitget\n"
        f"📊 بازار: {market}\n"
        f"🪙 نماد: {symbol}\n"
        f"⏱ تایم‌فریم: {timeframe}\n"
        f"📍 جهت: {direction_fa}\n"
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
    tasks = []
    for market_key, market_name in (("spot", "SPOT"), ("futures", "FUTURES")):
        coins = markets.get(market_key, [])
        symbols = sorted({
            c["symbol"] for c in coins
            if c.get("symbol", "").endswith("USDT")
            and c["symbol"] not in STABLES
            and float(c.get("turnover", 0)) >= MIN_TURNOVER
        })
        for symbol in symbols:
            for timeframe in TIMEFRAMES:
                tasks.append((symbol, market_name, timeframe))
    return tasks


def run_scan():
    started = time.monotonic()
    print("SMART SIGNAL PRO V3 - BITGET")
    print("Loading all eligible USDT markets...")

    markets = get_markets()
    tasks = build_tasks(markets)

    if not tasks:
        raise RuntimeError("No eligible Bitget USDT markets returned")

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
            candles = get_bitget_candles(symbol, timeframe, market)
            result = analyze(candles)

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
