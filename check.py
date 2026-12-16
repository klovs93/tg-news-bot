"""Диагностика: вызов ИИ с принудительным инструментом. Ничего не публикует."""
import os, requests
key = os.environ.get("ANTHROPIC_API_KEY", "")
block = {"type": "object", "properties": {"title": {"type": "string"}, "body": {"type": "string"}}, "required": ["title", "body"]}
tool = {"name": "post", "description": "Готовый пост", "input_schema": {"type": "object", "properties": {"uz": block, "ru": block}, "required": ["uz", "ru"]}}
for model in ("claude-haiku-5-5", "claude-sonnet-5-5"):
    for choice in ({"type": "tool", "name": "post"}, {"type": "any"}, {"type": "auto"}):
        r = requests.post("https://api.anthropic.com/v1/messages",
                          headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                          json={"model": model, "max_tokens": 2000, "tools": [tool], "tool_choice": choice,
                                "messages": [{"role": "user", "content": "Напиши короткий пост про инфляцию на узбекском и русском. Верни через инструмент post."}]}, timeout=120)
        kinds = [b.get("type") for b in r.json().get("content", [])] if r.ok else ""
        print("CALL", model, choice["type"], r.status_code, kinds, "" if r.ok else r.text[:300].replace("\n", " "))
