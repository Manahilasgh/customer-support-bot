"""Shows which model ids your LLM provider currently offers:  python -m scripts.list_models"""
import os

import httpx
from dotenv import load_dotenv

load_dotenv()
base = os.environ.get("LLM_BASE_URL", "https://api.groq.com/openai/v1").rstrip("/")
resp = httpx.get(f"{base}/models", headers={"Authorization": f"Bearer {os.environ['LLM_API_KEY']}"}, timeout=30)
print("HTTP", resp.status_code)
if resp.status_code == 200:
    for m in sorted(resp.json()["data"], key=lambda m: m["id"]):
        print(" ", m["id"])
else:
    print("Check LLM_API_KEY and LLM_BASE_URL in .env")
