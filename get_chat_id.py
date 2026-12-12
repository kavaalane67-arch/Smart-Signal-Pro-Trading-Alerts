import requests
from getpass import getpass

token = getpass("Enter bot token: ")

url = f"https://api.telegram.org/bot{token}/getUpdates"
data = requests.get(url, timeout=20).json()

if data.get("ok"):
    messages = data.get("result", [])
    if messages:
        print("Your CHAT_ID:", messages[-1]["message"]["chat"]["id"])
    else:
        print("No message found. Send /start to your bot again.")
else:
    print("Token or Telegram API error.")

