import requests
import time

BASE_URL = "https://api.bitget.com"
CANDLES_URL = f"{BASE_URL}/api/v3/market/candles"
HISTORY_CANDLES_URL = f"{BASE_URL}/api/v3/market/history-candles"

TIMEFRAMES = ["15m", "1H", "4H", "1D"]
LIMIT = 250
TIMEOUT = 25
MAX_RETRIES = 3

INTERVAL_MS = {
    "15m": 15 * 60 * 1000,
    "1H": 60 * 60 * 1000,
    "4H": 4 * 60 * 60 * 1000,
    "1D": 24 * 60 * 60 * 1000
}


def get_candles(symbol, interval, market="SPOT"):
    category = "USDT-FUTURES" if market == "FUTURES" else "SPOT"
    duration = INTERVAL_MS[interval]

    def request_data(url, params):
        response = requests.get(url, params=params, timeout=TIMEOUT)
        response.raise_for_status()
        result = response.json()

        if result.get("code") != "00000":
            raise ValueError(
                f"Bitget API: {result.get('code')} {result.get('msg')}"
            )

        data = result.get("data")
        if not isinstance(data, list):
            raise ValueError("Invalid candle response")

        return data

    for attempt in range(MAX_RETRIES):
        try:
            params = {
                "category": category,
                "symbol": symbol,
                "interval": interval,
                "limit": str(LIMIT + 1),
                "type": "market"
            }

            data = request_data(CANDLES_URL, params)
            data.sort(key=lambda c: int(c[0]))

            # Daily candles older than 90 days need historical requests.
            if interval == "1D" and data:
                oldest = int(data[0][0])
                day_ms = 24 * 60 * 60 * 1000

                for page in range(2):
                    end_ms = oldest - page * 90 * day_ms
                    start_ms = end_ms - 90 * day_ms

                    history_params = {
                        "category": category,
                        "symbol": symbol,
                        "interval": interval,
                        "startTime": str(start_ms),
                        "endTime": str(end_ms),
                        "limit": "100",
                        "type": "market"
                    }

                    older = request_data(
                        HISTORY_CANDLES_URL, history_params
                    )
                    data.extend(older)

            now_ms = int(time.time() * 1000)
            unique = {}

            for c in data:
                timestamp = int(c[0])

                if timestamp + duration > now_ms:
                    continue

                unique[timestamp] = {
                    "open": float(c[1]),
                    "high": float(c[2]),
                    "low": float(c[3]),
                    "close": float(c[4]),
                    "volume": float(c[5])
                }

            candles = [
                unique[t] for t in sorted(unique)
            ]

            if len(candles) < LIMIT:
                raise ValueError(
                    f"Only {len(candles)} closed candles received; "
                    f"{LIMIT} required"
                )

            return candles[-LIMIT:]

        except (requests.RequestException, ValueError, KeyError, IndexError) as error:
            if attempt == MAX_RETRIES - 1:
                raise

            print(
                f"Retry {attempt + 1}/{MAX_RETRIES}:",
                symbol, interval, str(error)[:120]
            )
            time.sleep(2 * (attempt + 1))



def ema(values, period):
    if len(values) < period:
        return None

    result = sum(values[:period]) / period
    alpha = 2 / (period + 1)

    for value in values[period:]:
        result = alpha * value + (1 - alpha) * result

    return result


def rsi(values, period=14):
    changes = [
        values[i] - values[i - 1]
        for i in range(1, len(values))
    ]

    gains = [max(x, 0) for x in changes]
    losses = [max(-x, 0) for x in changes]

    if len(gains) < period:
        return None

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    for i in range(period, len(gains)):
        avg_gain = (
            avg_gain * (period - 1) + gains[i]
        ) / period

        avg_loss = (
            avg_loss * (period - 1) + losses[i]
        ) / period

    if avg_loss == 0:
        return 100

    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))


