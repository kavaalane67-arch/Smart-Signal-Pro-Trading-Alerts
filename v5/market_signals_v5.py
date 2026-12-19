import json, os, time
from pathlib import Path
from collections import defaultdict
from scanner_v5 import (
    create_exchange_pool, create_spot_exchange_pool, fetch_candles,
    TIMEFRAME_CANDIDATE, TIMEFRAME_ENTRY, TIMEFRAME_CONTEXT
)
from signal_engine_v5 import analyze_candidate
from telegram_alerts_v5 import send_message

STATE = Path("state_v5")
CURSOR = STATE / "cursor.json"
SENT = STATE / "sent.json"
SCAN_BUDGET_SECONDS = 690
MAX_MESSAGES_PER_RUN = 6
MAX_PEER_CHECKS = 2

def read_json(path, default):
    try:
        return json.loads(path.read_text())
    except Exception:
        return default

def save_json(path, data):
    STATE.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False))
    tmp.replace(path)

def format_alert(exchange_name, symbol, item_market, result):
    d = result["direction"]
    direction = "خرید / LONG" if d == "LONG" else "فروش / SHORT"
    targets = result["targets"]
    target_text = "\n".join(f"🎯 TP{i}: {v:.10g}" for i, v in enumerate(targets, 1))
    reasons = "\n".join("• " + x for x in result["reasons"])
    return (
        "🚨 SMART SIGNAL PRO V5\n\n"
        f"🏦 منبع اصلی: {exchange_name}\n"
        f"🪙 نماد: {symbol}\n"
        f"📊 بازار: {'USDT-M FUTURES' if item_market == 'FUTURES' else 'SPOT'}\n"
        f"🧭 جهت: {direction}\n"
        f"⭐ امتیاز: {result['score']}/100\n\n"
        f"⏱ تشخیص: 15M | تأیید ورود: 5M\n"
        f"📍 ورود 1: {result['entry']:.10g}\n"
        f"📍 ورود 2: {result['entry2']:.10g}\n"
        f"🛑 حد ضرر: {result['stop']:.10g}\n"
        f"⚖️ اهرم پیشنهادی اولیه: حداکثر {result['suggested_leverage']}x (با توجه به فاصله حدضرر)\n"
        f"{target_text}\n\n"
        f"حمایت نزدیک: {result['support']:.10g}\n"
        f"مقاومت نزدیک: {result['resistance']:.10g}\n"
        f"RSI 15M: {result['rsi_15m']:.1f} | RSI 5M: {result['rsi_5m']:.1f}\n"
        f"حجم نسبی 15M: {result['volume_ratio']:.2f}x\n"
        f"تأیید همتا: {result['peer_confirmations']}/{result['peer_total']}\n\n"
        f"دلایل:\n{reasons}\n\n"
        "⚠️ قیمت ورود، حدضرر و اهداف بر اساس آخرین کندل بسته‌شده‌اند؛ قبل از سفارش قیمت زنده را کنترل کن. "
        "این پیام توصیه یا تضمین سود نیست."
    )

