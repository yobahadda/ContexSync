"""Provider-neutral LLM access.

ContextSync talks to one thing: an OpenAI-compatible ``/chat/completions``
endpoint. That single wire format covers OpenRouter, OpenAI, Groq, Together,
DeepSeek, Mistral, xAI, Gemini's compat endpoint, Ollama, LM Studio and vLLM.
Switching provider is three lines of .env — no code path here is vendor-aware.
"""

import json
import logging
import re

import httpx

from .config import settings

log = logging.getLogger(__name__)


class LLMError(RuntimeError):
    pass


async def complete(
    prompt: str,
    model: str,
    *,
    max_tokens: int | None = None,
    temperature: float = 0.0,
) -> str:
    if not settings.llm_configured:
        raise LLMError(
            "LLM_API_KEY is unset. Copy .env.example to .env and fill it in "
            "(any OpenAI-compatible provider will do)."
        )

    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens or settings.llm_max_tokens,
        "temperature": temperature,
    }

    url = settings.llm_base_url.rstrip("/") + "/chat/completions"
    headers = {"Authorization": f"Bearer {settings.llm_api_key}"}

    async with httpx.AsyncClient(timeout=settings.llm_timeout) as client:
        resp = await client.post(url, json=payload, headers=headers)

    if resp.status_code >= 400:
        raise LLMError(f"{resp.status_code} from {url}: {resp.text[:500]}")

    try:
        return resp.json()["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise LLMError(f"unexpected response shape from {url}: {resp.text[:500]}") from exc


_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


def parse_json_block(text: str) -> dict | list:
    """Pull JSON out of a model response.

    Providers differ in how much they wrap structured output — fences, a
    preamble sentence, trailing commentary. Rather than depend on a JSON mode
    that not every provider implements, we parse tolerantly.
    """
    candidates = [text.strip()]

    fenced = _FENCE.search(text)
    if fenced:
        candidates.insert(0, fenced.group(1).strip())

    for opener, closer in (("[", "]"), ("{", "}")):
        start = text.find(opener)
        end = text.rfind(closer)
        if start != -1 and end > start:
            candidates.append(text[start : end + 1])

    for candidate in candidates:
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            continue

    raise LLMError(f"no parseable JSON in model response: {text[:500]}")
