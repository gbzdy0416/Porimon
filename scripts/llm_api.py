"""
Unified OpenAI-compatible chat API for thesis agents and PokeLLMon GPTPlayer.

All LLM HTTP calls (per-turn battle policy, long-term KAG summarization, etc.)
should go through ``chat_completion``.
"""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

try:
    from openai import OpenAI
except ImportError:  # pragma: no cover - optional at import time for non-LLM players
    OpenAI = None  # type: ignore[misc, assignment]

_WARNED_UNSUPPORTED: Set[str] = set()


@dataclass(frozen=True)
class ChatUsage:
    prompt_tokens: int = 0
    completion_tokens: int = 0


def resolve_openai_model(explicit: Optional[str] = None) -> str:
    model = (explicit or os.environ.get("OPENAI_MODEL") or "").strip()
    if not model:
        raise RuntimeError("OPENAI_MODEL is not set")
    return model


def resolve_service_tier(explicit: Optional[str] = None) -> Optional[str]:
    raw = explicit if explicit is not None else os.environ.get("OPENAI_SERVICE_TIER", "priority")
    tier = str(raw).strip()
    return tier or None


def resolve_reasoning_effort(explicit: Optional[str] = None) -> Optional[str]:
    """Thinking budget for reasoning models (e.g. low / medium / high)."""
    raw = explicit if explicit is not None else os.environ.get("OPENAI_REASONING_EFFORT", "medium")
    effort = str(raw).strip()
    return effort or None


def resolve_battle_max_output_tokens(explicit: Optional[int] = None) -> Optional[int]:
    """Optional cap from env only; no default (ablation protocol unchanged)."""
    if explicit is not None:
        return explicit if explicit > 0 else None
    for env_name in ("POKELLMON_MAX_OUTPUT_LENGTH", "OPENAI_BATTLE_MAX_OUTPUT_TOKENS"):
        raw = os.environ.get(env_name, "").strip()
        if not raw:
            continue
        try:
            n = int(raw)
            return n if n > 0 else None
        except (TypeError, ValueError):
            continue
    return None


def resolve_openai_timeout_seconds() -> float:
    raw = os.environ.get("OPENAI_TIMEOUT_SECONDS", "120").strip()
    try:
        return max(10.0, float(raw))
    except (TypeError, ValueError):
        return 120.0


def resolve_openai_base_url() -> Optional[str]:
    base = os.environ.get("OPENAI_BASE_URL", "").strip().rstrip("/")
    if not base:
        return None
    if not base.endswith("/v1"):
        base = f"{base}/v1"
    return base


def resolve_api_key(explicit: Optional[str] = None) -> str:
    key = (explicit or os.environ.get("OPENAI_API_KEY") or "").strip()
    if not key:
        raise RuntimeError("OPENAI_API_KEY is not set")
    return key


_CACHED_CLIENT: Optional["OpenAI"] = None
_CACHED_CLIENT_KEY: Optional[Tuple[str, Optional[str]]] = None
_CACHED_CLIENT_LOCK = threading.Lock()


def make_openai_client(*, api_key: Optional[str] = None) -> OpenAI:
    """Cached OpenAI client — avoids TCP/TLS handshake on every LLM call.

    Reuses the same ``OpenAI`` instance (and its underlying httpx connection pool)
    across calls when ``(api_key, base_url)`` are unchanged. This is critical for
    ablation runs that make thousands of per-turn API calls, now dispatched
    concurrently from many worker threads (see ``choose_move`` threading in
    ``gpt_player.py`` / ``agent_player.py``) — the shared client + connection
    pool is thread-safe (httpx.Client) and lets those calls actually overlap
    on the wire instead of paying a fresh handshake per call.
    """
    global _CACHED_CLIENT, _CACHED_CLIENT_KEY
    if OpenAI is None:
        raise RuntimeError("openai package is required for LLM calls")
    key = resolve_api_key(api_key)
    base = resolve_openai_base_url()
    cache_key = (key, base)
    if _CACHED_CLIENT is not None and _CACHED_CLIENT_KEY == cache_key:
        return _CACHED_CLIENT
    with _CACHED_CLIENT_LOCK:
        if _CACHED_CLIENT is not None and _CACHED_CLIENT_KEY == cache_key:
            return _CACHED_CLIENT
        timeout = resolve_openai_timeout_seconds()
        if base:
            client = OpenAI(api_key=key, base_url=base, timeout=timeout, max_retries=0)
        else:
            client = OpenAI(api_key=key, timeout=timeout, max_retries=0)
        _CACHED_CLIENT = client
        _CACHED_CLIENT_KEY = cache_key
        return client


def _message_content(message: Any) -> str:
    content = getattr(message, "content", None) or ""
    if str(content).strip():
        return str(content)
    reasoning = getattr(message, "reasoning_content", None)
    if reasoning:
        return str(reasoning)
    extra = getattr(message, "model_extra", None) or {}
    if isinstance(extra, dict) and extra.get("reasoning_content"):
        return str(extra["reasoning_content"])
    return str(content)


