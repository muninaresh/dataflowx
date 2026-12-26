"""AI provider access. Provider-agnostic, standard library only, configured by environment variables on the SERVER
(the key never reaches the browser, a log, an audit record or an error message).

  DFX_AI_PROVIDER   anthropic | openai        ("openai" = any OpenAI-compatible /chat/completions service: OpenAI, vLLM, Ollama ...)
  DFX_AI_MODEL      model name (required)
  DFX_AI_API_KEY    key (required for anthropic; optional for a local OpenAI-compatible server)
  DFX_AI_BASE_URL   optional service address, including the version part (e.g. http://ollama:11434/v1)
"""
import json
import os
import urllib.error
import urllib.request

BASE_URLS = {"anthropic": "https://api.anthropic.com/v1", "openai": "https://api.openai.com/v1"}


class LLMError(Exception):
    """A message that is safe to show to the user."""


def settings(env=None):
    env = os.environ if env is None else env
    get = lambda k: (env.get(k) or "").strip()
    return {"provider": get("DFX_AI_PROVIDER").lower(), "model": get("DFX_AI_MODEL"), "key": get("DFX_AI_API_KEY"),
            "base": get("DFX_AI_BASE_URL").rstrip("/")}


def status(env=None):
    s = settings(env)
    problem = None
    if not s["provider"]:
        problem = "No AI provider is configured. Set DFX_AI_PROVIDER, DFX_AI_MODEL and DFX_AI_API_KEY on the server, then restart the backend."
    elif s["provider"] not in BASE_URLS:
        problem = "DFX_AI_PROVIDER must be 'anthropic' or 'openai'."
    elif not s["model"]:
        problem = "DFX_AI_MODEL is not set on the server."
    elif not s["key"] and (s["provider"] == "anthropic" or not s["base"]):
        problem = "DFX_AI_API_KEY is not set on the server."
    return {"configured": problem is None, "provider": s["provider"] or None, "model": s["model"] or None, "message": problem}


def complete(system, messages, env=None, timeout=180):
    """One completion: system text + [{role: user|assistant, content}] -> the reply text."""
    state = status(env)
    if not state["configured"]:
        raise LLMError(state["message"])
    s = settings(env)
    base = s["base"] or BASE_URLS[s["provider"]]
    headers = {"Content-Type": "application/json"}
    if s["provider"] == "anthropic":
        url = base + "/messages"
        headers.update({"x-api-key": s["key"], "anthropic-version": "2023-06-01"})
        body = {"model": s["model"], "max_tokens": 8000, "system": system, "messages": messages}
    else:
        url = base + "/chat/completions"
        if s["key"]:
            headers["Authorization"] = "Bearer " + s["key"]
        body = {"model": s["model"], "messages": [{"role": "system", "content": system}] + messages}
    try:
        with urllib.request.urlopen(urllib.request.Request(url, json.dumps(body).encode(), headers), timeout=timeout) as res:
            data = json.load(res)
        if s["provider"] == "anthropic":
            if data.get("stop_reason") == "max_tokens":
                raise LLMError("The AI answer was cut off. Ask for fewer artifacts at a time.")
            return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        return data["choices"][0]["message"]["content"]
    except urllib.error.HTTPError as exc:      # the body may repeat request details: only the status is shown
        hint = {401: "the API key was refused", 403: "access was refused", 404: "the model or address was not found", 429: "the rate limit was reached"}.get(exc.code, "the request failed")
        raise LLMError(f"AI provider error {exc.code}: {hint}.")
    except (urllib.error.URLError, TimeoutError, OSError):
        raise LLMError("The AI provider could not be reached from the server.")
    except (KeyError, IndexError, TypeError, ValueError):
        raise LLMError("The AI provider sent an answer that could not be read.")
