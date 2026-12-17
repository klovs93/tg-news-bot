#!/usr/bin/env python3
"""Новостной бот для Telegram-каналов (ИТ / ИБ / кибербезопасность).

Каждые N минут проверяет RSS-источники, берёт свежую новость, просит ИИ
написать короткий пост (RU + UZ) и публикует его в канал с картинкой.
"""
import hashlib
import html
import json
import logging
import os
import re
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import feedparser
import requests
import yaml

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("newsbot")

BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
AI_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
AI_MODEL = os.environ.get("AI_MODEL", "claude-haiku-5-5")
DRY_RUN = os.environ.get("DRY_RUN", "0") == "1"
CONFIG_PATH = os.environ.get("CONFIG_PATH", "config.yaml")
DB_PATH = os.environ.get("DB_PATH", "data/state.db")
UA = {"User-Agent": "Mozilla/5.0 (compatible; tg-news-bot/1.0)"}

LANG_NAMES = {"ru": "русский", "uz": "узбекский (латиница)"}
FLAGS = {"ru": "🇷🇺", "uz": "🇺🇿"}


# ---------- состояние ----------
def db_open():
    os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
    db = sqlite3.connect(DB_PATH)
    db.execute("CREATE TABLE IF NOT EXISTS seen (key TEXT PRIMARY KEY, ts TEXT)")
    db.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, val TEXT)")
    db.execute("CREATE TABLE IF NOT EXISTS posted (channel TEXT, title TEXT, ts TEXT)")
    db.execute("CREATE TABLE IF NOT EXISTS drafts (id INTEGER PRIMARY KEY AUTOINCREMENT, channel TEXT, "
               "text TEXT, title TEXT, status TEXT, ts TEXT)")
    return db


def recent_titles(db, channel, n=40):
    rows = db.execute("SELECT title FROM posted WHERE channel=? ORDER BY ts DESC LIMIT ?",
                      (channel, n)).fetchall()
    return [r[0] for r in rows]


def remember_post(db, channel, title):
    db.execute("INSERT INTO posted VALUES (?,?,?)",
               (channel, title, datetime.now(timezone.utc).isoformat()))
    db.commit()


def stems(title):
    """Грубые «корни» слов заголовка: первые 5 букв слов длиной от 5 знаков."""
    t = re.sub(r"[‘’ʻʼ`']", "", (title or "").lower())
    return {w[:5] for w in re.findall(r"[^\W\d_]{5,}", t)}


def looks_like_repeat(title, recent):
    """True, если заголовок слишком похож на один из недавних (та же новость из другого источника)."""
    a = stems(title)
    if len(a) < 2:
        return False
    for old in recent:
        b = stems(old)
        common = len(a & b)
        if common >= 3 or (common >= 2 and common >= 0.6 * min(len(a), len(b))):
            return True
    return False


def norm_title(t):
    return re.sub(r"[^\w]+", " ", (t or "").lower()).strip()


def keys_for(entry):
    link = (entry.get("link") or "").split("?utm")[0].rstrip("/")
    return [
        "u:" + hashlib.sha1(link.encode()).hexdigest(),
        "t:" + hashlib.sha1(norm_title(entry.get("title")).encode()).hexdigest(),
    ]


def is_seen(db, entry):
    ks = keys_for(entry)
    q = "SELECT 1 FROM seen WHERE key IN (%s)" % ",".join("?" * len(ks))
    return db.execute(q, ks).fetchone() is not None


def mark_seen(db, entry):
    now = datetime.now(timezone.utc).isoformat()
    for k in keys_for(entry):
        db.execute("INSERT OR IGNORE INTO seen VALUES (?,?)", (k, now))
    db.commit()


# ---------- источники ----------
def strip_html(s):
    s = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", s or "", flags=re.S | re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def entry_time(e):
    t = e.get("published_parsed") or e.get("updated_parsed")
    if not t:
        return None
    return datetime(*t[:6], tzinfo=timezone.utc)


def entry_image(e):
    for m in e.get("media_content", []) + e.get("media_thumbnail", []):
        if m.get("url"):
            return m["url"]
    for enc in e.get("enclosures", []):
        if (enc.get("type") or "").startswith("image") and enc.get("href"):
            return enc["href"]
    raw = e.get("summary", "") + "".join(c.get("value", "") for c in e.get("content", []))
    m = re.search(r'<img[^>]+src=["\']([^"\']+)', raw)
    return m.group(1) if m else None


def og_image(url):
    try:
        r = requests.get(url, headers=UA, timeout=15)
        for pat in (
            r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)',
            r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']',
            r'<meta[^>]+name=["\']twitter:image["\'][^>]+content=["\']([^"\']+)',
        ):
            m = re.search(pat, r.text[:300000], flags=re.I)
            if m:
                return html.unescape(m.group(1))
    except Exception as ex:
        log.warning("og:image не получен %s: %s", url, ex)
    return None


def fetch_feed(url):
    try:
        r = requests.get(url, headers=UA, timeout=20)
        r.raise_for_status()
        return feedparser.parse(r.content).entries
    except Exception as ex:
        log.warning("Источник недоступен %s: %s", url, ex)
        return []


def collect(feeds, max_age_h):
    limit = datetime.now(timezone.utc) - timedelta(hours=max_age_h)
    items = []
    for url in feeds:
        for e in fetch_feed(url)[:30]:
            if not e.get("link") or not e.get("title"):
                continue
            ts = entry_time(e)
            if ts and ts < limit:
                continue
            items.append((ts or datetime.now(timezone.utc), e))
    items.sort(key=lambda x: x[0], reverse=True)
    return [e for _, e in items]


# ---------- ИИ ----------
PROMPT = """Ты редактор Telegram-канала «{channel}». Тематика: {topic}.
Ниже новость из источника. Напиши по ней короткий пост СВОИМИ словами (не копируй фразы источника).

Требования к посту на каждом языке:
- первая строка: цепляющий заголовок до 70 знаков, без кликбейта и без вранья;
- затем body: 2-3 коротких предложения о том, что случилось;
- всего не больше {limit} знаков на один язык;{why_rule}
- только факты из новости, ничего не выдумывай; без хэштегов и без ссылок.

Языки: {langs}.
Также оцени интерес новости для аудитории канала от 1 до 10 ({score_hint}).
{style}

Также дай hashtags: 2-3 хештега по теме именно этой новости (название продукта, тип угрозы или технология), латиницей или кириллицей, одним словом без пробелов и без знака #.

Верни результат через инструмент post (поля: score, emoji, hashtags и по одному блоку на каждый язык: {fields}).

{recent}
Новость:
Заголовок: {title}
Текст: {text}
"""


