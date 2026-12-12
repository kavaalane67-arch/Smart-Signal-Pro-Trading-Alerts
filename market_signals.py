import time
from scanner_v2 import scan_all_markets
from analysis_v2 import analyze_market
from telegram_alerts import send_message

MAX_COINS = 40
DELAY = 0.15

STABLES = {
    "USDC", "BUSD", "FDUSD", "TUSD", "USDP",
    "DAI", "USDE", "USD1", "EUR", "USDS"
}


def is_valid_symbol(symbol):
    base = symbol[:-4] if symbol.endswith("USDT") else symbol
    return base not in STABLES


def format_signal(result):
    targets = result["targets"]

    return (
        "🚨 SMART SIGNAL PRO\n\n"
        f"📊 Market: {result['market']}\n"
        f"🪙 Symbol: {result['symbol']}\n"
        f"📍 Signal: {result['signal']}\n\n"
        f"Entry: {result['entry']:.8g}\n"
        f"Stop Loss: {result['stop']:.8g}\n"
        f"Target 1: {targets[0]:.8g}\n"
        f"Target 2: {targets[1]:.8g}\n"
        f"Target 3: {targets[2]:.8g}\n\n"
        f"RSI: {result['rsi']:.2f}\n"
        f"Relative Volume: {result['volume']:.2f}x\n"
        f"Timeframes: {result['timeframes']}\n\n"
        "⚠️ Automated technical analysis; not guaranteed."
    )


def run_scan():
    markets = scan_all_markets()
    total_signals = 0
    signals = []

    for market_name in ["spot", "futures"]:
        coins = markets[market_name]
        market_type = market_name.upper()

        coins = [
            coin for coin in coins
            if is_valid_symbol(coin["symbol"])
        ][:MAX_COINS]

        print(f"\n===== {market_type} =====")
        print("Coins to analyze:", len(coins))

        for index, coin in enumerate(coins, 1):
            symbol = coin["symbol"]

            try:
                result = analyze_market(symbol, market_type)

                if result and result.get("signal"):
                    total_signals += 1
                    message = format_signal(result)
                    signals.append(message)

                    print(message)

                elif index % 10 == 0:
                    print(f"Checked {index}/{len(coins)}")

            except Exception as error:
                print(symbol, "ERROR:", str(error)[:120])

            time.sleep(DELAY)

    if signals:
        for message in signals:
            send_message(message)
    else:
        send_message(
            "🔎 SMART SIGNAL PRO\n\n"
            "اسکن بازار به پایان رسید.\n"
            "در این نوبت سیگنال معتبری پیدا نشد."
        )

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
        raise
