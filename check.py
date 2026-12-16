"""Диагностика: доступность моделей ИИ и новостных лент. Ничего не публикует."""
import os, requests, yaml, feedparser
key = os.environ.get("ANTHROPIC_API_KEY", "")
for model in ("claude-haiku-5-5", "claude-sonnet-5-5"):
    r = requests.post("https://api.anthropic.com/v1/messages",
                      headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                      json={"model": model, "max_tokens": 20, "messages": [{"role": "user", "content": "ping"}]}, timeout=60)
    print("MODEL", model, r.status_code, r.text[:300].replace("\n", " "))
cfg = yaml.safe_load(open("config.yaml", encoding="utf-8"))
for ch in cfg["channels"]:
    for url in ch.get("feeds") or []:
        try:
            r = requests.get(url, headers={"User-Agent": "Mozilla/5.0 (compatible; tg-news-bot/1.0)"}, timeout=20)
            n = len(feedparser.parse(r.content).entries)
            print("FEED", ch["name"], r.status_code, n, url)
        except Exception as ex:
            print("FEED", ch["name"], "ERR", str(ex)[:80], url)
for url in ("https://cbu.uz/uz/arkhiv-kursov-valyut/json/", "https://api.coingecko.com/api/v3/ping"):
    try:
        print("API", requests.get(url, timeout=20).status_code, url)
    except Exception as ex:
        print("API ERR", str(ex)[:80], url)
