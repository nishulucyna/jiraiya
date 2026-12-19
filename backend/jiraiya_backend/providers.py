"""Inference adapters for Jiraiya.

Each provider receives the exact messages the memory engine compiled and
returns text plus optional usage. Provider objects hold connection settings
only; they never see the story database.

Safety rules enforced here:
- Local endpoints must be loopback hosts; environment proxies are bypassed.
- Hosted endpoints must be HTTPS with normal certificate checks.
- Redirects are never followed.
- Keys go only into the Authorization header and are scrubbed from errors.
"""

from __future__ import annotations

import ipaddress
import json
import socket
import ssl
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
LOCAL_TIMEOUT = 120
API_TIMEOUT = 120
LIST_TIMEOUT = 4

API_PRESETS = {
    "OpenAI": "https://api.openai.com/v1",
    "OpenRouter": "https://openrouter.ai/api/v1",
    "Groq": "https://api.groq.com/openai/v1",
    "Mistral": "https://api.mistral.ai/v1",
    "Custom (OpenAI-compatible)": "",
}
LOCAL_RUNNERS = {
    "Ollama": "http://127.0.0.1:11434",
    "OpenAI-compatible (LM Studio / llama.cpp)": "http://127.0.0.1:1234/v1",
}


class ProviderError(Exception):
    """Short, sanitized, user-facing error with a corrective action."""

    def __init__(self, message: str, action: str = "", kind: str = "error"):
        super().__init__(message)
        self.message = message
        self.action = action
        self.kind = kind  # connection, timeout, auth, model, quota, param, context, empty, malformed

    def __str__(self):
        return f"{self.message} {self.action}".strip()


@dataclass
class GenConfig:
    model: str
    max_output: int
    temperature: float | None = None
    num_ctx: int | None = None          # Ollama only, explicit opt-in
    disable_thinking: bool = False      # Ollama only, explicit opt-in
    token_field: str = "max_completion_tokens"  # OpenAI-compatible


@dataclass
class GenResult:
    text: str
    model: str
    finish_reason: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    truncated: bool = False
    warnings: list = field(default_factory=list)


# ---------------------------------------------------------------------- URL checks
def validate_local_url(url: str) -> str:
    url = (url or "").strip().rstrip("/")
    p = urllib.parse.urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise ProviderError("Local URL must look like http://127.0.0.1:11434.", kind="config")
    if p.username or p.password or p.query or p.fragment:
        raise ProviderError("Local URL must not contain credentials, a query or a fragment.", kind="config")
    host = p.hostname.lower()
    ok = host in LOCAL_HOSTS
    if not ok:
        try:
            ok = ipaddress.ip_address(host).is_loopback
        except ValueError:
            ok = False
    if not ok:
        raise ProviderError("Local mode only connects to this computer (localhost / 127.0.0.1)."
                            " Use API mode for remote servers.", kind="config")
    return url


def validate_api_url(url: str) -> str:
    url = (url or "").strip().rstrip("/")
    p = urllib.parse.urlparse(url)
    if p.scheme != "https" or not p.hostname:
        raise ProviderError("API base URL must start with https://.", kind="config")
    if p.username or p.password or p.query or p.fragment:
        raise ProviderError("API base URL must not contain credentials, a query or a fragment.",
                            kind="config")
    return url


def host_of(url: str) -> str:
    try:
        p = urllib.parse.urlparse(url)
        return (p.hostname or "") + (f":{p.port}" if p.port else "")
    except ValueError:
        return ""


def chat_completions_url(base: str) -> str:
    base = base.rstrip("/")
    if base.endswith("/chat/completions"):
        return base
    return base + "/chat/completions"


# ---------------------------------------------------------------------- HTTP
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ProviderError(f"The server tried to redirect (HTTP {code}); redirects are not followed.",
                            "Check the URL.", kind="connection")