def _usage_from_response(response: Any) -> Optional[ChatUsage]:
    usage = getattr(response, "usage", None)
    if usage is None:
        return None
    return ChatUsage(
        prompt_tokens=int(getattr(usage, "prompt_tokens", None) or 0),
        completion_tokens=int(getattr(usage, "completion_tokens", None) or 0),
    )


def _warn_unsupported_param(name: str) -> None:
    if name in _WARNED_UNSUPPORTED:
        return
    _WARNED_UNSUPPORTED.add(name)
    print(
        f"[llm_api] warning: API rejected '{name}'; continuing without it "
        f"(model={os.environ.get('OPENAI_MODEL', '?')})",
        flush=True,
    )


def _create_completion(client: OpenAI, kwargs: Dict[str, Any], *, max_tokens: Optional[int]):
    """Call chat.completions.create with token-limit and provider-compat fallbacks."""

    def _call(use_completion_tokens: bool) -> Any:
        call_kwargs = dict(kwargs)
        if max_tokens is not None and max_tokens > 0:
            if use_completion_tokens:
                call_kwargs["max_completion_tokens"] = max_tokens
            else:
                call_kwargs["max_tokens"] = max_tokens
        return client.chat.completions.create(**call_kwargs)

    try:
        return _call(use_completion_tokens=True)
    except Exception as exc:
        err_msg = str(exc)
        if "param': 'stop'" in err_msg or 'param": "stop"' in err_msg:
            kwargs.pop("stop", None)
            return _call(use_completion_tokens=True)
        if "max_completion_tokens" in err_msg:
            return _call(use_completion_tokens=False)
        if "response_format" in err_msg:
            kwargs.pop("response_format", None)
            return _call(use_completion_tokens=True)
        if "temperature" in err_msg and (
            "unsupported" in err_msg.lower() or "unexpected keyword" in err_msg.lower()
        ):
            kwargs.pop("temperature", None)
            return _call(use_completion_tokens=True)
        if "reasoning_effort" in err_msg and (
            "unsupported" in err_msg.lower() or "unexpected keyword" in err_msg.lower()
        ):
            kwargs.pop("reasoning_effort", None)
            extra_body = kwargs.get("extra_body")
            if isinstance(extra_body, dict):
                extra_body.pop("reasoning_effort", None)
                if not extra_body:
                    kwargs.pop("extra_body", None)
            _warn_unsupported_param("reasoning_effort")
            return _call(use_completion_tokens=True)
        if "service_tier" in err_msg and (
            "unsupported" in err_msg.lower() or "unexpected keyword" in err_msg.lower()
        ):
            kwargs.pop("service_tier", None)
            _warn_unsupported_param("service_tier")
            return _call(use_completion_tokens=True)
        raise


def chat_completion(
    *,
    model: Optional[str] = None,
    user_prompt: str,
    system_prompt: str,
    api_key: Optional[str] = None,
    temperature: Optional[float] = 0.7,
    json_format: bool = False,
    stop: Optional[Sequence[str]] = None,
    max_tokens: Optional[int] = None,
    service_tier: Optional[str] = None,
    reasoning_effort: Optional[str] = None,
    cap_battle_output: bool = False,
) -> Tuple[str, Optional[ChatUsage]]:
    """
    Single OpenAI-compatible chat completion.

    Defaults (overridable via env): ``OPENAI_MODEL``, ``OPENAI_SERVICE_TIER=priority``,
    ``OPENAI_REASONING_EFFORT=medium``.

    Set ``cap_battle_output=True`` (or env ``POKELLMON_MAX_OUTPUT_LENGTH``) to limit
    completion tokens for per-turn battle JSON.

    Returns ``(assistant_text, usage_or_none)``.
    """
    client = make_openai_client(api_key=api_key)
    resolved_model = resolve_openai_model(model)
    tier = resolve_service_tier(service_tier)
    effort = resolve_reasoning_effort(reasoning_effort)
    if max_tokens is None and cap_battle_output:
        max_tokens = resolve_battle_max_output_tokens()
    messages: List[Dict[str, str]] = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]
    kwargs: Dict[str, Any] = {
        "model": resolved_model,
        "messages": messages,
        "stream": False,
    }
    # Reasoning models (e.g. gpt-5.6-terra) use reasoning_effort instead of temperature.
    # Sent via extra_body, not as a direct kwarg: the installed openai-python
    # version (1.55.3) doesn't have "reasoning_effort" in chat.completions.create's
    # typed signature, so passing it directly raises a *client-side*
    # "unexpected keyword argument" TypeError before any request is even sent —
    # extra_body bypasses that and puts it straight in the JSON request body,
    # which is also what actually disables "thinking" mode for local Ollama
    # hybrid-reasoning models (qwen3.x, deepseek-r1, ...) via reasoning_effort="none".
    if effort:
        kwargs["extra_body"] = {"reasoning_effort": effort}
    elif temperature is not None:
        kwargs["temperature"] = temperature
    if stop:
        kwargs["stop"] = list(stop)
    if json_format:
        kwargs["response_format"] = {"type": "json_object"}
    if tier:
        kwargs["service_tier"] = tier

    response = _create_completion(client, kwargs, max_tokens=max_tokens)
    text = _message_content(response.choices[0].message)
    return text, _usage_from_response(response)
