import requests

BASE_URL = "https://api.binance.com/api/v3"

def get_market_data():
    url = f"{BASE_URL}/ticker/24hr"
    response = requests.get(url, timeout=20)
    response.raise_for_status()

    markets = response.json()
    results = []

    for coin in markets:
        symbol = coin.get("symbol", "")

        if not symbol.endswith("USDT"):
            continue

        if any(x in symbol for x in ["UPUSDT", "DOWNUSDT"]):
            continue

        volume = float(coin.get("quoteVolume", 0))
        change = float(coin.get("priceChangePercent", 0))
        price = float(coin.get("lastPrice", 0))

        if volume >= 2_000_000 and abs(change) >= 3:
            results.append({
                "symbol": symbol,
                "price": price,
                "change": change,
                "volume": volume
            })

    results.sort(key=lambda x: abs(x["change"]), reverse=True)
    return results[:25]


if __name__ == "__main__":
    try:
        coins = get_market_data()

        print("\n--- SMART SIGNAL PRO ---")

        for coin in coins:
            print(
                coin["symbol"],
                "Price:", coin["price"],
                "Change:", round(coin["change"], 2), "%",
                "Volume:", round(coin["volume"])
            )

        print("\nCoins found:", len(coins))

    except Exception as error:
        print("Error:", error)
