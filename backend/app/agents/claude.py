"""Thin wrapper over the Anthropic Messages API for one-shot JSON steps.

- Prompts live in agents/prompts/<name>.md; the first line holds `<!-- version: N -->`.
- Output must be JSON matching a pydantic model. Invalid output gets one retry with the
  validation error; a second failure raises StepError and saves the raw output.
- Every call is logged to the llm_calls table.
- With `cache=` (a path from `cache_file`), a valid reply is saved and reused by the next call with the same
  model, prompt version and input, so retrying a failed step doesn't pay again for parts that finished.
- Tests (and offline demos) set a fake responder with `set_fake_responder`.
- Each call goes to Claude or to a local model (agents/local.py): the job's `ai_provider` if set, else config
  [ai] for the model kind. Both are logged to llm_calls (local models as "local:<name>").
- `run_agent` is the tool-using loop for steps 6 and 7: the model reads and writes files through tools that
  the step defines (and confines to its folders). Each model turn is one llm_calls row. Tests set
  `set_fake_agent` to drive the tools without the API.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path
from dataclasses import dataclass
from typing import Any, Callable, TypeVar

from pydantic import BaseModel, ValidationError

from app.config import get_settings
from app.db import session
from app.db.models import Job, LlmCall
from app.engine.context import StepError

PROMPTS = Path(__file__).parent / "prompts"
T = TypeVar("T", bound=BaseModel)

# fake(prompt_name, user_text) -> str   (raw model text)
_fake: Callable[[str, str], str] | None = None


def set_fake_responder(fn: Callable[[str, str], str] | None) -> None:
    global _fake
    _fake = fn


# fake_agent(prompt_name, user_text, call_tool(name, input) -> str) -> final text
_fake_agent: Callable[[str, str, Callable[[str, dict], str]], str] | None = None


def set_fake_agent(fn) -> None:
    global _fake_agent
    _fake_agent = fn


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


def route(job_id: str | None, model_kind: str) -> tuple[str, str]:
    """(provider, model) for a call: the job's AI choice, else config [ai] for this kind of work."""
    st = get_settings()
    provider = None
    if job_id:
        with session() as s:
            job = s.get(Job, job_id)
            provider = job.ai_provider if job else None
    provider = provider or st.ai_routing.get(model_kind, "claude")
    if provider == "local":
        return "local", st.local_models.get(model_kind) or st.local_models.get("write", "")
    return "claude", st.models[model_kind]


def model_label(provider: str, model: str) -> str:
    return f"local:{model}" if provider == "local" else model


def cache_file(cache_dir: Path, prompt: str, model_kind: str, user: str, job_id: str | None = None) -> Path:
    """Where ask_json(cache=...) keeps the reply for this exact model, prompt version and input."""
    _, version = load_prompt(prompt)
    model = model_label(*route(job_id, model_kind))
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


def _client():
    import anthropic

    settings = get_settings()
    key = settings.anthropic_api_key
    if not key:
        raise StepError(
            f"No Anthropic API key. Set the {settings.anthropic_api_key_env} environment variable "
            "and restart Test Pilot."
        )
    return anthropic.Anthropic(api_key=key, max_retries=3)


def _stream(model: str, system: str, messages: list[dict], max_tokens: int, **extra):
    """One streamed request, with API errors turned into StepErrors the user can act on."""
    import anthropic

    client = _client()
    try:
        with client.messages.stream(model=model, max_tokens=max_tokens, system=system, messages=messages, **extra) as stream:
            return stream.get_final_message()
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


def _call(model: str, system: str, messages: list[dict], max_tokens: int):
    msg = _stream(model, system, messages, max_tokens)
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
    provider, model = route(job_id, model_kind)
    label = model_label(provider, model)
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
            elif provider == "local":
                from app.agents import local

                raw, usage, stop = local.chat(model, system, messages, max_tokens)
            else:
                raw, usage, stop = _call(model, system, messages, max_tokens)
        except StepError:
            _log(job_id, step_key, label, version, None, int((time.monotonic() - t0) * 1000), False, "api error")
            raise
        ms = int((time.monotonic() - t0) * 1000)
        if raw_dir:
            raw_dir.mkdir(parents=True, exist_ok=True)
            (raw_dir / f"{prompt}-{int(time.time())}-a{attempt}.txt").write_text(raw)
        try:
            if stop == "max_tokens":
                raise ValueError("The reply was cut off (max_tokens). Shorten the input or raise max_tokens.")
            parsed = schema.model_validate(extract_json(raw))
            _log(job_id, step_key, label, version, usage, ms, True)
            if cache is not None:
                cache.parent.mkdir(parents=True, exist_ok=True)
                cache.write_text(parsed.model_dump_json())
            return parsed
        except (ValueError, ValidationError, json.JSONDecodeError) as e:
            last_err = str(e)[:2000]
            _log(job_id, step_key, label, version, usage, ms, False, last_err[:500])
    raise StepError(f"The AI reply for '{prompt}' was not valid JSON after a retry: {last_err[:300]}")


# ---------------------------------------------------------------- tool-using agent (steps 6 and 7)


class ToolError(Exception):
    """Returned to the model as an error tool_result (it can correct itself), not raised to the step."""


