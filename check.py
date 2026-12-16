"""Диагностика источников курсов банков. Ничего не публикует."""
import re, requests
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126 Safari/537.36"}
for url in ("https://www.spot.uz/ru/currency/usd/", "https://www.spot.uz/ru/currency/rub/", "https://zamin.uz/ru/currency/",
            "https://bank.uz/currency", "https://bank.uz/currency/dollar-ssha", "https://www.gazeta.uz/ru/currency/"):
    try:
        r = requests.get(url, headers=UA, timeout=25)
        t = r.text
        print("PAGE", r.status_code, len(t), url)
        for kw in ("Asakabank", "Асака", "Xalq", "Халқ", "Agrobank", "Kapitalbank"):
            i = t.find(kw)
            if i >= 0:
                print("  KW", kw, "|", re.sub(r"\s+", " ", t[max(0, i - 350): i + 450]))
                break
        print("  COUNTS", {k: t.count(k) for k in ("<tr", "bank", "Bank", "banki", "application/json", "__NEXT_DATA__", "api/")})
        m = re.findall(r'https?://[^"\' ]*api[^"\' ]*', t)[:5]
        print("  APIS", m)
    except Exception as ex:
        print("PAGE ERR", str(ex)[:100], url)