def _opener(local: bool):
    handlers = [_NoRedirect()]
    if local:
        handlers.append(urllib.request.ProxyHandler({}))  # never route loopback through a proxy
    else:
        handlers.append(urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    return urllib.request.build_opener(*handlers)


def _scrub(text: str, secret: str | None) -> str:
    text = " ".join(str(text).split())[:240]
    if secret:
        text = text.replace(secret, "[key]")
    return text


def _error_detail(body: bytes, secret) -> str:
    try:
        data = json.loads(body.decode("utf-8", "replace"))
    except ValueError:
        return ""
    err = data.get("error") if isinstance(data, dict) else None
    if isinstance(err, dict):
        err = err.get("message") or err.get("code") or ""
    if not isinstance(err, str):
        err = data.get("message", "") if isinstance(data, dict) else ""
    return _scrub(err or "", secret)


def _classify(status: int, detail: str, local: bool) -> ProviderError:
    d = detail.lower()
    if any(w in d for w in ("context length", "context_length", "maximum context", "too many tokens",
                            "prompt is too long", "too long", "context window", "exceeds")):
        return ProviderError(f"The model rejected the prompt as too large. {detail}",
                             "Lower the writer cap (B) or W and rebuild.", kind="context")
    if status in (401, 403):
        return ProviderError(f"Authentication failed (HTTP {status}). {detail}",
                             "Check or re-enter the API key.", kind="auth")
    if status == 404 or "not found" in d or "does not exist" in d:
        return ProviderError(f"Model or endpoint not found (HTTP {status}). {detail}",
                             "Check the model ID and base URL." + (" Run `ollama list`." if local else ""),
                             kind="model")
    if status == 429 or "quota" in d or "rate limit" in d:
        return ProviderError(f"Rate limit or quota reached (HTTP {status}). {detail}",
                             "Wait, or check your plan and billing.", kind="quota")
    if status in (400, 422) and any(w in d for w in ("max_completion_tokens", "max_tokens", "unsupported",
                                                     "unrecognized", "unknown parameter", "temperature",
                                                     "not supported", "think")):
        hint = "Switch the output-limit field (max_tokens / max_completion_tokens)"
        if "temperature" in d:
            hint = "Clear the temperature in Story settings"
        elif "think" in d:
            hint = "Turn off 'Disable thinking'"
        return ProviderError(f"The server rejected a parameter (HTTP {status}). {detail}", hint + ".",
                             kind="param")
    if status >= 500:
        return ProviderError(f"The server had an error (HTTP {status}). {detail}",
                             "Try again later or check the runner.", kind="server")
    return ProviderError(f"Request failed (HTTP {status}). {detail}", "Check the connection settings.",
                         kind="error")


def _request(url, payload=None, headers=None, local=True, timeout=60, secret=None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method="POST" if data is not None else "GET")
    req.add_header("Accept", "application/json")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with _opener(local).open(req, timeout=timeout) as resp:
            body = resp.read()
    except ProviderError:
        raise
    except urllib.error.HTTPError as e:
        try:
            body = e.read()
        except Exception:
            body = b""
        raise _classify(e.code, _error_detail(body, secret), local) from None
    except urllib.error.URLError as e:
        reason = e.reason
        if isinstance(reason, (socket.timeout, TimeoutError)):
            raise ProviderError("The request timed out.", "The model may still be loading; try again"
                                " or use a smaller model.", kind="timeout") from None
        if isinstance(reason, ssl.SSLError):
            raise ProviderError("Secure connection failed (TLS certificate check).",
                                "Check the API URL.", kind="connection") from None
        if local:
            raise ProviderError("Cannot reach the local runner.",
                                "Start it (for Ollama: open the Ollama app or run `ollama serve`)"
                                " and check the URL.", kind="connection") from None
        raise ProviderError("Cannot reach the API host.", "Check the URL and your internet connection.",
                            kind="connection") from None
    except (socket.timeout, TimeoutError):
        raise ProviderError("The request timed out.", "The model may still be loading; try again"
                            " or use a smaller model.", kind="timeout") from None
    except (ConnectionError, OSError):
        raise ProviderError("The connection was interrupted.", "Check that the server is running.",
                            kind="connection") from None
    try:
        return json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise ProviderError("The server returned a response that is not JSON.",
                            "Check that the URL points at the right API.", kind="malformed") from None


# ---------------------------------------------------------------------- hardware
def gpu_memory() -> list[dict]:
    """GPU name and memory in MiB via nvidia-smi when available; empty list otherwise."""
    import shutil
    import subprocess
    exe = shutil.which("nvidia-smi")
    if not exe:
        return []
    try:
        out = subprocess.run([exe, "--query-gpu=name,memory.used,memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=4,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return []
    gpus = []
    for line in out.stdout.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) == 3 and parts[1].isdigit() and parts[2].isdigit():
            gpus.append({"name": parts[0], "used": int(parts[1]), "total": int(parts[2])})
    return gpus


# ---------------------------------------------------------------------- adapters
class OllamaProvider:
    name = "Ollama"

    def __init__(self, base_url: str):
        self.base = validate_local_url(base_url)
        self.local = True

    def destination(self):
        return host_of(self.base)

    def list_models(self) -> list[str]:
        data = _request(self.base + "/api/tags", local=True, timeout=LIST_TIMEOUT)
        models = data.get("models") if isinstance(data, dict) else None
        if not isinstance(models, list):
            raise ProviderError("Unexpected reply from /api/tags.", "Is this an Ollama server?",
                                kind="malformed")
        return sorted(m.get("name") for m in models if isinstance(m, dict) and m.get("name"))

    def running_context(self, model: str) -> int | None:
        """Ask the runner which context length the loaded model actually uses (no inference)."""
        try:
            data = _request(self.base + "/api/ps", local=True, timeout=LIST_TIMEOUT)
        except ProviderError:
            return None
        for m in (data.get("models") or []) if isinstance(data, dict) else []:
            if isinstance(m, dict) and model in (m.get("name"), m.get("model")):
                v = m.get("context_length")
                return int(v) if isinstance(v, int) and v > 0 else None
        return None

    def loaded_models(self) -> list[dict]:
        """Models currently held in memory by Ollama, with their VRAM use (no inference)."""
        data = _request(self.base + "/api/ps", local=True, timeout=LIST_TIMEOUT)
        out = []
        for m in (data.get("models") or []) if isinstance(data, dict) else []:
            if isinstance(m, dict):
                out.append({"name": m.get("name") or m.get("model"), "size": m.get("size") or 0,
                            "vram": m.get("size_vram") or 0, "context": m.get("context_length")})
        return out

    def model_max_context(self, model: str) -> int | None:
        """The context length the model itself supports (from /api/show), not what the runner uses."""
        try:
            data = _request(self.base + "/api/show", {"model": model}, local=True, timeout=LIST_TIMEOUT)
        except ProviderError:
            return None
        info = data.get("model_info") if isinstance(data, dict) else None
        if isinstance(info, dict):
            for k, val in info.items():
                if k.endswith(".context_length") and isinstance(val, int) and val > 0:
                    return val
        return None

    def unload(self, model: str, timeout: float = 3):
        """Ask Ollama to free the model from GPU/RAM now (keep_alive 0). Sends no story text."""
        _request(self.base + "/api/generate", {"model": model, "keep_alive": 0}, local=True, timeout=timeout)

    def generate(self, messages, cfg: GenConfig) -> GenResult:
        if not cfg.model:
            raise ProviderError("No local model selected.", "Pick or type a model ID.", kind="config")
        options = {"num_predict": int(cfg.max_output)}
        if cfg.temperature is not None:
            options["temperature"] = float(cfg.temperature)
        if cfg.num_ctx:
            options["num_ctx"] = int(cfg.num_ctx)
        payload = {"model": cfg.model, "messages": messages, "stream": False, "options": options}
        if cfg.disable_thinking:
            payload["think"] = False
        data = _request(self.base + "/api/chat", payload, local=True, timeout=LOCAL_TIMEOUT)
        if not isinstance(data, dict) or not isinstance(data.get("message"), dict):
            raise ProviderError("Unexpected reply from Ollama.", "Check the runner version.", kind="malformed")
        if data.get("error"):
            raise _classify(400, _scrub(data["error"], None), True)
        msg = data["message"]
        text = (msg.get("content") or "").strip()
        reason = data.get("done_reason")
        res = GenResult(text=text, model=data.get("model") or cfg.model, finish_reason=reason,
                        input_tokens=data.get("prompt_eval_count"), output_tokens=data.get("eval_count"),
                        truncated=reason == "length")
        if not text:
            if msg.get("thinking"):
                raise ProviderError("The model spent its whole output budget thinking and returned no prose.",
                                    "Enable 'Disable thinking' or raise the output reserve (O).", kind="empty")
            raise ProviderError("The model returned an empty reply.", "Try again or raise the output reserve (O).",
                                kind="empty")
        return res


class OpenAICompatProvider:
    name = "OpenAI-compatible"

    def __init__(self, base_url: str, api_key: str | None = None, local: bool = False):
        self.local = local
        self.base = validate_local_url(base_url) if local else validate_api_url(base_url)
        self._key = api_key if not local else None
        if not local and not api_key:
            raise ProviderError("No API key entered.", "Paste your key into the key field.", kind="auth")

    def destination(self):
        return host_of(self.base)

    def _headers(self):
        return {"Authorization": f"Bearer {self._key}"} if self._key else {}

    def list_models(self) -> list[str]:
        data = _request(self.base + "/models", headers=self._headers(), local=self.local,
                        timeout=LIST_TIMEOUT if self.local else 15, secret=self._key)
        items = data.get("data") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise ProviderError("Unexpected reply from /models.", "Check the base URL.", kind="malformed")
        return sorted(m.get("id") for m in items if isinstance(m, dict) and m.get("id"))

    def generate(self, messages, cfg: GenConfig) -> GenResult:
        if not cfg.model:
            raise ProviderError("No model ID entered.", "Type the model ID.", kind="config")
        field_name = "max_tokens" if cfg.token_field == "max_tokens" else "max_completion_tokens"
        payload = {"model": cfg.model, "messages": messages, "stream": False,
                   field_name: int(cfg.max_output)}
        if cfg.temperature is not None:
            payload["temperature"] = float(cfg.temperature)
        data = _request(chat_completions_url(self.base), payload, headers=self._headers(),
                        local=self.local, timeout=LOCAL_TIMEOUT if self.local else API_TIMEOUT,
                        secret=self._key)
        try:
            choice = data["choices"][0]
            content = choice.get("message", {}).get("content")
        except (KeyError, IndexError, TypeError, AttributeError):
            raise ProviderError("The reply had no choices.", "Check that the endpoint is Chat Completions"
                                " compatible.", kind="malformed") from None
        if isinstance(content, list):  # some servers return content parts
            content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
        text = (content or "").strip()
        reason = choice.get("finish_reason")
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        res = GenResult(text=text, model=data.get("model") or cfg.model, finish_reason=reason,
                        input_tokens=usage.get("prompt_tokens"), output_tokens=usage.get("completion_tokens"),
                        truncated=reason == "length")
        if not text:
            if reason == "length":
                raise ProviderError("The output limit was used up before any prose (reasoning models"
                                    " count hidden reasoning).", "Raise the output reserve (O).", kind="empty")
            raise ProviderError("The model returned an empty reply.", "Try again or choose another model.",
                                kind="empty")
        return res

    def forget_key(self):
        self._key = None
