"""Public-market-data adapter for Smart Signal Pro V5.

Uses CCXT unified public endpoints only. No API keys or trading permissions.
Exchange availability is runtime-dependent; failed exchanges are skipped.
"""
from __future__ import annotations
import time
import ccxt

TIMEFRAME_CANDIDATE = "15m"
TIMEFRAME_ENTRY = "5m"
TIMEFRAME_CONTEXT = ("1h", "4h", "1d")
CANDLE_LIMIT = 240
# Broader market coverage; the scanner rotates through this universe
# within its fixed execution budget instead of scanning every symbol at once.
MIN_QUOTE_TURNOVER = 250_000
MAX_SYMBOLS_PER_EXCHANGE = 180
REQUEST_TIMEOUT_MS = 15_000

# Prefer major venues; CCXT IDs are used, not marketing names.
EXCHANGE_IDS = ("bitget", "okx", "bingx")
SPOT_EXCHANGE_IDS = ("bitget", "okx", "mexc")

def _new_exchange(exchange_id, market_type="swap"):
    cls = getattr(ccxt, exchange_id, None)
    if cls is None:
        raise RuntimeError(f"CCXT exchange id unavailable: {exchange_id}")
    options = {"defaultType": market_type}
    ex = cls({
        "enableRateLimit": True,
        "timeout": REQUEST_TIMEOUT_MS,
        "options": options,
    })
    return ex

NON_CRYPTO_BASES = {
    "RAAPL", "RGOOG", "RGOOGL", "RTSLA", "RAMZN", "RNFLX",
    "RMSFT", "RMETA", "RNVDA", "RCOIN", "RSPY", "RQQQ",
    "RLNG", "RBRKB", "RWMT", "RTXN", "RIVV", "RKMB",
    "RHLT", "RGM", "RPANW", "RROIV", "RCVX", "RLLY",
    "RV", "RACN", "RCOST", "RMA", "RLRCX", "RSHOP",
    "RPG", "RMRNA", "RMCHP", "RADI", "RAMGN", "RJPM",
}

def _is_non_crypto_market(market):
    base = str(market.get("base") or "").upper()
    return base in NON_CRYPTO_BASES

def _is_usdt_linear_swap(market):
    return bool(
        market.get("active", True)
        and market.get("swap")
        and market.get("linear")
        and market.get("quote") == "USDT"
        and market.get("settle") == "USDT"
    )

def load_exchange_universe(exchange_id, market_type="swap"):
    ex = _new_exchange(exchange_id, market_type)
    markets = ex.load_markets()
    if not ex.has.get("fetchTickers"):
        raise RuntimeError("fetchTickers unsupported")
    tickers = ex.fetch_tickers()
    candidates = []
    for symbol, market in markets.items():
        eligible = _is_usdt_linear_swap(market) if market_type == "swap" else bool(
            market.get("active", True) and market.get("spot")
            and market.get("quote") == "USDT"
        )
        if not eligible or _is_non_crypto_market(market):
            continue
        ticker = tickers.get(symbol) or {}
        quote_volume = ticker.get("quoteVolume")
        last = ticker.get("last")
        try:
            quote_volume = float(quote_volume or 0)
            last = float(last or 0)
        except (TypeError, ValueError):
            continue
        if last <= 0 or quote_volume < MIN_QUOTE_TURNOVER:
            continue
        candidates.append({
            "exchange_id": exchange_id,
            "exchange": ex.name,
            "market_type": "FUTURES" if market_type == "swap" else "SPOT",
            "symbol": symbol,
            "base": market.get("base"),
            "quote_volume": quote_volume,
            "last": last,
        })
    candidates.sort(key=lambda x: x["quote_volume"], reverse=True)
    return ex, candidates[:MAX_SYMBOLS_PER_EXCHANGE]

def fetch_live_price(ex, symbol, expected_market_type):
    """Fetch the latest ticker from the exact exchange instance and exact CCXT symbol."""
    market = ex.market(symbol)
    expected = str(expected_market_type).upper()
    if expected == "FUTURES":
        if not (market.get("swap") and market.get("linear") and market.get("quote") == "USDT" and market.get("settle") == "USDT"):
            raise RuntimeError("Live-price market mismatch: expected USDT linear perpetual")
    elif expected == "SPOT":
        if not market.get("spot") or market.get("quote") != "USDT":
            raise RuntimeError("Live-price market mismatch: expected USDT spot")
    else:
        raise RuntimeError(f"Unsupported market type for live-price check: {expected}")

    last_error = None
    for attempt in range(3):
        try:
            ticker = ex.fetch_ticker(symbol)
            break
        except Exception as exc:
            last_error = exc
            if attempt == 2:
                raise
            time.sleep(1 + attempt)
    price = ticker.get("last")
    if price is None:
        price = ticker.get("close")
    try:
        price = float(price)
    except (TypeError, ValueError):
        raise RuntimeError("Exchange returned no valid live last price")
    if not price > 0:
        raise RuntimeError("Exchange returned non-positive live price")

    # When the venue supplies a timestamp, reject clearly stale ticker data.
    stamp = ticker.get("timestamp")
    if stamp is not None:
        age_ms = ex.milliseconds() - int(stamp)
        if age_ms > 180_000 or age_ms < -30_000:
            raise RuntimeError(f"Stale/future ticker timestamp ({age_ms} ms)")
    return price


def fetch_candles(ex, symbol, timeframe, limit=CANDLE_LIMIT):
    if not ex.has.get("fetchOHLCV"):
        raise RuntimeError(f"{ex.id}: OHLCV unsupported")
    if timeframe not in (ex.timeframes or {}):
        raise RuntimeError(f"{ex.id}: timeframe {timeframe} unsupported")
    last_error = None
    for attempt in range(3):
        try:
            rows = ex.fetch_ohlcv(symbol, timeframe=timeframe, limit=limit)
            break
        except Exception as exc:
            last_error = exc
            if attempt == 2:
                raise
            time.sleep(1 + attempt)
    minimums = {"5m": 110, "15m": 110, "1h": 90, "4h": 75, "1d": 55}
    minimum = minimums.get(timeframe, 90)
    if not rows or len(rows) < minimum:
        raise RuntimeError(f"{ex.id}: insufficient {timeframe} candles ({len(rows) if rows else 0}; need {minimum})")
    now_ms = ex.milliseconds()
    duration_ms = {
        "5m": 300_000, "15m": 900_000, "1h": 3_600_000,
        "4h": 14_400_000, "1d": 86_400_000,
    }[timeframe]
    candles = []
    for row in rows:
        if len(row) < 6 or row[0] + duration_ms > now_ms:
            continue  # drop still-forming candle
        try:
            candles.append({
                "time": int(row[0]), "open": float(row[1]),
                "high": float(row[2]), "low": float(row[3]),
                "close": float(row[4]), "volume": float(row[5]),
            })
        except (TypeError, ValueError):
            continue
    candles.sort(key=lambda x: x["time"])
    dedup = {c["time"]: c for c in candles}
    candles = list(dedup.values())
    if len(candles) < minimum:
        raise RuntimeError(f"{ex.id}: only {len(candles)} closed candles; need {minimum}")
    # Reject gaps rather than silently calculating indicators on broken data.
    gaps = sum(
        1 for a, b in zip(candles, candles[1:])
        if b["time"] - a["time"] != duration_ms
    )
    # Tolerate limited missing intervals, but never fabricate candles.
    # Reject a large continuous hole even when the total gap count is small.
    max_gaps = max(3, int(len(candles) * 0.05))
    largest_interval = max(
        (b["time"] - a["time"]) // duration_ms
        for a, b in zip(candles, candles[1:])
    ) if len(candles) > 1 else 1

    if gaps > max_gaps:
        raise RuntimeError(
            f"{ex.id}: {gaps} gaps in {timeframe} candles (limit {max_gaps})"
        )
    if largest_interval > 4:
        raise RuntimeError(
            f"{ex.id}: large continuous data gap in {timeframe} candles "
            f"({largest_interval} intervals)"
        )
    return candles[-CANDLE_LIMIT:]

def create_exchange_pool():
    pool, universes, errors = {}, [], []
    for exchange_id in EXCHANGE_IDS:
        try:
            ex, coins = load_exchange_universe(exchange_id)
            if coins:
                pool[exchange_id] = ex
                universes.extend(coins)
                print(f"EXCHANGE OK {exchange_id}: {len(coins)} USDT swaps")
            else:
                errors.append(f"{exchange_id}: no eligible swaps")
        except Exception as exc:
            errors.append(f"{exchange_id}: {str(exc)[:160]}")
            print(f"EXCHANGE SKIP {exchange_id}: {str(exc)[:160]}")
    if not pool:
        raise RuntimeError("No exchange returned an eligible public futures market")
    return pool, universes, errors


def create_spot_exchange_pool():
    pool, universes, errors = {}, [], []
    for exchange_id in SPOT_EXCHANGE_IDS:
        try:
            ex, coins = load_exchange_universe(exchange_id, "spot")
            if coins:
                pool[exchange_id] = ex
                universes.extend(coins)
                print(f"SPOT EXCHANGE OK {exchange_id}: {len(coins)} USDT pairs")
            else:
                errors.append(f"{exchange_id}: no eligible spot pairs")
        except Exception as exc:
            errors.append(f"{exchange_id}: {str(exc)[:160]}")
            print(f"SPOT EXCHANGE SKIP {exchange_id}: {str(exc)[:160]}")
    return pool, universes, errors
