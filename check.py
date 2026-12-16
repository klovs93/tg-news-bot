"""Диагностика источника курсов банков (spot.uz). Ничего не публикует."""
import re, html, requests
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126 Safari/537.36"}
t = requests.get("https://www.spot.uz/ru/currency/usd/", headers=UA, timeout=25).text
pos = [m.start() for m in re.finditer(r"<table", t)]
print("TABLES", len(pos))
for n, p in enumerate(pos):
    end = t.find("</table>", p)
    block = t[p:end]
    rows = re.findall(r'<td class="bank-name">(.*?)</td>\s*<td class="sale value">(.*?)</td>\s*<td class="purchase value">(.*?)</td>', block, re.S)
    before = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", t[max(0, p - 700):p]))[-260:]
    attrs = t[p:p + 200].split(">")[0]
    print("TABLE", n, "rows", len(rows), "| attrs:", attrs, "| before:", before)
    print("  ROWS", [(html.unescape(re.sub(r"<[^>]+>", "", a)).strip(), html.unescape(b).replace("\xa0", " "), html.unescape(c).replace("\xa0", " ")) for a, b, c in rows])
for kw in ("Обновлено", "обновл", "data-currency", "currency-tab", "tab-pane"):
    for m in list(re.finditer(kw, t))[:3]:
        print("KW", kw, "|", re.sub(r"\s+", " ", t[max(0, m.start() - 150): m.start() + 250]))
