"""Thin wrapper over the Anthropic Messages API for one-shot JSON steps.

- Prompts live in agents/prompts/<name>.md; the first line holds `<!-- version: N -->`.
- Output must be JSON matching a pydantic model. Invalid output gets one retry with the
  validation error; a second failure raises StepError and saves the raw output.
- Every call is logged to the llm_calls table.
- With `cache=` (a path from `cache_file`), a valid reply is saved and reused by the next call with the same
  model, prompt version and input, so retrying a failed step doesn't pay again for parts that finished.
- Tests (and offline demos) set a fake responder with `set_fake_responder`.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path
from typing import Any, Callable, TypeVar

from pydantic import BaseModel, ValidationError

from app.config import get_settings
from app.db import session
from app.db.models import LlmCall
from app.engine.context import StepError

PROMPTS = Path(__file__).parent / "prompts"
T = TypeVar("T", bound=BaseModel)

# fake(prompt_name, user_text) -> str   (raw model text)
_fake: Callable[[str, str], str] | None = None


def set_fake_responder(fn: Callable[[str, str], str] | None) -> None:
    global _fake
    _fake = fn


def load_prompt(name: str) -> tuple[str, str]:
    """Returns (text, version). `{{include:<name>}}` pulls in another prompt file (e.g. the rubric);
    its version is added to the version string, so llm_calls shows both."""
    text = (PROMPTS / f"{name}.md").read_text()
    m = re.match(r"<!--\s*version:\s*(\S+)\s*-->\s*\n", text)
    version = f"{name}@{m.group(1) if m else '0'}"
    body = text[m.end():] if m else text
    for inc in re.findall(r"\{\{include:([a-z0-9_]+)\}\}", body):
        inc_text, inc_version = load_prompt(inc)
        body = body.replace(f"{{{{include:{inc}}}}}", inc_text.strip())
        version += f"+{inc_version}"
    return body, version


def cache_file(cache_dir: Path, prompt: str, model_kind: str, user: str) -> Path:
    """Where ask_json(cache=...) keeps the reply for this exact model, prompt version and input."""
    _, version = load_prompt(prompt)
    model = get_settings().models[model_kind]
    key = hashlib.sha256(f"{model}|{version}|{user}".encode()).hexdigest()[:16]
    return cache_dir / f"cache-{prompt}-{key}.json"


def extract_json(text: str) -> Any:
    fence = re.search(r"```(?:json)?\s*\n(.*?)```", text, re.S)
    if fence:
        text = fence.group(1)
    start = min([i for i in (text.find("{"), text.find("[")) if i >= 0], default=-1)
    if start < 0:
        raise ValueError("No JSON found in the reply")
    end = max(text.rfind("}"), text.rfind("]"))
    return json.loads(text[start : end + 1])


def _log(job_id, step_key, model, version, usage, ms, ok, error=None):
    with session() as s:
        s.add(
            LlmCall(
                job_id=job_id, step_key=step_key, model=model, prompt_version=version,
                input_tokens=getattr(usage, "input_tokens", 0) if usage else 0,
                output_tokens=getattr(usage, "output_tokens", 0) if usage else 0,
                duration_ms=ms, ok=ok, error=error,
            )
        )
        s.commit()


def _call(model: str, system: str, messages: list[dict], max_tokens: int):
    import anthropic

    settings = get_settings()
    key = settings.anthropic_api_key
    if not key:
        raise StepError(
            f"No Anthropic API key. Set the {settings.anthropic_api_key_env} environment variable "
            "and restart Test Pilot."
        )
    client = anthropic.Anthropic(api_key=key, max_retries=3)
    try:
        with client.messages.stream(
            model=model, max_tokens=max_tokens, system=system,
            messages=messages,
        ) as stream:
            msg = stream.get_final_message()
    except anthropic.AuthenticationError as e:
        raise StepError("The Anthropic API key was rejected. Check ANTHROPIC_API_KEY.") from e
    except anthropic.NotFoundError as e:
        raise StepError(f"Model '{model}' not found. Fix the model ID in config.toml [models].") from e
    except anthropic.RateLimitError as e:
        raise StepError("The Anthropic API is rate limiting this key, even after retries. Wait a minute, then click Retry.") from e
    except (anthropic.InternalServerError, anthropic.APIConnectionError, anthropic.APITimeoutError) as e:
        raise StepError(f"The Anthropic API is unavailable right now ({type(e).__name__}). Click Retry in a few minutes.") from e
    except anthropic.APIStatusError as e:
        detail = str(getattr(e, "message", "") or e)
        if "credit balance" in detail.lower():
            raise StepError(
                "Your Anthropic credit balance is too low. Add credits in the Anthropic Console (Plans & Billing), "
                "then click Retry. Parts that already finished are kept and not paid for again."
            ) from e
        raise StepError(f"The Anthropic API refused the request (HTTP {e.status_code}): {detail[:300]}") from e
    text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
    return text, msg.usage, msg.stop_reason


def ask_json(
    *,
    job_id: str | None,
    step_key: str,
    model_kind: str,
    prompt: str,
    user: str,
    schema: type[T],
    images: list[Path] | None = None,
    max_tokens: int = 16000,
    raw_dir: Path | None = None,
    cache: Path | None = None,
) -> T:
    if cache is not None and cache.exists():
        try:
            return schema.model_validate_json(cache.read_text())
        except ValidationError:
            cache.unlink()  # schema changed since it was saved: ask again
    settings = get_settings()
    model = settings.models[model_kind]
    system, version = load_prompt(prompt)

    content: list[dict] = []
    for img in images or []:
        import base64

        content.append({
            "type": "image",
            "source": {"type": "base64", "media_type": "image/png", "data": base64.b64encode(img.read_bytes()).decode()},
        })
    content.append({"type": "text", "text": user})

    last_err = ""
    raw = ""
    messages: list[dict] = [{"role": "user", "content": content}]
    for attempt in (1, 2):
        t0 = time.monotonic()
        if attempt == 2:
            messages = messages + [
                {"role": "assistant", "content": raw or "(empty)"},
                {"role": "user", "content": f"Your previous reply was not valid. Error:\n{last_err}\n\nReply again with only the corrected JSON."},
            ]
        try:
            if _fake is not None:
                raw, usage, stop = _fake(prompt, user if attempt == 1 else user + "\n[retry]"), None, "end_turn"
            else:
                raw, usage, stop = _call(model, system, messages, max_tokens)
        except StepError:
            _log(job_id, step_key, model, version, None, int((time.monotonic() - t0) * 1000), False, "api error")
            raise
        ms = int((time.monotonic() - t0) * 1000)
        if raw_dir:
            raw_dir.mkdir(parents=True, exist_ok=True)
            (raw_dir / f"{prompt}-{int(time.time())}-a{attempt}.txt").write_text(raw)
        try:
            if stop == "max_tokens":
                raise ValueError("The reply was cut off (max_tokens). Shorten the input or raise max_tokens.")
            parsed = schema.model_validate(extract_json(raw))
            _log(job_id, step_key, model, version, usage, ms, True)
            if cache is not None:
                cache.parent.mkdir(parents=True, exist_ok=True)
                cache.write_text(parsed.model_dump_json())
            return parsed
        except (ValueError, ValidationError, json.JSONDecodeError) as e:
            last_err = str(e)[:2000]
            _log(job_id, step_key, model, version, usage, ms, False, last_err[:500])
    raise StepError(f"The AI reply for '{prompt}' was not valid JSON after a retry: {last_err[:300]}")