def atr(candles, period=14):
    trs = []

    for i in range(1, len(candles)):
        current = candles[i]
        previous = candles[i - 1]

        tr = max(
            current["high"] - current["low"],
            abs(current["high"] - previous["close"]),
            abs(current["low"] - previous["close"])
        )
        trs.append(tr)

    if len(trs) < period:
        return None

    value = sum(trs[:period]) / period

    for tr in trs[period:]:
        value = (
            value * (period - 1) + tr
        ) / period

    return value


def analyze_timeframe(symbol, interval, market):
    candles = get_candles(symbol, interval, market)

    if len(candles) < 205:
        return None

    closes = [c["close"] for c in candles]
    volumes = [c["volume"] for c in candles]

    price = closes[-1]
    e20 = ema(closes, 20)
    e50 = ema(closes, 50)
    e200 = ema(closes, 200)
    strength = rsi(closes)
    volatility = atr(candles)

    avg_volume = sum(volumes[-21:-1]) / 20
    relative_volume = (
        volumes[-1] / avg_volume if avg_volume > 0 else 0
    )

    macd_line = ema(closes, 12) - ema(closes, 26)
    previous_macd = (
        ema(closes[:-1], 12) - ema(closes[:-1], 26)
    )

    direction = "NEUTRAL"

    if price > e20 > e50 > e200 and macd_line > previous_macd:
        direction = "BUY"

    elif price < e20 < e50 < e200 and macd_line < previous_macd:
        direction = "SELL"

    return {
        "price": price,
        "ema20": e20,
        "ema50": e50,
        "ema200": e200,
        "rsi": strength,
        "atr": volatility,
        "volume": relative_volume,
        "direction": direction,
        "candles": candles
    }


def analyze_market(symbol, market="SPOT"):
    results = {}

    for timeframe in TIMEFRAMES:
        results[timeframe] = analyze_timeframe(
            symbol, timeframe, market
        )

        if results[timeframe] is None:
            return None

    directions = [
        results[tf]["direction"] for tf in TIMEFRAMES
    ]

    price = results["15m"]["price"]
    strength = results["15m"]["rsi"]
    volatility = results["15m"]["atr"]
    relative_volume = results["15m"]["volume"]
    candles = results["15m"]["candles"]

    if not volatility or volatility <= 0:
        return None

    signal = None

    if all(d == "BUY" for d in directions):
        if 50 < strength < 70 and relative_volume >= 1.5:
            signal = "BUY"

    elif all(d == "SELL" for d in directions):
        if 30 < strength < 50 and relative_volume >= 1.5:
            signal = "SELL"

    if signal is None:
        return {
            "symbol": symbol,
            "market": market,
            "signal": None,
            "reason": "تأیید چهار تایم‌فریم وجود ندارد"
        }

    previous = candles[-21:-1]
    resistance = max(c["high"] for c in previous)
    support = min(c["low"] for c in previous)

    if signal == "BUY" and price <= resistance:
        return None

    if signal == "SELL" and price >= support:
        return None

    if signal == "BUY":
        stop = price - 1.5 * volatility
        risk = price - stop
        targets = [
            price + risk,
            price + 2 * risk,
            price + 3 * risk
        ]

    else:
        stop = price + 1.5 * volatility
        risk = stop - price
        targets = [
            price - risk,
            price - 2 * risk,
            price - 3 * risk
        ]

    return {
        "symbol": symbol,
        "market": market,
        "signal": signal,
        "entry": price,
        "stop": stop,
        "targets": targets,
        "rsi": strength,
        "volume": relative_volume,
        "timeframes": directions
    }


if __name__ == "__main__":
    for market in ["SPOT", "FUTURES"]:
        print("\n==========", market, "==========")

        try:
            result = analyze_market("BTCUSDT", market)

            if result is None:
                print("No valid signal")

            elif result["signal"] is None:
                print(result["reason"])

            else:
                print("SYMBOL:", result["symbol"])
                print("SIGNAL:", result["signal"])
                print("ENTRY:", result["entry"])
                print("STOP LOSS:", result["stop"])
                print("TARGETS:", result["targets"])
                print("RSI:", round(result["rsi"], 2))
                print("RELATIVE VOLUME:", round(result["volume"], 2))
                print("TIMEFRAMES:", result["timeframes"])

        except Exception as error:
            print("ERROR:", error)