@dataclass
class Tool:
    name: str
    description: str
    properties: dict[str, dict]  # JSON-schema properties; all listed ones are required unless in `optional`
    fn: Callable[[dict], str]
    optional: tuple[str, ...] = ()

    def schema(self) -> dict:
        return {
            "name": self.name, "description": self.description, "eager_input_streaming": True,
            "input_schema": {"type": "object", "properties": self.properties,
                             "required": [k for k in self.properties if k not in self.optional]},
        }

    def run(self, args) -> tuple[str, bool]:
        """(result text, is_error). Inputs are checked here: with eager streaming the server doesn't validate them."""
        if not isinstance(args, dict):
            return "INVALID_JSON: the tool input was not an object", True
        for k, spec in self.properties.items():
            if k not in args:
                if k in self.optional:
                    continue
                return f"Missing required field '{k}'", True
            want = spec.get("type")
            if want == "string" and not isinstance(args[k], str) or want == "integer" and not isinstance(args[k], int):
                return f"Field '{k}' must be a {want}", True
        try:
            return self.fn(args), False
        except ToolError as e:
            return str(e), True


def run_agent(
    *,
    job_id: str | None,
    step_key: str,
    model_kind: str,
    prompt: str,
    user: str,
    tools: list[Tool],
    images: list[Path] | None = None,
    max_turns: int = 30,
    max_tokens: int = 16000,
    should_stop: Callable[[], bool] | None = None,
) -> str:
    """Runs the model with `tools` until it answers without a tool call (or `max_turns`). Returns its last text."""
    provider, model = route(job_id, model_kind)
    system, version = load_prompt(prompt)
    by_name = {t.name: t for t in tools}

    if _fake_agent is not None:
        def call_tool(name: str, args: dict) -> str:
            text, is_error = by_name[name].run(args)
            return ("ERROR: " if is_error else "") + text

        t0 = time.monotonic()
        out = _fake_agent(prompt, user, call_tool)
        _log(job_id, step_key, model_label(provider, model), version, None, int((time.monotonic() - t0) * 1000), True)
        return out

    if provider == "local":
        return _run_local_agent(job_id, step_key, model, system, version, user, tools, images, max_turns, max_tokens,
                                should_stop)

    import base64

    content: list[dict] = [{"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                                         "data": base64.b64encode(p.read_bytes()).decode()}}
                           for p in images or []]
    content.append({"type": "text", "text": user})
    messages: list[dict] = [{"role": "user", "content": content}]
    json_retries = 0
    last_text = ""
    for _turn in range(max_turns):
        if should_stop and should_stop():
            break
        t0 = time.monotonic()
        try:
            msg = _stream(model, system, messages, max_tokens, tools=[t.schema() for t in tools],
                          thinking={"type": "adaptive"})
        except ValueError:  # tool input JSON the SDK couldn't parse at all: ask for the turn again
            json_retries += 1
            if json_retries > 2:
                raise StepError(f"The AI sent unreadable tool input three times in '{prompt}'")
            continue
        except StepError:
            _log(job_id, step_key, model, version, None, int((time.monotonic() - t0) * 1000), False, "api error")
            raise
        json_retries = 0
        _log(job_id, step_key, model, version, msg.usage, int((time.monotonic() - t0) * 1000), True)
        text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
        last_text = text or last_text
        messages.append({"role": "assistant", "content": msg.content})
        if msg.stop_reason == "pause_turn":
            continue
        uses = [b for b in msg.content if getattr(b, "type", "") == "tool_use"]
        if msg.stop_reason == "refusal" or not uses:
            break
        results = []
        for b in uses:
            if msg.stop_reason == "max_tokens":  # a cut-off input parses as a partial object: don't run it
                results.append({"type": "tool_result", "tool_use_id": b.id, "is_error": True,
                                "content": "Your reply was cut off (max_tokens) before this tool input finished. Send it again, shorter."})
                continue
            tool = by_name.get(b.name)
            if tool is None:
                results.append({"type": "tool_result", "tool_use_id": b.id, "is_error": True, "content": f"No tool named {b.name}"})
                continue
            out, is_error = tool.run(b.input)
            results.append({"type": "tool_result", "tool_use_id": b.id, "is_error": is_error, "content": out[:20000]})
        messages.append({"role": "user", "content": results})
    return last_text


def _run_local_agent(job_id, step_key, model, system, version, user, tools, images, max_turns, max_tokens, should_stop) -> str:
    """run_agent's loop for a local model (OpenAI-style tool calls)."""
    import base64

    from app.agents import local

    by_name = {t.name: t for t in tools}
    content: list[dict] = [{"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                                         "data": base64.b64encode(p.read_bytes()).decode()}}
                           for p in images or []]
    content.append({"type": "text", "text": user})
    messages = local.start_messages(system, content)
    schemas = [local.tool_schema(t.schema()) for t in tools]
    last_text = ""
    for _turn in range(max_turns):
        if should_stop and should_stop():
            break
        t0 = time.monotonic()
        try:
            text, calls, usage, stop = local.agent_turn(model, messages, schemas, max_tokens)
        except StepError:
            _log(job_id, step_key, f"local:{model}", version, None, int((time.monotonic() - t0) * 1000), False, "local error")
            raise
        _log(job_id, step_key, f"local:{model}", version, usage, int((time.monotonic() - t0) * 1000), True)
        last_text = text or last_text
        if not calls:
            break
        for call_id, name, args in calls:
            tool = by_name.get(name)
            if tool is None:
                out = f"ERROR: no tool named {name}. Tools: {', '.join(by_name)}"
            elif args is None:
                out = "ERROR: the tool arguments were not valid JSON. Send them again."
            elif stop == "max_tokens":
                out = "ERROR: your reply was cut off before this call finished. Send it again, shorter."
            else:
                res, is_error = tool.run(args)
                out = ("ERROR: " if is_error else "") + res[:20000]
            local.tool_result(messages, call_id, name, out)
    return last_text