def ai_post(channel, entry, langs, recent=()):
    text = strip_html(entry.get("summary", ""))[:2000]
    why = bool(channel.get("why_line"))
    limit = (300 if why else 380) if len(langs) > 1 else 650
    fields = ", ".join(langs)
    prompt = PROMPT.format(
        channel=channel["name"], topic=channel.get("topic", ""), limit=limit,
        langs=", ".join(LANG_NAMES[l] for l in langs), fields=fields,
        title=entry["title"], text=text or "(только заголовок)",
        recent=("Уже опубликовано в канале (заголовки):\n" + "\n".join("- " + t for t in recent) +
                "\nЕсли эта новость о том же событии, что и одна из уже опубликованных (даже из другого источника "
                "или с новыми деталями), верни duplicate=true. Иначе duplicate=false.\n") if recent else "",
        score_hint=channel.get("score_hint") or "10 = крупный взлом, важная уязвимость, громкий релиз; 1 = реклама, вебинар, пресс-релиз",
        why_rule=("\n- отдельно поле why: одна фраза до 110 знаков — почему это важно читателю или что ему стоит сделать (обновиться, проверить настройки и т.п.); только то, что следует из новости." if why else ""),
        style=("Особые требования этого канала: " + channel["style"]) if channel.get("style") else "",
    )
    bprops = {"title": {"type": "string"}, "body": {"type": "string"}}
    if why:
        bprops["why"] = {"type": "string"}
    block = {"type": "object", "properties": bprops, "required": list(bprops)}
    props = {"score": {"type": "integer"}, "emoji": {"type": "string"},
             "hashtags": {"type": "array", "items": {"type": "string"}},
             "duplicate": {"type": "boolean"}}
    props.update({l: block for l in langs})
    tool = {"name": "post", "description": "Готовый пост для канала",
            "input_schema": {"type": "object", "properties": props,
                             "required": ["score", "emoji"] + list(langs)}}
    r = requests.post(
        "https://api.anthropic.com/v1/messages",
        headers={"x-api-key": AI_KEY, "anthropic-version": "2023-06-01",
                 "content-type": "application/json"},
        json={"model": AI_MODEL, "max_tokens": 1500,
              "tools": [tool], "tool_choice": {"type": "tool", "name": "post"},
              "messages": [{"role": "user", "content": prompt}]},
        timeout=90,
    )
    if not r.ok:
        raise RuntimeError("API %s: %s" % (r.status_code, r.text[:200]))
    for b in r.json()["content"]:
        if b.get("type") == "tool_use":
            post = b["input"]
            if not post.get("duplicate"):
                for l in langs:
                    p = post.get(l) or {}
                    if not (p.get("title") or "").strip() or not (p.get("body") or "").strip():
                        raise ValueError("ИИ вернул пустой текст (%s)" % l)
            return post
    raise ValueError("ИИ не вернул пост")


def plain_post(entry, langs):
    """Запасной вариант без ИИ: заголовок + начало описания."""
    body = strip_html(entry.get("summary", ""))
    if len(body) > 350:
        body = body[:350].rsplit(" ", 1)[0] + "…"
    block = {"title": entry["title"], "body": body}
    return {"score": 10, "emoji": "📰", langs[0]: block}


def build_text(post, entry, channel, langs):
    parts = []
    present = [l for l in langs if isinstance(post.get(l), dict)]
    for l in present:
        p = post[l]
        head = "%s <b>%s</b>" % (
            FLAGS[l] if len(present) > 1 else html.escape(post.get("emoji") or "📰"),
            html.escape(p.get("title", "").strip()),
        )
        text = head + "\n" + html.escape(p.get("body", "").strip())
        if (p.get("why") or "").strip():
            text += "\n💡 <i>%s</i>" % html.escape(p["why"].strip())
        parts.append(text)
    src = re.sub(r"^www\.", "", re.sub(r"^https?://([^/]+).*", r"\1", entry["link"]))
    tail = '🔗 <a href="%s">%s: %s</a>' % (html.escape(entry["link"], quote=True),
                                          html.escape(channel.get("source_label", "Источник")), html.escape(src))
    tags = []
    for t in post.get("hashtags") or []:
        t = re.sub(r"[^\w]", "", str(t))
        if t and not t.isdigit() and ("#" + t) not in tags:
            tags.append("#" + t)
    tags = " ".join(tags[:3]) or channel.get("hashtags") or ""
    if tags:
        tail += "\n" + html.escape(tags)
    if channel.get("footer"):
        tail += "\n\n<i>%s</i>" % html.escape(channel["footer"])
    return "\n\n".join(parts + [tail])


# ---------- Telegram ----------
def tg(method, payload):
    if DRY_RUN:
        log.info("[DRY_RUN] %s -> %s\n%s", method, payload.get("chat_id"),
                 payload.get("caption") or payload.get("text") or payload)
        return True
    r = requests.post("https://api.telegram.org/bot%s/%s" % (BOT_TOKEN, method),
                      json=payload, timeout=60)
    if r.status_code == 429:
        time.sleep(r.json().get("parameters", {}).get("retry_after", 30) + 1)
        r = requests.post("https://api.telegram.org/bot%s/%s" % (BOT_TOKEN, method),
                          json=payload, timeout=60)
    if not r.ok:
        log.warning("Telegram %s: %s", method, r.text[:300])
    return r.ok


def tg_photo_file(chat_id, path, caption):
    if DRY_RUN:
        log.info("[DRY_RUN] sendPhoto(file %s) -> %s\n%s", path, chat_id, caption)
        return True
    with open(path, "rb") as f:
        r = requests.post("https://api.telegram.org/bot%s/sendPhoto" % BOT_TOKEN,
                          data={"chat_id": chat_id, "caption": caption, "parse_mode": "HTML"},
                          files={"photo": f}, timeout=90)
    if not r.ok:
        log.warning("Telegram sendPhoto(file): %s", r.text[:300])
    return r.ok


def tg_album(chat_id, paths, caption):
    """Несколько картинок одним постом; подпись у первой."""
    if DRY_RUN:
        log.info("[DRY_RUN] album %s -> %s\n%s", paths, chat_id, caption)
        return True
    if len(paths) == 1:
        return tg_photo_file(chat_id, paths[0], caption)
    media, files = [], {}
    for i, p in enumerate(paths):
        item = {"type": "photo", "media": "attach://p%d" % i}
        if i == 0:
            item.update({"caption": caption, "parse_mode": "HTML"})
        media.append(item)
        files["p%d" % i] = open(p, "rb")
    try:
        r = requests.post("https://api.telegram.org/bot%s/sendMediaGroup" % BOT_TOKEN,
                          data={"chat_id": chat_id, "media": json.dumps(media)}, files=files, timeout=120)
    finally:
        for f in files.values():
            f.close()
    if not r.ok:
        log.warning("Telegram sendMediaGroup: %s", r.text[:300])
    return r.ok


