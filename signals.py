import requests
from scanner import get_market_data

BASE_URL = "https://api.binance.com/api/v3"

def get_klines(symbol):
    url = f"{BASE_URL}/klines"
    params = {"symbol": symbol, "interval": "15m", "limit": 100}
    r = requests.get(url, params=params, timeout=20)
    r.raise_for_status()
    return r.json()

def ema(values, period):
    result = values[0]
    alpha = 2 / (period + 1)
    for value in values[1:]:
        result = value * alpha + result * (1 - alpha)
    return result

def rsi(values, period=14):
    changes = [values[i] - values[i-1] for i in range(1, len(values))]
    gains = [max(x, 0) for x in changes]
    losses = [max(-x, 0) for x in changes]
    avg_gain = sum(gains[-period:]) / period
    avg_loss = sum(losses[-period:]) / period
    if avg_loss == 0:
        return 100
    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))

def analyze(symbol):
    candles = get_klines(symbol)
    closes = [float(c[4]) for c in candles[:-1]]
    volumes = [float(c[5]) for c in candles[:-1]]

    if len(closes) < 51:
        return None

    last = closes[-1]
    ema20 = ema(closes[-60:], 20)
    ema50 = ema(closes[-60:], 50)
    strength = rsi(closes)

    avg_volume = sum(volumes[-21:-1]) / 20
    volume_ok = volumes[-1] >= avg_volume * 1.5

    if last > ema20 > ema50 and 50 < strength < 68 and volume_ok:
        return "BUY", strength

    if last < ema20 < ema50 and 32 < strength < 50 and volume_ok:
        return "SELL", strength

    return None

if __name__ == "__main__":
    coins = get_market_data()
    print("\n--- SMART SIGNAL PRO ---")

    for coin in coins[:10]:
        try:
            result = analyze(coin["symbol"])
            if result:
                print(coin["symbol"], result[0], "RSI:", round(result[1], 2))
        except Exception as error:
            print(coin["symbol"], "Error:", error)
