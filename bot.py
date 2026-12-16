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
    return db


def recent_titles(db, channel, n=40):
    rows = db.execute("SELECT title FROM posted WHERE channel=? ORDER BY ts DESC LIMIT ?",
                      (channel, n)).fetchall()
    return [r[0] for r in rows]


def remember_post(db, channel, title):
    db.execute("INSERT INTO posted VALUES (?,?,?)",
               (channel, title, datetime.now(timezone.utc).isoformat()))
    db.commit()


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
    tail = '🔗 <a href="%s">Источник: %s</a>' % (html.escape(entry["link"], quote=True), html.escape(src))
    tags = []
    for t in post.get("hashtags") or []:
        t = re.sub(r"[^\w]", "", str(t))
        if t and not t.isdigit() and ("#" + t) not in tags:
            tags.append("#" + t)
    tags = " ".join(tags[:3]) or channel.get("hashtags") or ""
    if tags:
        tail += "\n" + html.escape(tags)
    return "\n\n".join(parts + [tail])


# ---------- Telegram ----------
def tg(method, payload):
    if DRY_RUN:
        log.info("[DRY_RUN] %s -> %s\n%s", method, payload.get("chat_id"),
                 payload.get("caption") or payload.get("text"))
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


def publish(chat_id, text, image):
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
        if int(post.get("score", 10)) < cfg.get("min_score", 6):
            log.info("[%s] пропуск (оценка %s): %s", ch["name"], post.get("score"), e["title"])
            continue
        image = entry_image(e) or og_image(e["link"])
        if publish(ch["chat_id"], build_text(post, e, ch, langs), image):
            posted += 1
            remember_post(db, ch["name"], (post.get(langs[0]) or {}).get("title") or e["title"])
            log.info("[%s] опубликовано: %s", ch["name"], e["title"])
    return posted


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
        if in_quiet_hours(cfg):
            log.info("Тихие часы, публикаций нет")
        else:
            for ch in cfg["channels"]:
                try:
                    process_channel(db, cfg, ch)
                except Exception:
                    log.exception("Ошибка в канале %s", ch.get("name"))
        db.execute("DELETE FROM seen WHERE ts < ?",
                   ((datetime.now(timezone.utc) - timedelta(days=30)).isoformat(),))
        db.commit()
        if once:
            break
        time.sleep(cfg.get("interval_minutes", 10) * 60)


if __name__ == "__main__":
    main()