def publish(chat_id, text, image, default_image=None):
    if not image and default_image and os.path.exists(default_image) and len(strip_html(text)) <= 1000:
        if tg_photo_file(chat_id, default_image, text):
            return True
    if image and len(strip_html(text)) <= 1000:
        if tg("sendPhoto", {"chat_id": chat_id, "photo": image,
                            "caption": text, "parse_mode": "HTML"}):
            return True
    payload = {"chat_id": chat_id, "text": text, "parse_mode": "HTML"}
    if image:  # длинный текст: картинка как большое превью над текстом
        payload["link_preview_options"] = {"url": image, "prefer_large_media": True,
                                           "show_above_text": True}
    else:
        payload["link_preview_options"] = {"is_disabled": True}
    if tg("sendMessage", payload):
        return True
    payload["link_preview_options"] = {"is_disabled": True}
    return tg("sendMessage", payload)


# ---------- основной цикл ----------
def in_quiet_hours(cfg):
    q = cfg.get("quiet_hours")
    if not q:
        return False
    h = datetime.now(ZoneInfo(cfg.get("timezone", "Asia/Tashkent"))).hour
    a, b = q["from"], q["to"]
    return (a <= h < b) if a < b else (h >= a or h < b)


def process_channel(db, cfg, ch):
    langs = ch.get("languages") or cfg.get("languages") or ["ru"]
    if not ch.get("feeds"):
        return 0
    if ch.get("max_posts_per_day"):
        tz = ZoneInfo(cfg.get("timezone", "Asia/Tashkent"))
        day0 = datetime.now(tz).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
        n = db.execute("SELECT COUNT(*) FROM posted WHERE channel=? AND ts>=?",
                       (ch["name"], day0.isoformat())).fetchone()[0]
        if n >= ch["max_posts_per_day"]:
            return 0
    items = collect(ch["feeds"], cfg.get("max_age_hours", 24))
    fresh = [e for e in items if not is_seen(db, e)]
    first = db.execute("SELECT 1 FROM meta WHERE key=?", ("init:" + ch["name"],)).fetchone() is None
    if first:
        # первый запуск: не заливаем канал старыми новостями, оставляем 1 самую свежую
        for e in fresh[1:]:
            mark_seen(db, e)
        fresh = fresh[:1]
        db.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", ("init:" + ch["name"], "1"))
        db.commit()
    posted = 0
    for e in fresh[: cfg.get("max_candidates_per_cycle", 5)]:
        if posted >= cfg.get("posts_per_cycle", 1):
            break
        try:
            post = ai_post(ch, e, langs, recent_titles(db, ch["name"])) if AI_KEY else plain_post(e, langs)
        except ValueError as ex:
            log.warning("[%s] пропуск, плохой ответ ИИ (%s): %s", ch["name"], ex, e["title"])
            mark_seen(db, e)
            continue
        except Exception as ex:
            # с ключом ИИ сырой пост не публикуем: попробуем эту новость в следующий раз
            log.warning("ИИ не ответил (%s), новость отложена", ex)
            break
        mark_seen(db, e)
        if post.get("duplicate"):
            log.info("[%s] пропуск (повтор темы): %s", ch["name"], e["title"])
            continue
        new_title = (post.get(langs[0]) or {}).get("title") or e["title"]
        if looks_like_repeat(new_title, recent_titles(db, ch["name"], 20)):
            log.info("[%s] пропуск (похоже на недавний пост): %s", ch["name"], new_title)
            continue
        if int(post.get("score", 10)) < cfg.get("min_score", 6):
            log.info("[%s] пропуск (оценка %s): %s", ch["name"], post.get("score"), e["title"])
            continue
        image = entry_image(e) or og_image(e["link"])
        if publish(ch["chat_id"], build_text(post, e, ch, langs), image, ch.get("default_image")):
            posted += 1
            if ch.get("max_posts_per_day"):
                posted = 10 ** 6  # в каналах с дневным лимитом публикуем не больше одной новости за проверку
            remember_post(db, ch["name"], (post.get(langs[0]) or {}).get("title") or e["title"])
            log.info("[%s] опубликовано: %s", ch["name"], e["title"])
    return posted


# ---------- рубрики по расписанию ----------
def meta_get(db, key):
    r = db.execute("SELECT val FROM meta WHERE key=?", (key,)).fetchone()
    return r[0] if r else None


def meta_set(db, key, val):
    db.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (key, str(val)))
    db.commit()


def cards_num(v):
    return "{:,.0f}".format(v).replace(",", " ")


def fmt_num(x):
    return "{:,.2f}".format(x).replace(",", " ").replace(".", ",")


def post_rates(db, ch, remember=True):
    """Официальные курсы Центробанка Узбекистана (cbu.uz)."""
    r = requests.get("https://cbu.uz/uz/arkhiv-kursov-valyut/json/", headers=UA, timeout=30)
    r.raise_for_status()
    data = {d["Ccy"]: d for d in r.json()}
    date = data["USD"]["Date"]
    if remember and meta_get(db, "rates_date:" + ch["name"]) == date:
        log.info("[%s] курсы на %s уже публиковались", ch["name"], date)
        return True
    def chg(d):
        diff = float(d.get("Diff") or 0)
        return ("🔺 +" if diff > 0 else ("🔻 −" if diff < 0 else "▫️ ")) + fmt_num(abs(diff))

    usd = float(data["USD"]["Rate"])
    rows = []
    for code, flag in (("EUR", "🇪🇺"), ("RUB", "🇷🇺"), ("KZT", "🇰🇿"), ("CNY", "🇨🇳")):
        d = data.get(code)
        if d:
            rows.append("%s %s: <b>%s</b>  %s" % (flag, code, fmt_num(float(d["Rate"])), chg(d)))
    text = ("💵 <b>Dollar bugun: %s so‘m</b>  %s\n\n%s\n\n"
            "🧮 100 dollar = <b>%s so‘m</b>\n\n"
            "🇷🇺 Курс ЦБ на %s: доллар %s (%s к прошлому курсу). 100 долларов = %s сум.\n\n"
            '🔗 <a href="https://cbu.uz/uz/arkhiv-kursov-valyut/">Manba: cbu.uz</a> · %s\n#valyuta #kurs'
            % (fmt_num(usd), chg(data["USD"]), "\n".join(rows), cards_num(usd * 100),
               date, fmt_num(usd), chg(data["USD"]).split(" ", 1)[1], cards_num(usd * 100), date))
    if publish(ch["chat_id"], text, None, ch.get("default_image")):
        if remember:
            meta_set(db, "rates_date:" + ch["name"], date)
        log.info("[%s] опубликованы курсы на %s", ch["name"], date)
        return True
    return False


