import os
import requests
from dotenv import load_dotenv

load_dotenv(os.path.expanduser("~/smart_signal_pro/.env"), override=True)

token = os.getenv("BOT_TOKEN", "").strip()
chat_id = os.getenv("CHAT_ID", "").strip()

url = f"https://api.telegram.org/bot{token}/sendMessage"

response = requests.post(url, data={
    "chat_id": chat_id,
    "text": "Smart Signal Pro is connected! 🚀"
}, timeout=20)

print(response.status_code)
print(response.json())

