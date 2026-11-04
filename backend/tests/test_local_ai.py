"""Choosing Claude or a local model per job, and the local (OpenAI-compatible) client, against a mock server."""
from __future__ import annotations

import json

import httpx
import pytest
from pydantic import BaseModel

from tests.conftest import wait_for
from tests.test_runs import make_job


class Out(BaseModel):
    answer: str


@pytest.fixture
def local_server(monkeypatch):
    """A mock Ollama: /models, and /chat/completions answering from `replies` (a list of message dicts)."""
    from app.agents import claude, local

    state = {"replies": [], "requests": [], "models": ["qwen3:30b", "qwen3-coder:30b"], "prompt_tokens": None}

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/models"):
            return httpx.Response(200, json={"object": "list", "data": [{"id": m} for m in state["models"]] or None})
        body = json.loads(req.content)
        state["requests"].append(body)
        if body["model"] not in state["models"]:
            return httpx.Response(404, json={"error": {"message": f'model "{body["model"]}" not found, try pulling it first'}})
        msg = state["replies"].pop(0)
        chars = sum(len(m["content"]) if isinstance(m["content"], str) else 0 for m in body["messages"])
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", **msg},
                                                      "finish_reason": "tool_calls" if msg.get("tool_calls") else "stop"}],
                                         "usage": {"prompt_tokens": state["prompt_tokens"] or chars // 3, "completion_tokens": 7}})

    monkeypatch.setattr(local, "_client", lambda: httpx.Client(base_url="http://local.test/v1", transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(claude, "_fake", None)
    monkeypatch.setattr(claude, "_fake_agent", None)
    return state


def _job(client, sample_pdf) -> str:
    job_id = make_job(client, sample_pdf)
    wait_for(client, job_id)
    return job_id


def test_routing_follows_the_job_then_config(client, sample_pdf):
    from app.agents.claude import route

    job_id = _job(client, sample_pdf)
    assert route(job_id, "write") == ("claude", "claude-sonnet-5-5")
    job = client.get(f"/api/jobs/{job_id}").json()
    assert job["ai"] == {"choice": None, "routing": {"plan": "claude", "write": "claude", "fast": "claude"},
                         "models": {"plan": "claude-opus-5-5", "write": "claude-sonnet-5-5", "fast": "claude-haiku-5-5"}}
    r = client.patch(f"/api/jobs/{job_id}/ai", json={"provider": "local"})
    assert r.json()["routing"]["plan"] == "local" and r.json()["models"]["write"] == "qwen3-coder:30b"
    assert route(job_id, "plan") == ("local", "qwen3:30b") and route(job_id, "write") == ("local", "qwen3-coder:30b")
    assert client.patch(f"/api/jobs/{job_id}/ai", json={"provider": "gpt"}).status_code == 400
    client.patch(f"/api/jobs/{job_id}/ai", json={"provider": None})
    assert route(job_id, "plan") == ("claude", "claude-opus-5-5")


def test_ask_json_on_a_local_model(client, sample_pdf, local_server):
    from app.agents.claude import ask_json
    from app.db import session
    from app.db.models import LlmCall
    from sqlmodel import select

    job_id = _job(client, sample_pdf)
    client.patch(f"/api/jobs/{job_id}/ai", json={"provider": "local"})
    local_server["replies"] = [{"content": "<think>{not this}</think>\n{\"answer\": \"yes\"}"}]
    out = ask_json(job_id=job_id, step_key="s5_ids", model_kind="write", prompt="s5_ids", user="hello", schema=Out)
    assert out.answer == "yes"
    req = local_server["requests"][-1]
    assert req["model"] == "qwen3-coder:30b" and req["response_format"] == {"type": "json_object"}
    assert req["messages"][0]["role"] == "system" and req["messages"][1] == {"role": "user", "content": "hello"}
    with session() as s:
        call = s.exec(select(LlmCall).where(LlmCall.job_id == job_id, LlmCall.step_key == "s5_ids")).all()[-1]
    assert call.model == "local:qwen3-coder:30b" and call.ok and call.output_tokens == 7


def test_agent_loop_on_a_local_model(client, sample_pdf, local_server):
    from app.agents.claude import Tool, run_agent

    job_id = _job(client, sample_pdf)
    client.patch(f"/api/jobs/{job_id}/ai", json={"provider": "local"})
    wrote = {}
    tools = [Tool("write_file", "Write", {"path": {"type": "string"}, "content": {"type": "string"}},
                  lambda a: wrote.update({a["path"]: a["content"]}) or "Wrote it")]
    local_server["replies"] = [
        {"content": "", "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "write_file", "arguments": "{bad"}}]},
        {"content": "", "tool_calls": [{"id": "c2", "type": "function",
                                        "function": {"name": "write_file", "arguments": {"path": "a.yaml", "content": "x: 1"}}}]},
        {"content": "<think>done?</think>Wrote a.yaml"},
    ]
    out = run_agent(job_id=job_id, step_key="s6_write_flows", model_kind="write", prompt="s6_write_flow", user="go", tools=tools)
    assert out == "Wrote a.yaml" and wrote == {"a.yaml": "x: 1"}
    second, third = local_server["requests"][1], local_server["requests"][2]
    assert second["tools"][0]["function"]["name"] == "write_file"
    assert second["messages"][-1]["role"] == "tool" and "not valid JSON" in second["messages"][-1]["content"]
    assert third["messages"][-1] == {"role": "tool", "tool_call_id": "c2", "name": "write_file", "content": "Wrote it"}


def test_local_errors_say_what_to_do(client, sample_pdf, local_server, monkeypatch):
    from app.agents import local
    from app.agents.claude import ask_json
    from app.engine.context import StepError

    job_id = _job(client, sample_pdf)
    client.patch(f"/api/jobs/{job_id}/ai", json={"provider": "local"})
    local_server["models"] = ["qwen3:30b"]
    with pytest.raises(StepError, match="ollama pull qwen3-coder:30b"):
        ask_json(job_id=job_id, step_key="x", model_kind="write", prompt="s5_ids", user="hi", schema=Out)

    local_server["replies"] = [{"content": "{\"answer\": \"cut\"}"}]
    local_server["prompt_tokens"] = 2048
    with pytest.raises(StepError, match="context length"):
        ask_json(job_id=job_id, step_key="x", model_kind="plan", prompt="s5_ids", user="word " * 20000, schema=Out)

    def refuse(req):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(local, "_client", lambda: httpx.Client(base_url="http://local.test/v1", transport=httpx.MockTransport(refuse)))
    with pytest.raises(StepError, match="Start it"):
        ask_json(job_id=job_id, step_key="x", model_kind="plan", prompt="s5_ids", user="hi", schema=Out)


def test_ai_status_and_new_job_choice(client, sample_pdf, local_server):
    local_server["models"] = ["qwen3:30b"]
    st = client.get("/api/ai/status").json()
    assert st["local"]["reachable"] and st["local"]["installed"] == ["qwen3:30b"]
    assert st["local"]["missing"] == ["qwen3-coder:30b"] and st["routing"]["plan"] == "claude"
    files = {"prd": ("prd.pdf", sample_pdf.open("rb"), "application/pdf")}
    data = {"name": "Local job", "app": "standalone", "environment": "uat", "web_url": "https://x.test",
            "figma_links": "https://www.figma.com/design/KEY123/x", "ai_provider": "local", "dry_run": "true"}
    job = client.post("/api/jobs", data=data, files=files).json()
    assert job["ai"]["choice"] == "local"
    assert client.post("/api/jobs", data={**data, "ai_provider": "gpt"}, files=files).status_code == 400


def test_streamed_replies_and_thinking_off(client, sample_pdf, monkeypatch):
    """Ollama streams: content and tool-call deltas are joined, usage comes in the last chunk; thinking is off."""
    from app.agents import claude, local

    sent = []

    def sse(*chunks):
        return "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        sent.append(body)
        if body.get("tools"):
            text = sse({"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "write_file", "arguments": '{"path": '}}]}}]},
                       {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": '"a.yaml"}'}}]}, "finish_reason": "tool_calls"}]},
                       {"choices": [], "usage": {"prompt_tokens": 5, "completion_tokens": 3}})
        else:
            text = sse({"choices": [{"delta": {"content": '{"answer": '}}]},
                       {"choices": [{"delta": {"content": '"streamed"}'}, "finish_reason": "stop"}]},
                       {"choices": [], "usage": {"prompt_tokens": 4, "completion_tokens": 6}})
        return httpx.Response(200, text=text, headers={"content-type": "text/event-stream"})

    monkeypatch.setattr(local, "_client", lambda: httpx.Client(base_url="http://local.test/v1", transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(claude, "_fake", None)
    text, usage, stop = local.chat("qwen3:30b", "sys", [{"role": "user", "content": "hi"}], 100)
    assert text == '{"answer": "streamed"}' and usage.output_tokens == 6 and stop == "end_turn"
    assert sent[0]["stream"] and sent[0]["reasoning_effort"] == "none"
    msgs = local.start_messages("sys", "go")
    _, calls, usage, _ = local.agent_turn("qwen3-coder:30b", msgs, [{"type": "function", "function": {"name": "write_file"}}], 100)
    assert calls == [("c1", "write_file", {"path": "a.yaml"})] and usage.input_tokens == 5
    assert msgs[-1]["tool_calls"][0]["function"]["arguments"] == '{"path": "a.yaml"}'


def test_a_looping_reply_is_cut_and_retried_once(client, sample_pdf, monkeypatch):
    from app.agents import claude, local
    from app.engine.context import StepError

    sent = []
    loop_twice = {"n": 2}

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        sent.append(body)
        if loop_twice["n"]:
            loop_twice["n"] -= 1
            piece = {"choices": [{"delta": {"content": '{"text": "The share button opens the sheet", "screen": "Share"}, '}}]}
            chunks = [{"choices": [{"delta": {"content": '{"requirements": ['}}]}] + [piece] * 3000
        else:
            chunks = [{"choices": [{"delta": {"content": '{"answer": "ok"}'}, "finish_reason": "stop"}]}]
        text = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
        return httpx.Response(200, text=text, headers={"content-type": "text/event-stream"})

    monkeypatch.setattr(local, "_client", lambda: httpx.Client(base_url="http://local.test/v1", transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(claude, "_fake", None)
    loop_twice["n"] = 1
    text, _, _ = local.chat("qwen3:30b", "sys", [{"role": "user", "content": "hi"}], 100)
    assert text == '{"answer": "ok"}' and len(sent) == 2
    assert "presence_penalty" not in sent[0] and sent[1]["presence_penalty"] == 1.5
    loop_twice["n"] = 2
    with pytest.raises(StepError, match="repeating itself"):
        local.chat("qwen3:30b", "sys", [{"role": "user", "content": "hi"}], 100)
    assert not local.looping('{"requirements": [' + ", ".join(f'{{"id": "REQ-{i}", "text": "Item {i} is shown"}}' for i in range(300)))
    # step 5: many cases with the same elements, pretty-printed, are not a loop
    els = [{"screen": "Overview: Digital Visiting Card", "element": "Share", "semantics_id": "commwiz_share_sheet",
            "existing": True}, {"screen": "Confirm Recipient", "element": "Recipient Continue",
                                "semantics_id": "commwiz_share_recipient_continue", "existing": True},
           {"screen": "Send on Whatapp", "element": "Send Status Success", "semantics_id": "commwiz_share_send_success",
            "existing": True}]
    ids = json.dumps({"cases": [{"tc_id": f"TC-CSFL-{i:03d}", "elements": els} for i in range(10)]}, indent=2)
    assert not any(local.looping(ids[:n]) for n in range(1000, len(ids), 50))  # checked while it streams
