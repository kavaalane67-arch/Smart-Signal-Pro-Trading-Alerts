import time
import requests

BITGET = "https://api.bitget.com"
BYBIT = "https://api.bybit.com"

TIMEFRAMES = {
    "1m": "1m",
    "3m": "3m",
    "5m": "5m",
    "15m": "15m",
    "30m": "30m",
    "1H": "1H",
    "4H": "4H",
    "6H": "6H",
    "12H": "12H",
    "1D": "1D",
}

BYBIT_INTERVALS = {
    "1m": "1", "3m": "3", "5m": "5",
    "15m": "15", "30m": "30",
    "1H": "60", "4H": "240",
    "6H": "360", "12H": "720", "1D": "D"
}

MIN_TURNOVER = 2_000_000
MAX_SPOT = 100000
MAX_FUTURES = 100000
CANDLE_LIMIT = 220
TIMEOUT = 20

session = requests.Session()
session.headers.update({"User-Agent": "SmartSignalPro/3.0"})


def request_json(url, params):
    last_error = None

    for attempt in range(3):
        try:
            response = session.get(
                url, params=params, timeout=TIMEOUT
            )
            response.raise_for_status()
            data = response.json()

            code = data.get("code", data.get("retCode"))
            if code not in ("00000", 0, "0"):
                raise RuntimeError(
                    f"API {code}: {data.get('msg', data.get('retMsg'))}"
                )

            return data

        except Exception as error:
            last_error = error
            if attempt < 2:
                time.sleep(1.5 * (attempt + 1))

    raise RuntimeError(str(last_error))


def get_tickers(category):
    bybit_category = "linear" if category == "USDT-FUTURES" else "spot"

    data = request_json(
        f"{BYBIT}/v5/market/tickers",
        {"category": bybit_category}
    )

    rows = data.get("result", {}).get("list", [])

    if not isinstance(rows, list):
        raise RuntimeError("Invalid Bybit ticker data")

    return rows


def valid_symbol(symbol):
    if not symbol.endswith("USDT"):
        return False

    blocked = (
        "UPUSDT", "DOWNUSDT", "BULLUSDT", "BEARUSDT",
        "USDCUSDT", "BUSDUSDT", "TUSDUSDT",
        "USDEUSDT", "DAIUSDT", "USD1USDT"
    )

    if symbol in blocked:
        return False

    return True


def get_markets():
    result = {}

    for category, name, maximum in [
        ("SPOT", "SPOT", MAX_SPOT),
        ("USDT-FUTURES", "FUTURES", MAX_FUTURES)
    ]:
        rows = get_tickers(category)
        coins = []

        for item in rows:
            symbol = item.get("symbol", "")

            if not valid_symbol(symbol):
                continue

            try:
                price = float(item.get("lastPrice") or 0)
                turnover = float(item.get("turnover24h") or 0)
                change = float(item.get("price24hPcnt") or 0) * 100
            except (TypeError, ValueError):
                continue

            if price <= 0 or turnover < MIN_TURNOVER:
                continue

            coins.append({
                "symbol": symbol,
                "market": name,
                "price": price,
                "turnover": turnover,
                "change": change,
                "source": "Bybit"
            })

        coins.sort(key=lambda x: x["turnover"], reverse=True)
        result[name.lower()] = coins[:maximum]

        print(
            f"Bybit {name}: eligible={len(coins)} "
            f"selected={len(result[name.lower()])}"
        )

    return result