def main():
    started = time.monotonic()
    print("SMART SIGNAL PRO V5 - multi-exchange public data")
    try:
        futures_pool, futures_universe, futures_errors = create_exchange_pool()
    except Exception as exc:
        print("FUTURES POOL UNAVAILABLE:", str(exc)[:180])
        futures_pool, futures_universe, futures_errors = {}, [], [str(exc)]
    spot_pool, spot_universe, spot_errors = create_spot_exchange_pool()
    pool = {("FUTURES", k): v for k, v in futures_pool.items()}
    pool.update({("SPOT", k): v for k, v in spot_pool.items()})
    universe = futures_universe + spot_universe
    exchange_errors = futures_errors + spot_errors
    # Keep top liquid markets from each exchange, then rotate through the full list.
    tasks = universe
    if not tasks:
        raise RuntimeError("No eligible SPOT or FUTURES markets available")
    cursor_data = read_json(CURSOR, {"cursor": 0})
    cursor = int(cursor_data.get("cursor", 0)) % max(1, len(tasks))
    sent_map = read_json(SENT, {})
    print("Eligible markets:", len(tasks), "| active exchange instances:", len(pool))

    # Cross-exchange lookup by base asset.
    by_base = defaultdict(list)
    for item in universe:
        by_base[(item["market_type"], item["base"])].append(item)

    candidates = []
    scanned = errors = 0
    while scanned < len(tasks) and time.monotonic() - started < SCAN_BUDGET_SECONDS:
        item = tasks[cursor]
        ex = pool[(item["market_type"], item["exchange_id"])]
        symbol = item["symbol"]
        try:
            c15 = fetch_candles(ex, symbol, TIMEFRAME_CANDIDATE)
            # Fast gate: avoid fetching four additional timeframes for flat/no-trend charts.
            from signal_engine_v5 import ema
            closes = [c["close"] for c in c15]
            e20, e50 = ema(closes, 20), ema(closes, 50)
            if e20 is None or e50 is None or abs(e20-e50)/closes[-1] < 0.001:
                raise StopIteration("15M trend too flat for candidate")
            if len(candidates) >= 20:
                raise StopIteration("candidate cap reached")

            # Fetch lower-timeframe entry confirmation and higher-timeframe target map.
            c5 = fetch_candles(ex, symbol, TIMEFRAME_ENTRY)
            context = {tf: fetch_candles(ex, symbol, tf) for tf in TIMEFRAME_CONTEXT}

            peer_ok = peer_total = 0
            peer_items = [
                x for x in by_base[(item["market_type"], item["base"])]
                if x["exchange_id"] != item["exchange_id"]
            ][:MAX_PEER_CHECKS]
            for peer in peer_items:
                peer_ex = pool.get((peer["market_type"], peer["exchange_id"]))
                if peer_ex is None:
                    continue
                try:
                    peer_candles = fetch_candles(peer_ex, peer["symbol"], "15m")
                    pclose = [c["close"] for c in peer_candles]
                    pe20, pe50 = ema(pclose,20), ema(pclose,50)
                    if pe20 is None or pe50 is None:
                        continue
                    peer_total += 1
                    if (e20 > e50 and pe20 > pe50) or (e20 < e50 and pe20 < pe50):
                        peer_ok += 1
                except Exception as peer_error:
                    print("PEER DATA SKIP", peer["exchange_id"], peer["symbol"], str(peer_error)[:100])

            result = analyze_candidate(
                c15, c5, context, peer_ok, peer_total,
                market_type=item["market_type"]
            )
            if result and result["score"] >= 70:
                if item["market_type"] == "SPOT" and result["direction"] != "LONG":
                    continue
                candidates.append((item, result))
        except StopIteration:
            pass
        except Exception as exc:
            errors += 1
            print("SCAN ERROR", item["exchange_id"], symbol, str(exc)[:140])
        scanned += 1
        cursor = (cursor + 1) % len(tasks)
        if scanned % 10 == 0:
            print(f"Progress {scanned}/{len(tasks)} | candidates {len(candidates)} | errors {errors}")

    # De-duplicate same base+direction across exchanges; keep the highest score.
    best = {}
    for item, result in candidates:
        key = f"{item['market_type']}:{item['base']}:{result['direction']}"
        if key not in best or result["score"] > best[key][1]["score"]:
            best[key] = (item, result)

    alerts = []
    for key, (item, result) in sorted(best.items(), key=lambda kv: kv[1][1]["score"], reverse=True):
        fingerprint = f"{result['signal_time']}:{result['entry_time']}:{result['direction']}:{result['score']}"
        if sent_map.get(key) == fingerprint:
            continue
        alerts.append((key, fingerprint, format_alert(item["exchange"], item["symbol"], item["market_type"], result)))

    sent = 0
    for key, fingerprint, message in alerts[:MAX_MESSAGES_PER_RUN]:
        try:
            send_message(message)
            sent_map[key] = fingerprint
            sent += 1
            print("TELEGRAM SENT", key)
            time.sleep(0.5)
        except Exception as exc:
            print("TELEGRAM ERROR", key, str(exc)[:140])

    if len(sent_map) > 6000:
        sent_map = dict(list(sent_map.items())[-4500:])
    save_json(CURSOR, {"cursor": cursor, "updated": int(time.time())})
    save_json(SENT, sent_map)
    print("\n===== V5 SUMMARY =====")
    print("Scanned:", scanned, "/", len(tasks))
    print("Data errors:", errors)
    print("Candidates >=70:", len(candidates))
    print("Unique alerts:", len(alerts))
    print("Sent:", sent)
    print("Exchange errors:", len(exchange_errors))
    print("Elapsed:", round(time.monotonic()-started, 1), "seconds")

if __name__ == "__main__":
    main()