BANK_NAMES = {
    "Алоқабанк": "Aloqabank", "ИнфинБанк": "InFinBank", "Туронбанк": "Turonbank",
    "Универсал банк": "Universalbank", "Ипак Йўли Банк": "Ipak Yo‘li Bank", "NBU": "O‘zmilliybank (NBU)",
    "Агробанк": "Agrobank", "Асакабанк": "Asakabank", "Давр Банк": "Davr Bank", "Ипотека банк": "Ipoteka-bank",
    "КДБ Банк Ўзбекистон": "KDB Bank O‘zbekiston", "Пойтахт банк": "Poytaxt Bank", "Трастбанк": "Trastbank",
    "Узпромстройбанк (SQB)": "SQB (O‘zsanoatqurilishbank)", "Халқ банки": "Xalq banki",
    "Микрокредитбанк": "Mikrokreditbank", "Капиталбанк": "Kapitalbank", "Хамкорбанк": "Hamkorbank",
}
CUR = {
    "usd": {"idx": 0, "ccy": "USD", "emoji": "💵", "uz": "dollar", "ru": "доллара", "tag": "#dollar"},
    "eur": {"idx": 1, "ccy": "EUR", "emoji": "💶", "uz": "yevro", "ru": "евро", "tag": "#yevro"},
    "rub": {"idx": 2, "ccy": "RUB", "emoji": "🇷🇺", "uz": "rubl", "ru": "рубля", "tag": "#rubl"},
}


def to_num(x):
    x = re.sub(r"[^\d.,]", "", html.unescape(x)).replace(",", ".")
    return float(x) if x else None


def fetch_bank_rates(cur):
    """Курсы коммерческих банков со страницы spot.uz: [(банк, покупка, продажа)], время обновления."""
    BR = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126 Safari/537.36"}
    t = requests.get("https://www.spot.uz/ru/currency/usd/", headers=BR, timeout=30).text
    tables = re.findall(r'<table class="exchange-rates exchange-rate-commercial-values".*?</table>', t, re.S)
    if len(tables) < 3:
        raise RuntimeError("на странице курсов изменилась разметка")
    rows = []
    for name, sale, purchase in re.findall(
            r'<td class="bank-name">(.*?)</td>\s*<td class="sale value">(.*?)</td>\s*<td class="purchase value">(.*?)</td>',
            tables[CUR[cur]["idx"]], re.S):
        name = html.unescape(re.sub(r"<[^>]+>", "", name)).strip()
        rows.append((BANK_NAMES.get(name, name), to_num(purchase), to_num(sale)))
    m = re.search(r'Курс в коммерческих банках.*?<time datetime="([^"]+)"', t, re.S)
    upd = datetime.fromisoformat(m.group(1)) if m else None
    return rows, upd


def post_fact(db, ch):
    """Отдельный пост-карточка «Bilasizmi?» с коротким фактом о деньгах."""
    import cards
    facts = [x.strip() for x in open("topics/facts_uz.txt", encoding="utf-8") if x.strip() and not x.startswith("#")]
    idx = int(meta_get(db, "fact_idx:" + ch["name"]) or 0)
    uz, _, ru = facts[idx % len(facts)].partition("||")
    uz, ru = uz.strip(), ru.strip()
    os.makedirs("/tmp/cards", exist_ok=True)
    path = cards.draw_fact("/tmp/cards/fact.png", uz, ru, ch["chat_id"] if str(ch["chat_id"]).startswith("@") else "")
    cap = "🧠 <b>Bilasizmi?</b>\n%s\n\n🇷🇺 %s\n\n#bilasizmi" % (html.escape(uz), html.escape(ru))
    ok = tg_album(ch["chat_id"], [path], cap)
    if ok:
        meta_set(db, "fact_idx:" + ch["name"], idx + 1)
        log.info("[%s] опубликован факт №%d", ch["name"], idx + 1)
    return ok


def post_bank_rates(db, ch, cur):
    import cards
    info = CUR[cur]
    rows, upd = fetch_bank_rates(cur)
    if len(rows) < 5:
        raise RuntimeError("мало банков в таблице")
    r = requests.get("https://cbu.uz/uz/arkhiv-kursov-valyut/json/", headers=UA, timeout=30)
    r.raise_for_status()
    cb = float({d["Ccy"]: d for d in r.json()}[info["ccy"]]["Rate"])
    # лучший курс считаем только среди правдоподобных котировок (без явных выбросов)
    buys = [b for _, b, _ in rows if b and cb * 0.80 <= b <= cb * 1.02]
    sells = [s for _, _, s in rows if s and cb * 0.93 <= s <= cb * 1.25]
    best_buy, best_sell = (max(buys) if buys else None), (min(sells) if sells else None)
    rows.sort(key=lambda x: x[0].lower())
    upd = upd or datetime.now(ZoneInfo("Asia/Tashkent"))
    date_lines = (upd.strftime("%d.%m.%Y"), upd.strftime("%H:%M"))
    per = 16
    pages = [rows[i:i + per] for i in range(0, len(rows), per)]
    os.makedirs("/tmp/cards", exist_ok=True)
    paths = []
    for i, part in enumerate(pages):
        paths.append(cards.draw(
            "/tmp/cards/%s_%d.png" % (cur, i), "Banklarda %s kursi" % info["uz"], "Курс %s в банках, в сумах" % info["ru"],
            date_lines, ("Markaziy bank kursi · Курс ЦБ", fmt_num(cb)), part,
            "", best_buy, best_sell,
            ("%d/%d" % (i + 1, len(pages))) if len(pages) > 1 else ""))

    def names(val, pos):
        ns = [x[0] for x in rows if x[pos] == val]
        return ", ".join(ns[:3]) + (" va boshqalar" if len(ns) > 3 else "")

    n = cards.num
    amount = 10000 if cur == "rub" else 100
    unit = {"usd": "dollar", "eur": "yevro", "rub": "rubl"}[cur]
    low = {"usd": 0.985, "eur": 0.93, "rub": 0.75}[cur]   # отсекаем явно нерыночные котировки
    okb = [b for _, b, _ in rows if b and cb * low <= b <= cb * 1.02]
    unit_ru = {"usd": "долларов", "eur": "евро", "rub": "рублей"}[cur]
    diff = (max(okb) - min(okb)) * amount if len(okb) >= 3 else 0
    buy_uz = "💰 Eng qimmatga sotish — <b>%s so‘m</b>: %s" % (n(best_buy), html.escape(names(best_buy, 1))) if best_buy else ""
    sell_uz = "🛒 Eng arzon sotib olish — <b>%s so‘m</b>: %s" % (n(best_sell), html.escape(names(best_sell, 2))) if best_sell else ""
    # рубли люди чаще продают (переводы из России), доллар и евро — покупают
    first, second = (buy_uz, sell_uz) if cur == "rub" else (sell_uz, buy_uz)
    head = re.sub(r"^\S+ ", "", re.sub(r"</?b>", "", first.split(":")[0])) if first else "Banklarda %s kursi" % info["uz"]
    head = head[:1].lower() + head[1:]
    cap = "%s <b>%s: %s</b>\n🏦 %s\n\n" % (info["emoji"], info["uz"].capitalize(), head, first.split(": ", 1)[1] if first else "")
    if second:
        cap += second + "\n"
    if diff:
        cap += "🧮 %s %s sotsangiz, banklar orasidagi farq — <b>%s so‘mgacha</b>.\n" % (n(amount), unit, n(diff))
    cap += "📊 Barcha banklar — rasmda.\n\n🇷🇺 %s в банках" % {"usd": "Доллар", "eur": "Евро", "rub": "Рубль"}[cur]
    if best_sell:
        cap += ": дешевле всего купить — %s" % n(best_sell)
    if best_buy:
        cap += ", дороже всего продать — %s" % n(best_buy)
    if diff:
        cap += ". Если продаёте %s %s, разница между банками — до %s сум" % (n(amount), unit_ru, n(diff))
    cap += (". Курс ЦБ: %s.\n\nℹ️ Kurslar ma’lumot uchun · курсы справочные\n"
            '🔗 <a href="https://www.spot.uz/ru/currency/%s/">Manba: spot.uz</a> · %s %s\n%s #kurs'
            % (fmt_num(cb), cur, date_lines[0], date_lines[1], info["tag"]))
    ok = tg_album(ch["chat_id"], paths, cap)
    if ok:
        log.info("[%s] опубликованы курсы банков: %s (%d банков)", ch["name"], cur, len(rows))
    return ok


