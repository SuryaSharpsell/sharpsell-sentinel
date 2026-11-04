"""A local model on this Mac through an OpenAI-compatible chat API (Ollama, LM Studio, llama.cpp, MLX).

Same jobs as the Claude path in claude.py: one-shot JSON replies (`chat`) and the tool-use loop for steps 6-7
(`agent_turn`). Messages come in the Anthropic shape claude.py builds and are converted here. Nothing leaves
the Mac; errors say what to start or pull.
"""
from __future__ import annotations

import json
import re
from types import SimpleNamespace

import httpx

from app.config import get_settings
from app.engine.context import StepError


def _client() -> httpx.Client:
    st = get_settings()
    headers = {"Authorization": f"Bearer {st.local_api_key}"} if st.local_api_key else {}
    # trust_env=False: never send local traffic through a proxy
    return httpx.Client(base_url=st.local_base_url, timeout=httpx.Timeout(st.local_timeout, connect=5), headers=headers,
                        trust_env=False)


def _content(blocks, vision: bool):
    """Anthropic content (str or blocks) -> OpenAI content."""
    if isinstance(blocks, str):
        return blocks
    parts = []
    for b in blocks:
        kind = b.get("type") if isinstance(b, dict) else getattr(b, "type", "")
        if kind == "text":
            parts.append({"type": "text", "text": b["text"] if isinstance(b, dict) else b.text})
        elif kind == "image" and vision:
            src = b["source"]
            parts.append({"type": "image_url", "image_url": {"url": f"data:{src['media_type']};base64,{src['data']}"}})
    if all(p["type"] == "text" for p in parts):
        return "\n\n".join(p["text"] for p in parts)
    return parts


class Looping(Exception):
    """The model repeats the same text over and over (Qwen does this at low temperature) and would run to max_tokens."""


# The last this-many characters, seen this many times before, is a loop. Wide enough to span a few list items:
# step 5's cases repeat the same element blocks on purpose and differ only in their IDs.
LOOP_WINDOW = 1500
LOOP_REPEATS = 3
# Qwen's advice against endless repetition; used for the second try after a loop
ANTI_LOOP = {"temperature": 0.7, "top_p": 0.8, "presence_penalty": 1.5}


def looping(text: str) -> bool:
    if len(text) < LOOP_WINDOW * (LOOP_REPEATS + 1):
        return False
    return text.count(text[-LOOP_WINDOW:]) > LOOP_REPEATS


def _post(body: dict) -> dict:
    """Streams the reply, so the timeout is for silence, not for the whole reply: a long requirements list at
    20-30 tokens/s takes minutes but never stalls. Returns the same shape as a non-streamed completion."""
    st = get_settings()
    model = body["model"]
    body = {**body, "stream": True, "stream_options": {"include_usage": True}}
    if not st.local_thinking:
        body["reasoning_effort"] = "none"  # Ollama: no <think> phase; servers without the field ignore it
    try:
        with _client() as c, c.stream("POST", "/chat/completions", json=body) as r:
            r.read() if r.status_code >= 400 or "event-stream" not in r.headers.get("content-type", "") else None
            if r.status_code == 404 or (r.status_code >= 400 and "not found" in r.text.lower()):
                raise StepError(f"The local model '{model}' isn't installed. Run: ollama pull {model}   (then click Retry)")
            if r.status_code >= 400:
                raise StepError(f"The local model server refused the request (HTTP {r.status_code}): {r.text[:300]}")
            if "event-stream" in r.headers.get("content-type", ""):
                try:
                    return _collect(r.iter_lines())
                except Looping:
                    if body.get("presence_penalty"):
                        raise StepError(f"The local model {model} kept repeating itself, twice. Retry, or use Claude "
                                        "for this step (AI menu at the top of the job).") from None
            else:
                try:
                    return r.json()  # a server that ignores stream
                except ValueError as e:
                    raise StepError(f"The local model server sent something that isn't JSON: {r.text[:200]}") from e
    except httpx.ConnectError as e:
        raise StepError(f"Can't reach the local model server at {st.local_base_url}. Start it (open the Ollama app, or "
                        "`ollama serve`), then click Retry. Or switch this job's AI back to Claude.") from e
    except httpx.TimeoutException as e:
        raise StepError(f"The local model {model} sent nothing for {st.local_timeout}s. Check that Ollama isn't stuck "
                        "(`ollama ps`), use a smaller model, or raise [local] timeout in config.toml, then Retry.") from e
    return _post({**body, **ANTI_LOOP})  # it looped: once more with sampling that discourages repeats


