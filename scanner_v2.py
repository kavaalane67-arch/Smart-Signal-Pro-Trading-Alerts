import requests

BASE_URL = "https://api.bitget.com"
TICKERS_URL = f"{BASE_URL}/api/v3/market/tickers"

MIN_VOLUME = 2_000_000
TIMEOUT = 30


def fetch_tickers(category):
    response = requests.get(
        TICKERS_URL,
        params={"category": category},
        timeout=TIMEOUT
    )
    response.raise_for_status()
    result = response.json()

    if result.get("code") != "00000":
        raise RuntimeError(
            f"Bitget API error: {result.get('code')} {result.get('msg')}"
        )

    data = result.get("data")
    if not isinstance(data, list):
        raise RuntimeError("Invalid Bitget ticker response")

    return data


def get_markets(category, market_type):
    tickers = fetch_tickers(category)
    results = []

    excluded = (
        "UPUSDT", "DOWNUSDT", "BULLUSDT", "BEARUSDT"
    )

    for item in tickers:
        symbol = item.get("symbol", "")

        if not symbol.endswith("USDT"):
            continue

        if any(x in symbol for x in excluded):
            continue

        price = float(item.get("lastPrice") or 0)
        volume = float(item.get("turnover24h") or 0)
        change = float(item.get("price24hPcnt") or 0) * 100

        if price <= 0 or volume < MIN_VOLUME:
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


def get_spot_markets():
    return get_markets("SPOT", "SPOT")


def get_futures_markets():
    return get_markets("USDT-FUTURES", "FUTURES")


def scan_all_markets():
    return {
        "spot": get_spot_markets(),
        "futures": get_futures_markets()
    }


if __name__ == "__main__":
    markets = scan_all_markets()

    for market, coins in markets.items():
        print(f"\n{market.upper()} | FOUND: {len(coins)}")
        for coin in coins[:10]:
            print(
                coin["symbol"],
                "PRICE:", coin["price"],
                "CHANGE:", round(coin["change"], 2),
                "%",
                "TURNOVER:", round(coin["volume"])
            )