def post_gold(db, ch, force=False):
    """Цены ЦБ на мерные золотые слитки (cbu.uz): продажа и обратный выкуп."""
    import cards
    BR = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126 Safari/537.36"}
    url = "https://cbu.uz/uz/banknotes-coins/gold-bars/prices/"
    t = requests.get(url, headers=BR, timeout=30).text
    m = re.search(r"<b>(\d{2}\.\d{2}\.\d{4})</b>\s*<br>\s*(<table.*?</table>)", t, re.S)
    if not m:
        raise RuntimeError("на странице цен на золото изменилась разметка")
    date, rows = m.group(1), []
    for row in re.findall(r"<tr.*?</tr>", m.group(2), re.S):
        cells = [re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", c))).strip()
                 for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
        g = re.match(r"(\d+)\s*gramm", cells[0]) if cells else None
        if g and len(cells) >= 3:
            sale, buy = (int(re.sub(r"\D", "", x) or 0) for x in cells[1:3])
            if sale and buy:
                rows.append((int(g.group(1)), sale, buy))
    if len(rows) < 3:
        raise RuntimeError("не удалось разобрать таблицу цен на золото")
    if not force and meta_get(db, "gold_date:" + ch["name"]) == date:
        log.info("[%s] цены на золото на %s уже публиковались", ch["name"], date)
        return True
    os.makedirs("/tmp/cards", exist_ok=True)
    path = cards.draw_gold("/tmp/cards/gold.png", date, rows)
    n = cards.num
    g0, s0, b0 = rows[0]                      # самый маленький слиток — на нём показываем пример
    gram = round(rows[-1][1] / rows[-1][0] / 1000) * 1000
    loss = s0 - b0
    loss_pct = ("%.1f" % (loss / s0 * 100)).replace(".", ",")
    need = ("%.1f" % (loss / b0 * 100)).replace(".", ",")
    prev = meta_get(db, "gold_gram:" + ch["name"])
    trend_uz = trend_ru = ""
    if prev and int(prev) != gram:
        d = gram - int(prev)
        trend_uz = "\n%s Oldingi narxdan %s%s so‘m" % ("🔺" if d > 0 else "🔻", "+" if d > 0 else "−", n(abs(d)))
        trend_ru = " (%s%s к прошлой цене)" % ("+" if d > 0 else "−", n(abs(d)))
    cap = ("🥇 <b>Oltin bugun: 1 gramm ≈ %s so‘m</b>%s\n\n"
           "🤔 %d grammlik quymani %s so‘mga olib, shu zahoti qaytarib sotsangiz — <b>%s so‘m</b> yo‘qotasiz (%s%%).\n"
           "📈 Zarar qilmaslik uchun oltin narxi kamida <b>%s%%</b> o‘sishi kerak.\n"
           "📊 Barcha quymalar narxi — rasmda.\n\n"
           "🇷🇺 Золото сегодня: 1 грамм ≈ %s сум%s. Купили слиток %d г и сразу продали обратно — потеряли %s сум. "
           "Чтобы выйти в ноль, цена должна вырасти минимум на %s%%. Все цены — на картинке.\n\n"
           '🔗 <a href="%s">Manba: cbu.uz</a>, %s\n#oltin #narx'
           % (n(gram), trend_uz, g0, n(s0), n(loss), loss_pct, need,
              n(gram), trend_ru, g0, n(loss), need, url, date))
    if ch.get("footer"):
        cap += "\n\n<i>%s</i>" % html.escape(ch["footer"])
    ok = tg_album(ch["chat_id"], [path], cap)
    if ok:
        meta_set(db, "gold_date:" + ch["name"], date)
        meta_set(db, "gold_gram:" + ch["name"], gram)
        log.info("[%s] опубликованы цены на золото на %s", ch["name"], date)
    return ok


def post_week(db, ch):
    """Итоги недели: как менялись курсы ЦБ за последние 7 дней (график)."""
    import cards
    today = datetime.now(ZoneInfo("Asia/Tashkent")).date()
    days = [today - timedelta(days=i) for i in range(6, -1, -1)]
    series, summary = [], []
    for code, name in (("USD", "AQSh dollari · USD"), ("RUB", "Rossiya rubli · RUB"), ("EUR", "Yevro · EUR")):
        vals = []
        for d in days:
            r = requests.get("https://cbu.uz/uz/arkhiv-kursov-valyut/json/%s/%s/" % (code, d.isoformat()),
                             headers=UA, timeout=30)
            r.raise_for_status()
            vals.append(float(r.json()[0]["Rate"]))
        series.append((name, vals, [d.strftime("%d.%m") for d in days]))
        chg = (vals[-1] - vals[0]) / vals[0] * 100
        arrow = "🔺" if chg > 0.0001 else ("🔻" if chg < -0.0001 else "▫️")
        summary.append("%s <b>%s</b>: %s → %s (%s%s%%)" % (
            arrow, code, fmt_num(vals[0]), fmt_num(vals[-1]), "+" if chg > 0 else "", ("%.2f" % chg).replace(".", ",")))
    period = "%s–%s" % (days[0].strftime("%d.%m"), days[-1].strftime("%d.%m.%Y"))
    os.makedirs("/tmp/cards", exist_ok=True)
    path = cards.draw_week("/tmp/cards/week.png", period, series)
    cap = ("📈 <b>Hafta yakuni: %s</b>\nMarkaziy bank rasmiy kursi qanday o‘zgardi:\n\n%s\n\n"
           "🇷🇺 Итоги недели: как изменился официальный курс Центробанка за 7 дней.\n\n"
           '🔗 <a href="https://cbu.uz/uz/arkhiv-kursov-valyut/">Manba: cbu.uz</a>\n#hafta #kurs'
           % (period, "\n".join(summary)))
    ok = tg_album(ch["chat_id"], [path], cap)
    if ok:
        log.info("[%s] опубликованы итоги недели", ch["name"])
    return ok


QUIZ_PROMPT = """Ты автор Telegram-канала о личных финансах для обычных людей в Узбекистане.
Составь одну викторину на узбекском языке (латиница) по теме: {topic}

Требования:
- вопрос до 250 знаков, простой и однозначный; лучше всего короткая задача с круглыми числами в сумах
  или вопрос на понимание принципа;
- ровно 4 варианта ответа, каждый до 80 знаков; правильный только один, остальные правдоподобные;
- объяснение правильного ответа до 180 знаков, с расчётом, если это задача;
- перепроверь арифметику: правильный ответ должен точно получаться из условия;
- не называй конкретные банки, действующие ставки и законы.

Верни результат через инструмент quiz."""


def post_quiz(db, ch, slot):
    """Викторина — настоящий опрос Telegram с правильным ответом."""
    titles = recent_titles(db, ch["name"] + ":lesson", 7)
    topics = [t.strip() for t in open(slot["topics"], encoding="utf-8") if t.strip() and not t.startswith("#")]
    idx = int(meta_get(db, "quiz_idx:" + ch["name"]) or 0)
    topic = topics[idx % len(topics)]
    tool = {"name": "quiz", "description": "Викторина", "input_schema": {"type": "object", "properties": {
        "question": {"type": "string"}, "options": {"type": "array", "items": {"type": "string"}},
        "correct_index": {"type": "integer", "description": "номер правильного варианта, считая с 0"},
        "explanation": {"type": "string"}}, "required": ["question", "options", "correct_index", "explanation"]}}
    r = requests.post(
        "https://api.anthropic.com/v1/messages",
        headers={"x-api-key": AI_KEY, "anthropic-version": "2023-06-01", "content-type": "application/json"},
        json={"model": slot.get("model") or AI_MODEL, "max_tokens": 3000, "tools": [tool],
              "tool_choice": {"type": "auto"},
              "messages": [{"role": "user", "content": QUIZ_PROMPT.format(topic=topic)}]}, timeout=120)
    if not r.ok:
        raise RuntimeError("API %s: %s" % (r.status_code, r.text[:200]))
    q = next((b["input"] for b in r.json()["content"] if b.get("type") == "tool_use"), None)
    if (not q or len(q.get("options") or []) != 4 or not 0 <= int(q.get("correct_index", -1)) <= 3
            or not q.get("question") or len(q["question"]) > 300 or any(len(o) > 100 for o in q["options"])):
        raise RuntimeError("ИИ вернул некорректную викторину")
    payload = {"chat_id": ch["chat_id"], "question": "🧩 Viktorina: " + q["question"].strip(),
               "options": [{"text": o.strip()} for o in q["options"]], "type": "quiz",
               "correct_option_id": int(q["correct_index"]), "explanation": (q.get("explanation") or "")[:200],
               "is_anonymous": True}
    payload["question"] = payload["question"][:300]
    if tg("sendPoll", payload):
        meta_set(db, "quiz_idx:" + ch["name"], idx + 1)
        log.info("[%s] викторина: %s", ch["name"], topic)
        return True
    return False


STABLE = {"usdt", "usdc", "dai", "busd", "fdusd", "usde", "usds", "tusd", "pyusd", "usd1", "usdd", "frax"}


def fmt_usd(x):
    if x >= 1000:
        return "{:,.0f}".format(x).replace(",", " ")
    return ("%.2f" % x if x >= 1 else "%.4f" % x).replace(".", ",")


def post_crypto(db, ch):
    """Топ-5 криптовалют по капитализации (без стейблкоинов и «обёрнутых» монет), данные CoinGecko."""
    url = ("https://api.coingecko.com/api/v3/coins/markets?vs_currency=usd&order=market_cap_desc"
           "&per_page=25&page=1&price_change_percentage=24h")
    r = None
    for attempt in range(3):
        r = requests.get(url, headers=UA, timeout=30)
        if r.status_code != 429:
            break
        time.sleep(20)
    r.raise_for_status()
    coins = [c for c in r.json()
             if c.get("symbol", "").lower() not in STABLE
             and not re.search(r"wrapped|staked|bridged", (c.get("name") or "") + " " + (c.get("id") or ""), re.I)
             and c.get("current_price")][:5]
    if len(coins) < 5:
        raise RuntimeError("мало данных по криптовалютам")
    def pct(c):
        v = float(c.get("price_change_percentage_24h") or 0)
        return ("🔺 +" if v > 0 else ("🔻 −" if v < 0 else "▫️ ")) + ("%.1f" % abs(v)).replace(".", ",") + "%"

    rows = ["%d. %s (%s): <b>$%s</b>  %s" % (i, html.escape(c["name"]), html.escape(c["symbol"].upper()),
                                            fmt_usd(float(c["current_price"])), pct(c))
            for i, c in enumerate(coins[1:], 2)]
    top = coins[0]
    now = datetime.now(ZoneInfo("Asia/Tashkent")).strftime("%d.%m.%Y %H:%M")
    text = ("🪙 <b>%s: $%s</b>  %s (24 soat)\n\n%s\n\n"
            "⚠️ Narx keskin o‘zgaradi — pulni yo‘qotish xavfi yuqori.\n\n"
            "🇷🇺 %s: $%s (%s за сутки). Ниже — остальные из топ-5 по капитализации, цены в долларах. Риск высокий.\n\n"
            '🔗 <a href="https://www.coingecko.com/">Manba: CoinGecko</a> · %s\n#kripto #bitcoin'
            % (html.escape(top["name"]), fmt_usd(float(top["current_price"])), pct(top), "\n".join(rows),
               html.escape(top["name"]), fmt_usd(float(top["current_price"])), pct(top).split(" ", 1)[1], now))
    if ch.get("footer"):
        text += "\n\n<i>%s</i>" % html.escape(ch["footer"])
    ok = publish(ch["chat_id"], text, None, ch.get("default_image"))
    if ok:
        log.info("[%s] опубликованы курсы криптовалют", ch["name"])
    return ok


GEN_PROMPT = """Ты автор Telegram-канала «{channel}» о личных финансах для обычных людей в Узбекистане.
Напиши пост рубрики «{rubric}» на тему: {topic}

Требования:
- языки: {langs}; на каждом языке заголовок до 70 знаков и текст до {limit} знаков;
- заголовок — вопрос или цифра, которая цепляет («1 mln so‘m bir yilda qanchaga “eriydi”?»), без кликбейта;
- текст короткий и плотный: никаких вступлений, сразу суть; последняя фраза — практический вывод в одну строку,
  начни её со слова «Xulosa:» в узбекском тексте и «Вывод:» в русском;
- очень простой язык, без терминов; если термин нужен, объясни его в скобках;
- один конкретный пример с условными круглыми числами в сумах, расчёт должен быть арифметически верным;
- не называй конкретные банки, не обещай доход, не советуй, куда нести деньги;
- не приводи конкретные действующие ставки, суммы государственных гарантий, номера и нормы законов: ты не можешь
  проверить их актуальность. Объясняй принцип и советуй уточнить условия в договоре или в банке;
{extra}
Уже публиковалось в этой рубрике (не повторяй):
{recent}

Верни результат через инструмент post."""


def gen_post(db, ch, slot, langs):
    kind = slot["kind"]
    path = slot["topics"]
    topics = [t.strip() for t in open(path, encoding="utf-8") if t.strip() and not t.startswith("#")]
    key = "topic_idx:%s:%s" % (ch["name"], kind)
    idx = int(meta_get(db, key) or 0)
    topic = topics[idx % len(topics)]
    rkey = ch["name"] + ":" + kind
    block = {"type": "object", "properties": {"title": {"type": "string"}, "body": {"type": "string"}},
             "required": ["title", "body"]}
    tool = {"name": "post", "description": "Готовый пост",
            "input_schema": {"type": "object", "properties": {l: block for l in langs}, "required": list(langs)}}
    prompt = GEN_PROMPT.format(
        channel=ch["name"], rubric=slot.get("rubric", kind), topic=topic,
        langs=", ".join(LANG_NAMES[l] for l in langs), limit=slot.get("limit", 400),
        extra=(("- " + slot["extra"] + "\n") if slot.get("extra") else "") + live_data(slot),
        recent="\n".join("- " + t for t in recent_titles(db, rkey, 30)) or "- (пока ничего)")
    r = requests.post(
        "https://api.anthropic.com/v1/messages",
        headers={"x-api-key": AI_KEY, "anthropic-version": "2023-06-01", "content-type": "application/json"},
        json={"model": slot.get("model") or AI_MODEL, "max_tokens": 3000, "tools": [tool],
              "tool_choice": {"type": "auto"},  # сильные модели не принимают принудительный выбор инструмента
              "messages": [{"role": "user", "content": prompt}]}, timeout=120)
    if not r.ok:
        raise RuntimeError("API %s: %s" % (r.status_code, r.text[:200]))
    post = next((b["input"] for b in r.json()["content"] if b.get("type") == "tool_use"), None)
    if not post or any(not ((post.get(l) or {}).get("title") and (post.get(l) or {}).get("body")) for l in langs):
        raise RuntimeError("ИИ вернул неполный пост")
    parts = ["%s <b>%s</b>\n%s" % (FLAGS[l], html.escape(post[l]["title"].strip()),
                                    html.escape(post[l]["body"].strip())) for l in langs]
    head = slot.get("header")
    text = "\n\n".join(([html.escape(head)] if head else []) + parts)
    if slot.get("hashtags"):
        text += "\n\n" + html.escape(slot["hashtags"])
    if ch.get("footer"):
        text += "\n\n<i>%s</i>" % html.escape(ch["footer"])
    if slot.get("approve"):
        # пост не выходит сам: сначала черновик уходит владельцу на подтверждение
        db.execute("INSERT INTO drafts (channel, text, title, status, ts) VALUES (?,?,?,?,?)",
                   (ch["name"], text, post[langs[0]]["title"], "new", datetime.now(timezone.utc).isoformat()))
        db.commit()
        meta_set(db, key, idx + 1)
        remember_post(db, rkey, post[langs[0]]["title"])
        log.info("[%s] рубрика %s: черновик ждёт подтверждения: %s", ch["name"], kind, topic)
        return True
    if publish(ch["chat_id"], text, None, ch.get("default_image")):
        meta_set(db, key, idx + 1)
        remember_post(db, rkey, post[langs[0]]["title"])
        log.info("[%s] рубрика %s: %s", ch["name"], kind, topic)
        return True
    return False


def live_data(slot):
    """Актуальные курсы для рубрик, где нужен пример расчёта на сегодняшних цифрах."""
    if not slot.get("with_rates"):
        return ""
    try:
        r = requests.get("https://cbu.uz/uz/arkhiv-kursov-valyut/json/", headers=UA, timeout=30)
        data = {d["Ccy"]: float(d["Rate"]) for d in r.json()}
        rows, _ = fetch_bank_rates("rub")
        cb = data["RUB"]
        buys = [b for _, b, _ in rows if b and cb * 0.75 <= b <= cb * 1.02]
        line = ("Актуальные данные на сегодня (используй только как пример расчёта, другие цифры не выдумывай): "
                "курс ЦБ — 1 рубль = %s сум, 1 тенге = %s сум, 1 доллар = %s сум" %
                (fmt_num(cb), fmt_num(data["KZT"]), fmt_num(data["USD"])))
        if buys:
            line += "; банки покупают наличный рубль по курсу от %s до %s сум" % (cards_num(min(buys)), cards_num(max(buys)))
        return "- " + line + ".\n"
    except Exception as ex:
        log.warning("актуальные курсы для рубрики не получены: %s", ex)
        return ""


def tg_call(method, payload):
    if DRY_RUN:
        log.info("[DRY_RUN] %s %s", method, str(payload)[:300])
        return {}
    try:
        r = requests.post("https://api.telegram.org/bot%s/%s" % (BOT_TOKEN, method), json=payload, timeout=60)
        if r.ok:
            return r.json().get("result")
        log.warning("Telegram %s: %s", method, r.text[:300])
    except Exception as ex:
        log.warning("Telegram %s: %s", method, ex)
    return None


def approvals(db, cfg):
    """Черновики на подтверждение: рассылает их владельцу в личку и обрабатывает нажатия кнопок."""
    owner_name = (cfg.get("owner_username") or "").lstrip("@").lower()
    if not owner_name or (not BOT_TOKEN and not DRY_RUN):
        return
    chans = {c["name"]: c for c in cfg["channels"]}
    offset = int(meta_get(db, "tg_offset") or 0)
    updates = tg_call("getUpdates", {"offset": offset, "timeout": 0,
                                     "allowed_updates": ["message", "callback_query"]}) or []
    for u in updates:
        offset = max(offset, u["update_id"] + 1)
        msg, cb = u.get("message"), u.get("callback_query")
        if msg and (msg.get("from", {}).get("username") or "").lower() == owner_name and msg.get("chat", {}).get("type") == "private":
            meta_set(db, "owner_id", msg["chat"]["id"])
            tg_call("sendMessage", {"chat_id": msg["chat"]["id"],
                                    "text": "✅ Подключено. Сюда будут приходить черновики постов на подтверждение."})
        elif cb and str(cb.get("from", {}).get("id")) == str(meta_get(db, "owner_id")):
            action, _, did = (cb.get("data") or "").partition(":")
            row = db.execute("SELECT channel, text, status FROM drafts WHERE id=?", (did,)).fetchone() if did.isdigit() else None
            note = "Черновик не найден"
            if row and row[2] == "sent":
                ch = chans.get(row[0])
                if action == "pub" and ch and publish(ch["chat_id"], row[1], None, ch.get("default_image")):
                    db.execute("UPDATE drafts SET status='published' WHERE id=?", (did,))
                    note = "✅ Опубликовано в " + str(ch["chat_id"])
                elif action == "rej":
                    db.execute("UPDATE drafts SET status='rejected' WHERE id=?", (did,))
                    note = "❌ Отклонено, в канал не пойдёт"
                else:
                    note = "Не удалось опубликовать, попробуйте ещё раз"
                db.commit()
            elif row:
                note = "Уже обработано: " + row[2]
            tg_call("answerCallbackQuery", {"callback_query_id": cb["id"], "text": note[:190]})
            m = cb.get("message") or {}
            if m.get("chat") and row and row[2] == "sent":
                tg_call("editMessageReplyMarkup", {"chat_id": m["chat"]["id"], "message_id": m["message_id"],
                                                   "reply_markup": {"inline_keyboard": []}})
                tg_call("sendMessage", {"chat_id": m["chat"]["id"], "text": note,
                                        "reply_to_message_id": m["message_id"]})
    if updates:
        meta_set(db, "tg_offset", offset)
    owner = meta_get(db, "owner_id")
    if not owner:
        return
    for did, channel, text in db.execute("SELECT id, channel, text FROM drafts WHERE status='new'").fetchall():
        res = tg_call("sendMessage", {
            "chat_id": owner, "parse_mode": "HTML", "link_preview_options": {"is_disabled": True},
            "text": "📝 <b>Черновик для канала «%s»</b>\n\n%s" % (html.escape(channel), text),
            "reply_markup": {"inline_keyboard": [[{"text": "✅ Опубликовать", "callback_data": "pub:%d" % did},
                                                  {"text": "❌ Отклонить", "callback_data": "rej:%d" % did}]]}})
        if res is not None:
            db.execute("UPDATE drafts SET status='sent' WHERE id=?", (did,))
            db.commit()


def process_schedule(db, cfg, ch):
    """Публикует не больше одной рубрики за проверку; каждая рубрика выходит один раз в день в своё время."""
    langs = ch.get("languages") or cfg.get("languages") or ["ru"]
    now = datetime.now(ZoneInfo(cfg.get("timezone", "Asia/Tashkent")))
    for slot in ch.get("schedule") or []:
        hh, mm = map(int, str(slot["time"]).split(":"))
        t = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if slot.get("days") and now.isoweekday() not in slot["days"]:
            continue
        if now < t or now > t + timedelta(hours=3):
            continue
        key = "slot:%s:%s:%s:%s" % (ch["name"], now.strftime("%Y-%m-%d"), slot["time"], slot["kind"])
        if meta_get(db, key):
            continue
        try:
            if slot["kind"] == "rates":
                ok = post_rates(db, ch)
            elif slot["kind"] == "crypto":
                ok = post_crypto(db, ch)
            elif slot["kind"].startswith("bank_"):
                ok = post_bank_rates(db, ch, slot["kind"][5:])
            elif slot["kind"] == "fact":
                ok = post_fact(db, ch)
            elif slot["kind"] == "gold":
                ok = post_gold(db, ch)
            elif slot["kind"] == "week":
                ok = post_week(db, ch)
            elif slot["kind"] == "quiz":
                ok = post_quiz(db, ch, slot)
            else:
                ok = gen_post(db, ch, slot, langs)
        except Exception as ex:
            log.warning("[%s] рубрика %s не вышла: %s", ch["name"], slot["kind"], ex)
            ok = False
        if ok:
            meta_set(db, key, "1")
        return ok
    return False


def run_now(db, cfg, ch):
    """Разовая публикация рубрик вне расписания (для проверки): channel.run_now = {id, kinds}."""
    rn = ch.get("run_now") or {}
    if not rn.get("id"):
        return
    key = "runnow:%s:%s" % (ch["name"], rn["id"])
    if meta_get(db, key):
        return
    meta_set(db, key, "1")  # отмечаем сразу, чтобы при сбое не повторять публикацию
    langs = ch.get("languages") or cfg.get("languages") or ["ru"]
    for kind in rn.get("kinds") or []:
        try:
            if kind == "rates":
                post_rates(db, ch)
            elif kind == "crypto":
                post_crypto(db, ch)
            elif kind.startswith("bank_"):
                post_bank_rates(db, ch, kind[5:])
            elif kind == "fact":
                post_fact(db, ch)
            elif kind == "gold":
                post_gold(db, ch, force=True)
            elif kind == "week":
                post_week(db, ch)
            elif kind == "quiz":
                post_quiz(db, ch, next(s for s in ch.get("schedule") or [] if s["kind"] == "quiz"))
            elif kind == "news":
                process_channel(db, cfg, ch)
            else:
                slot = next(s for s in ch.get("schedule") or [] if s["kind"] == kind)
                gen_post(db, ch, slot, langs)
        except Exception as ex:
            log.warning("[%s] run_now %s не вышло: %s", ch["name"], kind, ex)
        time.sleep(2)


def main():
    if not BOT_TOKEN and not DRY_RUN:
        raise SystemExit("Не задан TELEGRAM_BOT_TOKEN")
    if not AI_KEY:
        log.warning("ANTHROPIC_API_KEY не задан: посты будут без ИИ (заголовок + описание)")
    db = db_open()
    once = os.environ.get("RUN_ONCE", "0") == "1"
    while True:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            cfg = yaml.safe_load(f)  # конфиг перечитывается каждый цикл
        burst = cfg.get("burst") or {}
        try:  # временный режим быстрого наполнения: действует до burst.until, потом отключается сам
            if burst.get("until") and datetime.now(timezone.utc) < datetime.fromisoformat(str(burst["until"])):
                cfg.update({k: v for k, v in burst.items() if k != "until"})
                log.info("Режим наполнения до %s", burst["until"])
        except Exception as ex:
            log.warning("burst игнорируется: %s", ex)
        try:
            approvals(db, cfg)
        except Exception:
            log.exception("Ошибка обработки подтверждений")
        for ch in cfg["channels"]:
            try:
                run_now(db, cfg, ch)
            except Exception:
                log.exception("Ошибка run_now в канале %s", ch.get("name"))
        if in_quiet_hours(cfg):
            log.info("Тихие часы, публикаций нет")
        else:
            for ch in cfg["channels"]:
                try:
                    if ch.get("schedule"):
                        process_schedule(db, cfg, ch)
                    process_channel(db, cfg, ch)
                except Exception:
                    log.exception("Ошибка в канале %s", ch.get("name"))
        try:
            approvals(db, cfg)   # второй проход: сразу отправить владельцу черновики, созданные в этом цикле
        except Exception:
            log.exception("Ошибка обработки подтверждений")
        db.execute("DELETE FROM seen WHERE ts < ?",
                   ((datetime.now(timezone.utc) - timedelta(days=30)).isoformat(),))
        db.commit()
        if once:
            break
        time.sleep(cfg.get("interval_minutes", 10) * 60)


if __name__ == "__main__":
    main()
