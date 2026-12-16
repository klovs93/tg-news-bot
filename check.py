"""Диагностика источника цен на золотые слитки (cbu.uz). Ничего не публикует."""
import re, html, requests
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126 Safari/537.36"}
r = requests.get("https://cbu.uz/uz/banknotes-coins/gold-bars/prices/", headers=UA, timeout=30)
t = r.text
print("PAGE", r.status_code, len(t))
i = t.find("Sotish narxi")
print("AROUND", re.sub(r"\s+", " ", t[max(0, i - 1500): i + 300]))
for n, m in enumerate(re.finditer(r"<table.*?</table>", t, re.S)):
    block = m.group(0)
    rows = [[html.unescape(re.sub(r"<[^>]+>", " ", c)).strip() for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row, re.S)]
            for row in re.findall(r"<tr.*?</tr>", block, re.S)]
    print("TABLE", n, len(rows), "attrs:", block[:160].split(">")[0])
    for row in rows[:14]:
        print("  ROW", [re.sub(r"\s+", " ", c) for c in row])
for m in list(re.finditer(r"\d{2}\.\d{2}\.\d{4}", t))[:6]:
    print("DATE", re.sub(r"\s+", " ", t[max(0, m.start() - 120): m.start() + 60]))