def get_bitget_candles(symbol, timeframe, market):
    category = (
        "USDT-FUTURES" if market == "FUTURES" else "SPOT"
    )

    durations = {
        "1m": 60_000, "3m": 180_000,
        "5m": 300_000, "15m": 900_000,
        "30m": 1_800_000, "1H": 3_600_000,
        "4H": 14_400_000, "6H": 21_600_000,
        "12H": 43_200_000, "1D": 86_400_000
    }

    duration = durations[timeframe]
    rows_all = {}

    if timeframe in ("12H", "1D"):
        window_days = 48 if timeframe == "12H" else 89
        window_ms = window_days * 86_400_000
        now = int(time.time() * 1000)

        for page in range(5):
            page_end = now - page * window_ms
            page_start = page_end - window_ms

            data = request_json(
                f"{BITGET}/api/v3/market/history-candles",
                {
                    "category": category,
                    "symbol": symbol,
                    "interval": TIMEFRAMES[timeframe],
                    "startTime": str(page_start),
                    "endTime": str(page_end),
                    "limit": "100",
                    "type": "market"
                }
            )

            rows = data.get("data")
            if not isinstance(rows, list):
                raise RuntimeError("Invalid Bitget history data")

            for row in rows:
                if len(row) >= 6:
                    try:
                        rows_all[int(row[0])] = row
                    except (ValueError, TypeError):
                        continue

            closed_count = sum(
                1 for timestamp in rows_all
                if timestamp + duration <= now
            )

            if closed_count >= CANDLE_LIMIT:
                break

    else:
        data = request_json(
            f"{BITGET}/api/v3/market/candles",
            {
                "category": category,
                "symbol": symbol,
                "interval": TIMEFRAMES[timeframe],
                "limit": str(CANDLE_LIMIT),
                "type": "market"
            }
        )

        rows = data.get("data")
        if not isinstance(rows, list):
            raise RuntimeError("Invalid Bitget candle data")

        for row in rows:
            if len(row) >= 6:
                try:
                    rows_all[int(row[0])] = row
                except (ValueError, TypeError):
                    continue

    now = int(time.time() * 1000)
    candles = []

    for timestamp, row in rows_all.items():
        if timestamp + duration > now:
            continue

        try:
            candles.append({
                "time": timestamp,
                "open": float(row[1]),
                "high": float(row[2]),
                "low": float(row[3]),
                "close": float(row[4]),
                "volume": float(row[5]),
                "turnover": float(row[6]) if len(row) > 6 else 0
            })
        except (ValueError, TypeError, IndexError):
            continue

    candles.sort(key=lambda x: x["time"])

    if len(candles) < 205:
        raise RuntimeError(
            f"Only {len(candles)} closed candles for {timeframe}"
        )

    candles = candles[-CANDLE_LIMIT:]

    gaps = [
        candles[i]["time"] - candles[i - 1]["time"]
        for i in range(1, len(candles))
        if candles[i]["time"] - candles[i - 1]["time"] != duration
    ]

    if gaps:
        raise RuntimeError(
            f"Non-continuous {timeframe} candles: "
            f"{len(gaps)} gaps, max={max(gaps)} ms"
        )

    return candles


def get_bybit_candles(symbol, timeframe, market):
    category = "linear" if market == "FUTURES" else "spot"

    data = request_json(
        f"{BYBIT}/v5/market/kline",
        {
            "category": category,
            "symbol": symbol,
            "interval": BYBIT_INTERVALS[timeframe],
            "limit": 220
        }
    )

    rows = data.get("result", {}).get("list", [])
    candles = []

    for row in rows:
        try:
            candles.append({
                "time": int(row[0]),
                "open": float(row[1]),
                "high": float(row[2]),
                "low": float(row[3]),
                "close": float(row[4]),
                "volume": float(row[5]),
                "turnover": float(row[6])
            })
        except (ValueError, TypeError, IndexError):
            continue

    candles.sort(key=lambda x: x["time"])

    now = int(time.time() * 1000)
    duration = {
        "1m": 60_000, "3m": 180_000,
        "5m": 300_000, "15m": 900_000,
        "30m": 1_800_000, "1H": 3_600_000,
        "4H": 14_400_000, "6H": 21_600_000,
        "12H": 43_200_000, "1D": 86_400_000
    }[timeframe]

    return [
        c for c in candles
        if c["time"] + duration <= now
    ]


if __name__ == "__main__":
    print("SMART SIGNAL PRO V3 - DATA TEST")

    markets = get_markets()

    for market in ("spot", "futures"):
        coins = markets[market]
        print(f"\n{market.upper()} selected: {len(coins)}")

        if not coins:
            continue

        btc = next(
            (c for c in coins if c["symbol"] == "BTCUSDT"),
            coins[0]
        )

        print("Test symbol:", btc["symbol"])

        for tf in TIMEFRAMES:
            try:
                candles = get_bitget_candles(
                    btc["symbol"], tf, btc["market"]
                )
                print(
                    tf,
                    "OK",
                    "closed candles:", len(candles),
                    "last close:", candles[-1]["close"]
                )
            except Exception as error:
                print(tf, "ERROR:", str(error)[:150])

    print("\nV3 DATA TEST FINISHED")
