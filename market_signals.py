
import time
from scanner_v2 import scan_all_markets
from analysis_v2 import analyze_market

MAX_COINS = 40
DELAY = 0.15

STABLES = {
    "USDC", "BUSD", "FDUSD", "TUSD", "USDP",
    "DAI", "USDE", "USD1", "EUR", "USDS"
}


def is_valid_symbol(symbol):
    base = symbol[:-4] if symbol.endswith("USDT") else symbol
    return base not in STABLES


def run_scan():
    markets = scan_all_markets()
    total_signals = 0

    for market_name in ["spot", "futures"]:
        coins = markets[market_name]
        market_type = market_name.upper()

        coins = [
            coin for coin in coins
            if is_valid_symbol(coin["symbol"])
        ]

        # ابتدا ارزهای با حجم بالاتر
        coins = coins[:MAX_COINS]

        print(f"\n===== {market_type} =====")
        print("Coins to analyze:", len(coins))

        for index, coin in enumerate(coins, 1):
            symbol = coin["symbol"]

            try:
                result = analyze_market(symbol, market_type)

                if result and result.get("signal"):
                    total_signals += 1

                    print("\n------------------------")
                    print("SIGNAL:", result["signal"])
                    print("MARKET:", market_type)
                    print("SYMBOL:", symbol)
                    print("ENTRY:", result["entry"])
                    print("STOP:", result["stop"])
                    print("TARGETS:", result["targets"])
                    print("RSI:", round(result["rsi"], 2))
                    print(
                        "RELATIVE VOLUME:",
                        round(result["volume"], 2)
                    )

                elif index % 10 == 0:
                    print(f"Checked {index}/{len(coins)}")

            except Exception as error:
                print(symbol, "ERROR:", str(error)[:120])

            time.sleep(DELAY)

    print("\n========================")
    print("SCAN FINISHED")
    print("TOTAL SIGNALS:", total_signals)


if __name__ == "__main__":
    try:
        run_scan()
    except KeyboardInterrupt:
        print("\nScan stopped by user.")
    except Exception as error:
        print("SCAN ERROR:", error)
