import json, os, time
from pathlib import Path
from collections import defaultdict
from scanner_v5 import (
    create_exchange_pool, create_spot_exchange_pool, fetch_candles,
    TIMEFRAME_CANDIDATE, TIMEFRAME_ENTRY, TIMEFRAME_CONTEXT, fetch_live_price
)
from signal_engine_v5 import analyze_candidate, validate_live_price, ema
from telegram_alerts_v5 import send_message

STATE = Path("state_v5")
CURSOR = STATE / "cursor.json"
SENT = STATE / "sent.json"
SCAN_BUDGET_SECONDS = 600
MAX_MESSAGES_PER_RUN = 4
MAX_PEER_CHECKS = 0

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

def format_alert(exchange_name, symbol, item_market, result, live_price):
    d = result["direction"]
    direction = "خرید" if d == "LONG" else "فروش"
    market_label = "نقدی (اسپات)" if item_market == "SPOT" else "قراردادی (فیوچرز)"
    targets = result["targets"]
    target_text = "\n".join(
        f"🎯 هدف {i}: {v:.10g}" for i, v in enumerate(targets, 1)
    )
    reasons = "\n".join("• " + x for x in result["reasons"])
    leverage_line = ""
    if item_market == "FUTURES":
        leverage = result.get("suggested_leverage")
        if leverage:
            leverage_line = f"⚖️ اهرم پیشنهادی اولیه: حداکثر {leverage} برابر (متناسب با فاصله حد ضرر)\n"
    macd = result.get("macd_histogram")
    cci_value = result.get("cci")
    macd_text = "ناموجود" if macd is None else f"{macd:.6g}"
    cci_text = "ناموجود" if cci_value is None else f"{cci_value:.1f}"
    htf_text = (
        f"تأیید تایم‌فریم بالاتر: صعودی {result.get('bullish_htf', 0)}/3"
        f" | نزولی {result.get('bearish_htf', 0)}/3"
    )
    volume_warning = (
        "⚠️ هشدار: جهش غیرعادی حجم مشاهده شد\n"
        if result.get("volume_anomaly") else ""
    )

    return (
        "🚨 سیگنال هوشمند SMART SIGNAL PRO V5\n\n"
        f"🏦 صرافی اصلی: {exchange_name}\n"
        f"🪙 نماد: {symbol}\n"
        f"📊 نوع بازار: {market_label}\n"
        f"🧭 جهت معامله: {direction}\n"
        f"⭐ امتیاز: {result['score']}/100\n\n"
        "⏱ تایم‌فریم تشخیص: ۱۵ دقیقه | بررسی ورود: ۵ دقیقه\n"
        f"💹 قیمت زنده تأییدشده: {live_price:.10g}\n"
        f"📍 محدوده ورود اول: {result['entry']:.10g}\n"
        f"📍 محدوده ورود دوم: {result['entry2']:.10g}\n"
        f"🛑 حد ضرر: {result['stop']:.10g}\n"
        f"{leverage_line}"
        f"{target_text}\n\n"
        f"🟢 حمایت نزدیک: {result['support']:.10g}\n"
        f"🔴 مقاومت نزدیک: {result['resistance']:.10g}\n"
        f"RSI پانزده دقیقه: {result['rsi_15m']:.1f} | RSI پنج دقیقه: {result['rsi_5m']:.1f}\n"
        f"حجم نسبی پانزده دقیقه: {result['volume_ratio']:.2f} برابر\n"
        f"MACD Histogram: {macd_text}\n"
        f"CCI: {cci_text}\n"
        f"{htf_text}\n"
        f"{volume_warning}"
        f"تأیید صرافی‌های همتا: {result['peer_confirmations']}/{result['peer_total']}\n\n"
        f"دلایل صدور سیگنال:\n{reasons}\n\n"
        "⚠️ قیمت‌ها بر اساس آخرین کندل بسته‌شده‌اند؛ پیش از سفارش، قیمت زنده و کارمزد را بررسی کن. "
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
    rejection_counts = {}
    analysis_rejections = {}
    def count_rejection(reason):
        rejection_counts[reason] = rejection_counts.get(reason, 0) + 1

    while (scanned < len(tasks)
           and time.monotonic() - started < SCAN_BUDGET_SECONDS
           and len(candidates) < 20):
        item = tasks[cursor]
        ex = pool[(item["market_type"], item["exchange_id"])]
        symbol = item["symbol"]
        try:
            c15 = fetch_candles(ex, symbol, TIMEFRAME_CANDIDATE)
            # Fast gate: avoid fetching four additional timeframes for flat/no-trend charts.
            from signal_engine_v5 import ema
            closes = [c["close"] for c in c15]
            e20, e50 = ema(closes, 20), ema(closes, 50)
            if e20 is None or e50 is None or abs(e20-e50)/closes[-1] < 0.0002:
                raise StopIteration("15M trend too flat for candidate")
            # Fetch lower-timeframe entry confirmation and higher-timeframe target map.
            c5 = fetch_candles(ex, symbol, TIMEFRAME_ENTRY)
            context = {}
            for tf in TIMEFRAME_CONTEXT:
                try:
                    context[tf] = fetch_candles(ex, symbol, tf)
                except Exception as context_error:
                    print("CONTEXT DATA SKIP", item["exchange_id"], symbol, tf,
                          str(context_error)[:100])
            if len(context) < 2:
                raise StopIteration(
                    f"insufficient higher-timeframe data: {len(context)}/3"
                )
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
                market_type=item["market_type"],
                diagnostics=analysis_rejections
            )
            if result and result["score"] >= 70:
                if item["market_type"] == "SPOT" and result["direction"] != "LONG":
                    count_rejection("SPOT non-LONG")
                else:
                    candidates.append((item, result))
            else:
                count_rejection("analysis returned no qualifying signal")
        except StopIteration as exc:
            count_rejection(str(exc) or "filtered")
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

    # Carry candidates forward; the exact live-price gate runs inside the send loop,
    # immediately before each Telegram request (not earlier during batch preparation).
    alerts = []
    for key, (item, result) in sorted(best.items(), key=lambda kv: kv[1][1]["score"], reverse=True):
        fingerprint = f"{result['signal_time']}:{result['entry_time']}:{result['direction']}:{result['score']}"
        if sent_map.get(key) == fingerprint:
            continue
        alerts.append((key, fingerprint, item, result))

    sent = 0
    for key, fingerprint, item, result in alerts:
        if sent >= MAX_MESSAGES_PER_RUN:
            break

        ex = pool.get((item["market_type"], item["exchange_id"]))
        if ex is None:
            print("LIVE REANALYSIS SKIP", key, "exact exchange instance unavailable")
            continue

        try:
            # Rebuild the signal using fresh, closed candles on the exact same market.
            fresh_c15 = fetch_candles(ex, item["symbol"], TIMEFRAME_CANDIDATE)
            fresh_closes = [c["close"] for c in fresh_c15]
            fresh_e20, fresh_e50 = ema(fresh_closes, 20), ema(fresh_closes, 50)

            if (fresh_e20 is None or fresh_e50 is None
                    or abs(fresh_e20 - fresh_e50) / fresh_closes[-1] < 0.0002):
                print("LIVE REANALYSIS SKIP", key, "15M trend too flat")
                continue

            fresh_c5 = fetch_candles(ex, item["symbol"], TIMEFRAME_ENTRY)
            fresh_context = {}
            for tf in TIMEFRAME_CONTEXT:
                try:
                    fresh_context[tf] = fetch_candles(ex, item["symbol"], tf)
                except Exception as context_error:
                    print("LIVE CONTEXT SKIP", item["exchange_id"], item["symbol"],
                          tf, str(context_error)[:100])

            if len(fresh_context) < 2:
                print("LIVE REANALYSIS SKIP", key,
                      f"insufficient higher-timeframe data: {len(fresh_context)}/3")
                continue

            # MAX_PEER_CHECKS is currently zero, matching the original scan.
            fresh_result = analyze_candidate(
                fresh_c15, fresh_c5, fresh_context, 0, 0,
                market_type=item["market_type"]
            )

            if not fresh_result or fresh_result.get("score", 0) < 70:
                print("LIVE REANALYSIS SKIP", key,
                      "fresh analysis has no qualifying signal")
                continue

            if (item["market_type"] == "SPOT"
                    and fresh_result.get("direction") != "LONG"):
                print("LIVE REANALYSIS SKIP", key, "SPOT non-LONG")
                continue

            fresh_key = (
                f"{item['market_type']}:{item['base']}:{fresh_result['direction']}"
            )
            fresh_fingerprint = (
                f"{fresh_result['signal_time']}:{fresh_result['entry_time']}:"
                f"{fresh_result['direction']}:{fresh_result['score']}"
            )

            if sent_map.get(fresh_key) == fresh_fingerprint:
                print("LIVE REANALYSIS SKIP", fresh_key, "already sent")
                continue

            # Final safety gate: exact venue, symbol and market.
            live_price = fetch_live_price(ex, item["symbol"], item["market_type"])
            valid, reason = validate_live_price(fresh_result, live_price)
            if not valid:
                print("SIGNAL INVALIDATED", fresh_key,
                      "live=", live_price, "reason=", reason)
                continue

            message = format_alert(
                item["exchange"], item["symbol"], item["market_type"],
                fresh_result, live_price
            )
            send_message(message)
            sent_map[fresh_key] = fresh_fingerprint
            sent += 1
            print("TELEGRAM SENT", fresh_key, "live=", live_price)
            time.sleep(0.5)

        except Exception as exc:
            print("LIVE REANALYSIS / TELEGRAM ERROR", key, str(exc)[:160])

    if len(sent_map) > 6000:
        sent_map = dict(list(sent_map.items())[-4500:])
    save_json(CURSOR, {"cursor": cursor, "updated": int(time.time())})
    save_json(SENT, sent_map)
    print("\n===== V5 SUMMARY =====")
    print("Scanned:", scanned, "/", len(tasks))
    print("Data errors:", errors)
    print("Rejection reasons:", rejection_counts)
    print("Engine rejection details:", analysis_rejections)
    print("Candidates >=70:", len(candidates))
    print("Unique alerts:", len(alerts))
    print("Sent:", sent)
    print("Exchange errors:", len(exchange_errors))
    print("Elapsed:", round(time.monotonic()-started, 1), "seconds")

if __name__ == "__main__":
    main()