def _collect(lines) -> dict:
    """Server-sent chat.completion.chunk events -> one chat.completion dict (content, tool calls, usage)."""
    text: list[str] = []
    calls: dict[int, dict] = {}
    finish, usage = None, None
    for line in lines:
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if payload == "[DONE]":
            break
        try:
            chunk = json.loads(payload)
        except ValueError:
            continue
        if chunk.get("error"):
            raise StepError(f"The local model server stopped with an error: {str(chunk['error'])[:300]}")
        usage = chunk.get("usage") or usage
        for ch in chunk.get("choices") or []:
            delta = ch.get("delta") or {}
            text.append(delta.get("content") or "")
            if len(text) % 200 == 0 and looping("".join(text)):
                raise Looping
            for i, tc in enumerate(delta.get("tool_calls") or []):
                slot = calls.setdefault(tc.get("index", i), {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
                slot["id"] = tc.get("id") or slot["id"]
                fn = tc.get("function") or {}
                slot["function"]["name"] += fn.get("name") or ""
                args = fn.get("arguments")
                if isinstance(args, dict):
                    slot["function"]["arguments"] = args
                elif args:
                    slot["function"]["arguments"] += args
            finish = ch.get("finish_reason") or finish
    msg = {"role": "assistant", "content": "".join(text)}
    if calls:
        msg["tool_calls"] = [calls[k] for k in sorted(calls)]
    return {"choices": [{"message": msg, "finish_reason": finish}], "usage": usage or {}}


def _usage(data: dict) -> SimpleNamespace:
    u = data.get("usage") or {}
    return SimpleNamespace(input_tokens=u.get("prompt_tokens", 0), output_tokens=u.get("completion_tokens", 0))


def check_context(messages: list[dict], usage: SimpleNamespace, model: str) -> None:
    """Ollama cuts a prompt longer than its context length without an error. Catch it from the token count."""
    sent = sum(len(m["content"]) if isinstance(m.get("content"), str)
               else sum(len(p.get("text", "")) for p in m.get("content") or []) for m in messages)
    est = sent / 3.5  # rough tokens for English + YAML
    if usage.input_tokens and est > 4000 and usage.input_tokens < est * 0.6:
        raise StepError(
            f"The local model server read only {usage.input_tokens} of about {int(est)} prompt tokens: its context length "
            f"is too small for {model}. In Ollama: Settings > Context length 32k or more (or start it with "
            "OLLAMA_CONTEXT_LENGTH=32768 ollama serve), then click Retry.")


def strip_thinking(text: str) -> str:
    """Reasoning models (Qwen3, DeepSeek-R1) may put <think>...</think> before the answer."""
    return re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()


def chat(model: str, system: str, messages: list[dict], max_tokens: int, json_mode: bool = True):
    """One reply. Returns (text, usage, stop) like claude._call: stop is end_turn or max_tokens."""
    st = get_settings()
    msgs = [{"role": "system", "content": system}] + [
        {"role": m["role"], "content": _content(m["content"], st.local_vision)} for m in messages]
    body = {"model": model, "messages": msgs, "max_tokens": max_tokens, "temperature": 0.2}
    if json_mode:
        body["response_format"] = {"type": "json_object"}  # constrained JSON on servers that support it
    data = _post(body)
    usage = _usage(data)
    check_context(msgs, usage, model)
    choice = (data.get("choices") or [{}])[0]
    text = strip_thinking((choice.get("message") or {}).get("content") or "")
    stop = "max_tokens" if choice.get("finish_reason") == "length" else "end_turn"
    return text, usage, stop


def tool_schema(tool_schema_anthropic: dict) -> dict:
    return {"type": "function", "function": {
        "name": tool_schema_anthropic["name"], "description": tool_schema_anthropic["description"],
        "parameters": tool_schema_anthropic["input_schema"]}}


def start_messages(system: str, user_content) -> list[dict]:
    return [{"role": "system", "content": system},
            {"role": "user", "content": _content(user_content, get_settings().local_vision)}]


def agent_turn(model: str, messages: list[dict], tools: list[dict], max_tokens: int):
    """One model turn with tools. Appends the assistant message to `messages`.
    Returns (text, [(call_id, name, args or None if unreadable)], usage, stop)."""
    data = _post({"model": model, "messages": messages, "tools": tools, "max_tokens": max_tokens, "temperature": 0.2})
    usage = _usage(data)
    check_context(messages, usage, model)
    choice = (data.get("choices") or [{}])[0]
    msg = choice.get("message") or {}
    calls = []
    for i, tc in enumerate(msg.get("tool_calls") or []):
        fn = tc.get("function") or {}
        raw = fn.get("arguments")
        try:
            args = raw if isinstance(raw, dict) else json.loads(raw or "{}")
        except ValueError:
            args = None
        calls.append((tc.get("id") or f"call_{i}", fn.get("name", ""), args))
    messages.append({"role": "assistant", "content": msg.get("content") or "",
                     **({"tool_calls": msg["tool_calls"]} if msg.get("tool_calls") else {})})
    stop = "max_tokens" if choice.get("finish_reason") == "length" else "end_turn"
    return strip_thinking(msg.get("content") or ""), calls, usage, stop


def tool_result(messages: list[dict], call_id: str, name: str, content: str) -> None:
    messages.append({"role": "tool", "tool_call_id": call_id, "name": name, "content": content})


def status() -> dict:
    """Is the server up, and which of the configured models does it have?"""
    st = get_settings()
    out = {"base_url": st.local_base_url, "reachable": False, "installed": [], "configured": st.local_models,
           "missing": [], "vision": st.local_vision}
    try:
        with _client() as c:
            r = c.get("/models", timeout=3)
        r.raise_for_status()
        out["installed"] = sorted(m.get("id", "") for m in (r.json().get("data") or []))  # Ollama: null when none
        out["reachable"] = True
    except (httpx.HTTPError, ValueError):
        return out
    have = set(out["installed"]) | {m.removesuffix(":latest") for m in out["installed"]}
    out["missing"] = sorted({m for m in st.local_models.values() if m not in have and f"{m}:latest" not in have})
    return out
