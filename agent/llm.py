"""One small layer over the language-model providers (Gemini, Anthropic, OpenAI).

Everything the rest of the app sees is the same: a list of *turns* and a list of *tools* go in, and an ``LLMReply``
(text, tool calls, token use) comes out. Each provider class only says how to build its request and how to read its
answer; the HTTP call, the limits and the error handling are shared. The provider and model are chosen in ``.env``:

    AGENT_PROVIDER=gemini        # gemini, anthropic or openai
    AGENT_MODEL=                 # optional, each provider has a default
    AGENT_API_KEY=...            # or GEMINI_API_KEY / ANTHROPIC_API_KEY / OPENAI_API_KEY

Turns are plain dicts:
    {"role": "user", "text": "..."}
    {"role": "assistant", "text": "...", "calls": [{"id": "...", "name": "...", "args": {...}}]}
    {"role": "tool", "results": [{"id": "...", "name": "...", "content": "<json text>"}]}
"""
import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass, field

from django.conf import settings


class AgentUnavailable(Exception):
    """The agent cannot answer right now (not configured, switched off, provider down). The message is safe to show."""


@dataclass
class LLMReply:
    text: str = ""
    calls: list = field(default_factory=list)      # [{"id", "name", "args"}]
    input_tokens: int = 0
    output_tokens: int = 0


class Provider:
    name = ""
    default_model = ""

    def request(self, model, key, system, turns, tools):
        """Return (url, headers, body) for one call."""
        raise NotImplementedError

    def parse(self, data):
        """Turn the provider's JSON answer into an LLMReply."""
        raise NotImplementedError


class Gemini(Provider):
    name, default_model = "gemini", "gemini-2.5-flash"

    def request(self, model, key, system, turns, tools):
        contents = []
        for t in turns:
            if t["role"] == "user":
                contents.append({"role": "user", "parts": [{"text": t["text"]}]})
            elif t["role"] == "assistant":
                parts = ([{"text": t["text"]}] if t.get("text") else []) + [
                    {"functionCall": {"name": c["name"], "args": c["args"]}} for c in t.get("calls", [])]
                contents.append({"role": "model", "parts": parts})
            else:
                contents.append({"role": "user", "parts": [
                    {"functionResponse": {"name": r["name"], "response": {"result": r["content"]}}} for r in t["results"]]})
        body = {"systemInstruction": {"parts": [{"text": system}]}, "contents": contents}
        if tools:
            body["tools"] = [{"functionDeclarations": [
                {"name": t["name"], "description": t["description"], **({"parameters": t["parameters"]} if t["parameters"]["properties"] else {})}
                for t in tools]}]
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        return url, {"x-goog-api-key": key}, body

    def parse(self, data):
        parts = ((data.get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
        usage = data.get("usageMetadata", {})
        calls = [{"id": f"call{i}", "name": p["functionCall"]["name"], "args": p["functionCall"].get("args") or {}}
                 for i, p in enumerate(p for p in parts if "functionCall" in p)]
        return LLMReply("".join(p.get("text", "") for p in parts), calls,
                        usage.get("promptTokenCount", 0), usage.get("candidatesTokenCount", 0))


class Anthropic(Provider):
    name, default_model = "anthropic", "claude-sonnet-5-5"

    def request(self, model, key, system, turns, tools):
        messages = []
        for t in turns:
            if t["role"] == "user":
                messages.append({"role": "user", "content": t["text"]})
            elif t["role"] == "assistant":
                blocks = ([{"type": "text", "text": t["text"]}] if t.get("text") else []) + [
                    {"type": "tool_use", "id": c["id"], "name": c["name"], "input": c["args"]} for c in t.get("calls", [])]
                messages.append({"role": "assistant", "content": blocks})
            else:
                messages.append({"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": r["id"], "content": r["content"]} for r in t["results"]]})
        body = {"model": model, "max_tokens": 1500, "system": system, "messages": messages}
        if tools:
            body["tools"] = [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]} for t in tools]
        return "https://api.anthropic.com/v1/messages", {"x-api-key": key, "anthropic-version": "2023-06-01"}, body

    def parse(self, data):
        blocks = data.get("content") or []
        usage = data.get("usage", {})
        return LLMReply("".join(b.get("text", "") for b in blocks if b.get("type") == "text"),
                        [{"id": b["id"], "name": b["name"], "args": b.get("input") or {}} for b in blocks if b.get("type") == "tool_use"],
                        usage.get("input_tokens", 0), usage.get("output_tokens", 0))


class OpenAI(Provider):
    name, default_model = "openai", "gpt-4.1-mini"

    def request(self, model, key, system, turns, tools):
        messages = [{"role": "system", "content": system}]
        for t in turns:
            if t["role"] == "user":
                messages.append({"role": "user", "content": t["text"]})
            elif t["role"] == "assistant":
                message = {"role": "assistant", "content": t.get("text") or None}
                if t.get("calls"):
                    message["tool_calls"] = [{"id": c["id"], "type": "function",
                                              "function": {"name": c["name"], "arguments": json.dumps(c["args"])}} for c in t["calls"]]
                messages.append(message)
            else:
                messages += [{"role": "tool", "tool_call_id": r["id"], "content": r["content"]} for r in t["results"]]
        body = {"model": model, "messages": messages}
        if tools:
            body["tools"] = [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                               "parameters": t["parameters"]}} for t in tools]
        return "https://api.openai.com/v1/chat/completions", {"Authorization": f"Bearer {key}"}, body

    def parse(self, data):
        message = (data.get("choices") or [{}])[0].get("message", {})
        usage = data.get("usage", {})
        calls = [{"id": c["id"], "name": c["function"]["name"], "args": json.loads(c["function"].get("arguments") or "{}")}
                 for c in message.get("tool_calls") or []]
        return LLMReply(message.get("content") or "", calls, usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0))


PROVIDERS = {p.name: p() for p in (Gemini, Anthropic, OpenAI)}


def configured_provider():
    """(provider, model, key) from the settings, or AgentUnavailable with a message that says what is missing."""
    if not settings.AGENT_ENABLED:
        raise AgentUnavailable("The assistant is switched off.")
    provider = PROVIDERS.get(settings.AGENT_PROVIDER)
    if provider is None:
        raise AgentUnavailable(f"AGENT_PROVIDER must be one of: {', '.join(PROVIDERS)}.")
    key = settings.AGENT_API_KEY or os.getenv(f"{provider.name.upper()}_API_KEY", "")
    if not key:
        raise AgentUnavailable("The assistant is not set up yet: add AGENT_API_KEY to the .env file.")
    return provider, settings.AGENT_MODEL or provider.default_model, key


def complete(system, turns, tools):
    """Ask the configured model. ``tools`` is a list of {"name", "description", "parameters"} (JSON schema)."""
    provider, model, key = configured_provider()
    url, headers, body = provider.request(model, key, system, turns, tools)
    http = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json", **headers}, method="POST")
    try:
        with urllib.request.urlopen(http, timeout=settings.AGENT_TIMEOUT_SECONDS) as response:
            data = json.loads(response.read())
    except urllib.error.HTTPError as exc:      # the body can echo the request, so never put it in the message
        raise AgentUnavailable(f"The language model refused the request (HTTP {exc.code}). Check the key and model name.") from exc
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        raise AgentUnavailable("The language model could not be reached. Try again in a moment.") from exc
    return provider.parse(data), provider.name, model
