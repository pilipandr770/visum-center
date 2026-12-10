"""Тонкая обёртка над Claude API. Без ANTHROPIC_API_KEY приложение работает на локальных правилах (chat.py)."""
import logging

from . import config

log = logging.getLogger("visumcenter.llm")


def configured() -> bool:
    return bool(config.ANTHROPIC_API_KEY)


def normalize(messages: list[dict]) -> list[dict]:
    """API требует, чтобы диалог начинался с user и роли чередовались."""
    out: list[dict] = []
    for m in messages:
        if m["role"] not in ("user", "assistant") or not m["content"].strip():
            continue
        if out and out[-1]["role"] == m["role"]:
            out[-1]["content"] += "\n" + m["content"]
        else:
            out.append({"role": m["role"], "content": m["content"]})
    while out and out[0]["role"] != "user":
        out.pop(0)
    return out


def complete(system: str, messages: list[dict], max_tokens: int = 700, timeout: float = 30.0) -> str | None:
    """Вернуть ответ модели или None при ошибке (вызывающий код подставит запасной ответ)."""
    msgs = normalize(messages)
    if not msgs:
        return None
    try:
        import anthropic

        client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY, timeout=timeout)
        resp = client.messages.create(
            model=config.ANTHROPIC_MODEL,
            max_tokens=max_tokens,
            system=system,
            messages=msgs,
        )
        text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text").strip()
        return text or None
    except Exception:  # сеть, лимиты, неверный ключ — клиенту не показываем детали
        log.exception("LLM call failed")
        return None


def complete_blocks(system: str, content: list[dict], max_tokens: int = 1200, timeout: float = 90.0) -> str | None:
    """Один запрос пользователя из нескольких блоков (картинка/PDF + текст): для проверки документов."""
    if not configured():
        return None
    try:
        import anthropic

        client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY, timeout=timeout)
        resp = client.messages.create(model=config.ANTHROPIC_MODEL, max_tokens=max_tokens, system=system,
                                      messages=[{"role": "user", "content": content}])
        out = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text").strip()
        return out or None
    except Exception:
        log.exception("LLM document call failed")
        return None
