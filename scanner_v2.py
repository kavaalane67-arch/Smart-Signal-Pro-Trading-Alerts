import requests

SPOT_URL = "https://api.binance.com/api/v3"
FUTURES_URL = "https://fapi.binance.com/fapi/v1"

MIN_VOLUME = 2_000_000
TIMEOUT = 30


def fetch(url):
    response = requests.get(url, timeout=TIMEOUT)
    response.raise_for_status()
    return response.json()


def get_spot_markets():
    exchange = fetch(f"{SPOT_URL}/exchangeInfo")
    tickers = fetch(f"{SPOT_URL}/ticker/24hr")

    active = {
        item["symbol"]
        for item in exchange["symbols"]
        if item["status"] == "TRADING"
        and item["quoteAsset"] == "USDT"
        and item["isSpotTradingAllowed"]
    }

    return filter_markets(tickers, active, "SPOT")


def get_futures_markets():
    exchange = fetch(f"{FUTURES_URL}/exchangeInfo")
    tickers = fetch(f"{FUTURES_URL}/ticker/24hr")

    active = {
        item["symbol"]
        for item in exchange["symbols"]
        if item["status"] == "TRADING"
        and item["quoteAsset"] == "USDT"
        and item["contractType"] == "PERPETUAL"
    }

    return filter_markets(tickers, active, "FUTURES")


def filter_markets(tickers, active, market_type):
    results = []

    for item in tickers:
        symbol = item.get("symbol", "")

        if symbol not in active:
            continue

        if any(x in symbol for x in ["UPUSDT", "DOWNUSDT"]):
            continue

        volume = float(item.get("quoteVolume", 0))
        price = float(item.get("lastPrice", 0))
        change = float(item.get("priceChangePercent", 0))

        if volume < MIN_VOLUME or price <= 0:
            continue

        results.append({
            "symbol": symbol,
            "market": market_type,
            "price": price,
            "volume": volume,
            "change": change
        })

    results.sort(key=lambda x: x["volume"], reverse=True)

    return results


def scan_all_markets():
    return {
        "spot": get_spot_markets(),
        "futures": get_futures_markets()
    }


if __name__ == "__main__":
    try:
        markets = scan_all_markets()

        print("\n--- SMART SIGNAL PRO V2 ---")

        for market, coins in markets.items():
            print(f"\n{market.upper()} | FOUND: {len(coins)}")

            for coin in coins[:10]:
                print(
                    coin["symbol"],
                    "PRICE:", coin["price"],
                    "CHANGE:", round(coin["change"], 2),
                    "%",
                    "VOLUME:", round(coin["volume"])
                )

    except Exception as error:
        print("ERROR:", error)
