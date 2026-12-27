"""Groq chat completions through the ``Provider`` contract, on the standard library alone.

Nothing here reads the environment, picks a model or retries. Errors never carry the key, the
prompt or what Groq sent back.
"""

from __future__ import annotations

import contextlib
import json
import logging
import math
import time
from typing import Any

from kernvix import _http
from kernvix.errors import ProviderError, ProviderTimeout, _is_secret, _setting_error
from kernvix.providers import ModelRequest, ModelResponse
from kernvix.runtime import MAX_TOKENS, current_run

__all__ = ["GroqProvider"]

_URL = "https://api.groq.com/openai/v1/chat/completions"
_STOP_REASONS = {"stop": "end_turn", "length": "max_tokens"}
_logger = logging.getLogger("kernvix.providers")


def _count(value: Any) -> int | None:
    return value if type(value) is int and 0 <= value <= MAX_TOKENS else None


def _retry_after(value: str | None) -> float | None:
    try:
        seconds = float(value or "")
    except ValueError:
        return None
    return seconds if math.isfinite(seconds) and seconds >= 0 else None


def _rejected(status: int, headers: Any) -> ProviderError:
    wait = None
    if status in (401, 403):
        reason = "the credentials were rejected"
    elif status == 429:
        wait = _retry_after(headers.get("retry-after"))
        reason = "the rate limit was reached; nothing was retried"
        if wait is not None:
            reason += f", retry after {wait:g} s"
    else:
        reason = "the request failed"
    return ProviderError(f"groq: {reason} (HTTP {status})", status=status, retry_after_s=wait)


def _log_failure(error: ProviderError, started: float) -> None:
    """Tie a failed call to its run, also when the handler catches the error."""
    run = current_run()
    _logger.warning(
        "provider call failed",
        extra={
            "run_id": None if run is None else run.run_id,
            "provider": "groq",
            "error_type": type(error).__name__,
            "http_status": error.status,
            "latency_ms": round((time.perf_counter() - started) * 1000, 3),
        },
    )


class GroqProvider:
    """One model on Groq. The caller names the model and passes the key.

    ``timeout_s`` limits connecting and each read, and is checked between reads. It is not a
    hard limit on the whole call: a slow answer can overrun it by up to one more read.

    Inside an ``App`` run, the token counts Groq reports are recorded once; a count it leaves
    out stays unknown, and so do the totals after a failed call. Groq reports no cost, so none
    is recorded.
    """

    def __init__(
        self,
        *,
        model: str,
        api_key: str,
        timeout_s: float = 30.0,
        transport: _http.Transport | None = None,
    ) -> None:
        if not isinstance(model, str) or not model.strip() or not model.isprintable():
            raise _setting_error("model: must name a Groq model")
        if not (isinstance(api_key, str) and _is_secret(api_key)):
            raise _setting_error("api_key: must be a non-empty key without spaces")
        if not (type(timeout_s) in (int, float) and 0 < timeout_s <= 600):
            raise _setting_error("timeout_s: must be a number of seconds above 0 and at most 600")
        self._model = model
        self._api_key = api_key
        self._timeout_s = float(timeout_s)
        self._transport = transport or _http.send

    def _report(
        self, model: str | None, input_tokens: int | None, output_tokens: int | None
    ) -> None:
        run = current_run()
        if run is None:
            return
        # Groq's answer can repeat the prompt or the key: only the configured name is logged.
        label = None
        if model is not None:
            known = model == self._model and self._api_key not in model
            label = model if known else "unrecognized"
        run._record(model, label, input_tokens, output_tokens)

    def generate(self, request: ModelRequest) -> ModelResponse:
        started = time.perf_counter()
        run = current_run()
        try:
            with contextlib.nullcontext() if run is None else run._call():
                return self._generate(request)
        except ProviderError as error:
            _log_failure(error, started)
            raise

    def _generate(self, request: ModelRequest) -> ModelResponse:
        messages = [{"role": "user", "content": request.prompt}]
        if request.system is not None:
            messages.insert(0, {"role": "system", "content": request.system})
        body = {
            "model": self._model,
            "messages": messages,
            "max_completion_tokens": request.max_tokens,
        }
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            "User-Agent": "kernvix",
        }
        try:
            status, found, content = self._transport(
                "POST", _URL, headers, json.dumps(body).encode("ascii"), self._timeout_s
            )
        except TimeoutError:
            self._report(None, None, None)  # tokens may have been used: the total is unknown
            raise ProviderTimeout("groq: no response within the timeout") from None
        except Exception as error:
            self._report(None, None, None)
            raise ProviderError(f"groq: the request failed ({type(error).__name__})") from None
        if status != 200:
            # Groq documents only 498 as "won't be processed". Any other failure may have used
            # tokens, so the run total becomes unknown.
            if status != 498:
                self._report(None, None, None)
            raise _rejected(status, found)
        try:
            answer = json.loads(content)
            usage = answer.get("usage") or {}
            input_tokens = _count(usage.get("prompt_tokens"))
            output_tokens = _count(usage.get("completion_tokens"))
        except (ValueError, AttributeError, RecursionError):
            answer, input_tokens, output_tokens = None, None, None
        try:
            model = answer["model"]
            choice = answer["choices"][0]
            text = choice["message"]["content"]
            finish = choice["finish_reason"]
            if not all(isinstance(value, str) for value in (model, text, finish)):
                raise TypeError
        except (KeyError, IndexError, TypeError):
            self._report(None, input_tokens, output_tokens)
            raise ProviderError("groq: the response was not understood", status=200) from None
        self._report(model, input_tokens, output_tokens)
        return ModelResponse(
            text=text,
            model=model,
            stop_reason=_STOP_REASONS.get(finish, finish),
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )
