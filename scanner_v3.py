import time
import requests

BITUNIX = "https://fapi.bitunix.com"
WEEX = "https://api-contract.weex.com"

TIMEFRAMES = {
    "1m": "1m",
    "5m": "5m",
    "15m": "15m",
    "30m": "30m",
    "1H": "1h",
    "4H": "4h",
    "6H": "6h",
    "12H": "12h",
    "1D": "1d",
}

EXCHANGE_TIMEFRAMES = {
    "Bitunix": list(TIMEFRAMES),
    "WEEX": ["1m", "5m", "15m", "30m", "1H", "4H", "12H", "1D"],
}

DURATIONS = {
    "1m": 60_000,
    "5m": 300_000,
    "15m": 900_000,
    "30m": 1_800_000,
    "1H": 3_600_000,
    "4H": 14_400_000,
    "6H": 21_600_000,
    "12H": 43_200_000,
    "1D": 86_400_000,
}

MIN_TURNOVER = 2_000_000
CANDLE_LIMIT = 220
TIMEOUT = 20

session = requests.Session()
session.headers.update({"User-Agent": "SmartSignalPro/4.0"})

# نمادهای شناخته‌شده سهام و ETF؛ برای جلوگیری از معرفی آن‌ها به‌عنوان کریپتو
NON_CRYPTO = {
    "AAPL", "TSLA", "AMD", "AMZN", "MSFT", "GOOGL", "GOOG",
    "META", "NVDA", "NFLX", "COIN", "MSTR", "SQQQ", "TQQQ",
    "SPY", "QQQ", "INTC", "BA", "BABA", "ORCL", "PLTR",
    "AAOI", "SLX", "IBM", "DIS", "NIO", "PFE", "COST",
    "AVGO", "SMCI", "SOXL", "SOXS", "IWM", "DIA",
}

STABLES = {
    "USDCUSDT", "BUSDUSDT", "FDUSDUSDT", "TUSDUSDT",
    "USDPUSDT", "DAIUSDT", "USDEUSDT", "USD1USDT",
    "EURUSDT", "USDSUSDT",
}


def get_json(url, params=None):
    last_error = None
    for attempt in range(3):
        try:
            response = session.get(url, params=params, timeout=TIMEOUT)
            response.raise_for_status()
            data = response.json()

            if isinstance(data, dict) and "code" in data:
                if data["code"] not in (0, "0", "00000"):
                    raise RuntimeError(
                        f"API error {data['code']}: {data.get('msg', '')}"
                    )
            return data
        except Exception as error:
            last_error = error
            if attempt < 2:
                time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(str(last_error))


def valid_symbol(symbol):
    if not isinstance(symbol, str) or not symbol.endswith("USDT"):
        return False
    if symbol in STABLES:
        return False

    base = symbol[:-4]
    if not base or base in NON_CRYPTO:
        return False

    if any(x in base for x in ("UP", "DOWN", "BULL", "BEAR")):
        return False

    return True


def get_bitunix_markets():
    data = get_json(f"{BITUNIX}/api/v1/futures/market/tickers")
    rows = data.get("data", []) if isinstance(data, dict) else []
    result = []

    for item in rows:
        symbol = item.get("symbol", "")
        if not valid_symbol(symbol):
            continue
        try:
            price = float(item.get("lastPrice") or item.get("markPrice") or 0)
            turnover = float(item.get("quoteVol") or 0)
        except (TypeError, ValueError):
            continue

        if price <= 0 or turnover < MIN_TURNOVER:
            continue

        result.append({
            "symbol": symbol,
            "market": "FUTURES",
            "exchange": "Bitunix",
            "price": price,
            "turnover": turnover,
            "source": "Bitunix",
        })

    return result


def get_weex_markets():
    symbols = get_json(f"{WEEX}/capi/v3/market/apiTradingSymbols")
    tickers = get_json(f"{WEEX}/capi/v3/market/ticker/24hr")

    if not isinstance(symbols, list) or not isinstance(tickers, list):
        raise RuntimeError("Invalid WEEX market response")

    allowed = set(symbols)
    result = []

    for item in tickers:
        symbol = item.get("symbol", "")
        if symbol not in allowed or not valid_symbol(symbol):
            continue
        try:
            price = float(item.get("lastPrice") or 0)
            turnover = float(item.get("quoteVolume") or 0)
        except (TypeError, ValueError):
            continue

        if price <= 0 or turnover < MIN_TURNOVER:
            continue

        result.append({
            "symbol": symbol,
            "market": "FUTURES",
            "exchange": "WEEX",
            "price": price,
            "turnover": turnover,
            "source": "WEEX",
        })

    return result


def get_markets():
    result = {"futures": []}

    for exchange, function in (
        ("Bitunix", get_bitunix_markets),
        ("WEEX", get_weex_markets),
    ):
        try:
            coins = function()
            coins.sort(key=lambda x: x["turnover"], reverse=True)
            result["futures"].extend(coins)
            print(f"{exchange} futures: {len(coins)} eligible symbols")
        except Exception as error:
            print(f"{exchange} MARKET ERROR: {str(error)[:180]}")

    if not result["futures"]:
        raise RuntimeError("No futures markets available from Bitunix or WEEX")

    return result


def get_bitunix_candles(symbol, timeframe):
    interval = TIMEFRAMES[timeframe]
    duration = DURATIONS[timeframe]
    rows_by_time = {}

    # Bitunix حداکثر ۲۰۰ کندل در هر درخواست می‌دهد.
    end_time = None

    for page in range(3):
        params = {
            "symbol": symbol,
            "interval": interval,
            "limit": 200,
        }
        if end_time is not None:
            params["endTime"] = end_time

        data = get_json(f"{BITUNIX}/api/v1/futures/market/kline", params)
        rows = data.get("data", []) if isinstance(data, dict) else []

        if not rows:
            break

        for row in rows:
            try:
                timestamp = int(row["time"])
                rows_by_time[timestamp] = row
            except (KeyError, TypeError, ValueError):
                continue

        oldest = min(rows_by_time) if rows_by_time else None
        if len(rows_by_time) >= CANDLE_LIMIT or oldest is None:
            break

        end_time = oldest
        time.sleep(0.12)

    candles = []
    now = int(time.time() * 1000)

    for timestamp, row in rows_by_time.items():
        try:
            if timestamp + duration > now:
                continue
            candles.append({
                "time": timestamp,
                "open": float(row["open"]),
                "high": float(row["high"]),
                "low": float(row["low"]),
                "close": float(row["close"]),
                "volume": float(row.get("baseVol") or 0),
                "turnover": float(row.get("quoteVol") or 0),
            })
        except (KeyError, TypeError, ValueError):
            continue

    candles.sort(key=lambda x: x["time"])
    candles = candles[-CANDLE_LIMIT:]

    if len(candles) < 205:
        raise RuntimeError(f"Bitunix: only {len(candles)} closed candles")

    gaps = [
        candles[i]["time"] - candles[i - 1]["time"]
        for i in range(1, len(candles))
        if candles[i]["time"] - candles[i - 1]["time"] != duration
    ]
    if gaps:
        raise RuntimeError(f"Bitunix: {len(gaps)} candle gaps")

    return candles


def get_weex_candles(symbol, timeframe):
    interval = TIMEFRAMES[timeframe]
    duration = DURATIONS[timeframe]

    rows = get_json(
        f"{WEEX}/capi/v3/market/klines",
        {
            "symbol": symbol,
            "interval": interval,
            "limit": 300,
        },
    )

    if not isinstance(rows, list):
        raise RuntimeError("Invalid WEEX candle response")

    candles = []
    now = int(time.time() * 1000)

    for row in rows:
        try:
            timestamp = int(row[0])
            close_time = int(row[6])

            if close_time > now:
                continue

            candles.append({
                "time": timestamp,
                "open": float(row[1]),
                "high": float(row[2]),
                "low": float(row[3]),
                "close": float(row[4]),
                "volume": float(row[5]),
                "turnover": float(row[7]),
            })
        except (TypeError, ValueError, IndexError):
            continue

    candles.sort(key=lambda x: x["time"])
    candles = candles[-CANDLE_LIMIT:]

    if len(candles) < 205:
        raise RuntimeError(f"WEEX: only {len(candles)} closed candles")

    gaps = [
        candles[i]["time"] - candles[i - 1]["time"]
        for i in range(1, len(candles))
        if candles[i]["time"] - candles[i - 1]["time"] != duration
    ]
    if gaps:
        raise RuntimeError(f"WEEX: {len(gaps)} candle gaps")

    return candles


def get_exchange_candles(exchange, symbol, timeframe):
    if exchange == "Bitunix":
        return get_bitunix_candles(symbol, timeframe)
    if exchange == "WEEX":
        return get_weex_candles(symbol, timeframe)
    raise ValueError(f"Unknown exchange: {exchange}")
