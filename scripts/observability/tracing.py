"""Opt-in Opik tracing helpers that are a strict no-op unless explicitly enabled.

Tracing is on only when **all** of these hold:

* the optional ``opik`` package is importable (``uv sync --extra eval``),
* ``OPIK_API_KEY`` (Opik Cloud) or ``OPIK_URL_OVERRIDE`` (self-hosted) is set in the environment or ``.env``,
* ``OPIK_TRACK_DISABLE`` is not truthy.

Otherwise :func:`trace` and :func:`span` yield an inert :class:`Handle` and the pipeline behaves exactly as before.
Tracing must never break an analysis run, so every Opik call is wrapped and failures are only logged at debug level.

What is logged: identifiers, hashes, sizes, provider/model, token usage and latency. Never the markdown of the source
documents or the raw model output, and never distributor data (natural persons); this module is only used on the
product-analysis path.
"""

from __future__ import annotations

import atexit
import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Any

from insurance_product_data_sp.core.logging import logger

DEFAULT_PROJECT_NAME = "insurance-product-data-spain"

_TRUTHY = {"1", "true", "yes", "on"}
_state_lock = threading.Lock()
_env_loaded = False
_setup_done = False


def _load_opik() -> Any | None:
    """Return the ``opik`` module, or None when it is not installed (or blocked)."""
    try:
        import opik
    except ImportError:
        return None
    return opik


def _load_env_once() -> None:
    """Pick up OPIK_* keys from ``.env`` (never overriding variables that are already set)."""
    global _env_loaded
    if _env_loaded:
        return
    _env_loaded = True
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except Exception:  # python-dotenv is part of the pipeline extra; tracing must not depend on it
        pass


def is_enabled() -> bool:
    """True when Opik tracing is configured and usable (see the module docstring)."""
    _load_env_once()
    if os.getenv("OPIK_TRACK_DISABLE", "").strip().lower() in _TRUTHY:
        return False
    if not (os.getenv("OPIK_API_KEY") or os.getenv("OPIK_URL_OVERRIDE")):
        return False
    return _load_opik() is not None


def flush() -> None:
    """Send any buffered traces (no-op when tracing is off)."""
    opik = _load_opik()
    if opik is None:
        return
    try:
        opik.flush_tracker()
    except Exception as exc:
        logger.debug(f"Opik flush failed: {exc}")


def setup_tracing() -> bool:
    """Prepare Opik once: default project name and flush at exit. Returns whether tracing is enabled."""
    global _setup_done
    if not is_enabled():
        return False
    os.environ.setdefault("OPIK_PROJECT_NAME", DEFAULT_PROJECT_NAME)
    with _state_lock:
        if not _setup_done:
            atexit.register(flush)
            _setup_done = True
            logger.info(f"Opik tracing enabled (project: {os.environ['OPIK_PROJECT_NAME']})")
    return True


def make_run_id(company_key: str, started_at: datetime) -> str:
    """Stable id shared by the Opik traces and the ``runs.jsonl`` entry of one analysis run."""
    return f"{company_key}-{started_at.strftime('%Y%m%dT%H%M%S')}"


class Handle:
    """Handle on the current trace/span; every method is safe to call when tracing is off."""

    enabled = False

    def __init__(self, data: Any = None):
        self._data = data
        self.enabled = data is not None

    def update(self, **fields: Any) -> None:
        """Merge ``metadata``/``output``/``input``/``tags`` (and, on spans, ``usage``/``model``/``provider``)."""
        if self._data is None:
            return
        try:
            self._data.update(**fields)
        except Exception as exc:
            logger.debug(f"Opik update failed: {exc}")


_INERT = Handle()


@contextmanager
def _observe(kind: str, name: str, **kwargs: Any) -> Iterator[Handle]:
    if not setup_tracing():
        yield _INERT
        return

    opik = _load_opik()
    metadata = kwargs.pop("metadata", None)
    cm: Any = None
    try:
        factory = opik.start_as_current_trace if kind == "trace" else opik.start_as_current_span  # type: ignore[union-attr]
        cm = factory(name=name, **kwargs)
        data = cm.__enter__()
        handle = Handle(data)
        # Set metadata after entering: the SDK only applies creation-time metadata if none is set later.
        handle.update(metadata=metadata)
    except Exception as exc:
        logger.debug(f"Opik {kind} '{name}' could not start: {exc}")
        yield _INERT
        return

    try:
        yield handle
    except BaseException as exc:
        try:
            cm.__exit__(type(exc), exc, exc.__traceback__)
        except Exception as exit_exc:
            logger.debug(f"Opik {kind} '{name}' failed to close: {exit_exc}")
        raise
    else:
        try:
            cm.__exit__(None, None, None)
        except Exception as exit_exc:
            logger.debug(f"Opik {kind} '{name}' failed to close: {exit_exc}")


def trace(
    name: str,
    *,
    input: dict[str, Any] | None = None,
    metadata: dict[str, Any] | None = None,
    tags: list[str] | None = None,
):
    """Context manager for a root trace (one per analyzed product)."""
    return _observe("trace", name, input=input, metadata=metadata, tags=tags)


def span(
    name: str,
    *,
    type: str = "general",
    input: dict[str, Any] | None = None,
    metadata: dict[str, Any] | None = None,
    model: str | None = None,
    provider: str | None = None,
):
    """Context manager for a child span of the current trace/span (``type="llm"`` for model calls)."""
    kwargs: dict[str, Any] = {"type": type, "input": input, "metadata": metadata}
    if model:
        kwargs["model"] = model
    if provider:
        kwargs["provider"] = provider
    return _observe("span", name, **kwargs)


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _usage(prompt: Any, completion: Any, total: Any) -> dict[str, int] | None:
    values = {"prompt_tokens": _int(prompt), "completion_tokens": _int(completion), "total_tokens": _int(total)}
    clean = {k: v for k, v in values.items() if v is not None}
    return clean or None


def usage_from_gemini(response: Any) -> dict[str, int] | None:
    """Token usage from a google-genai ``GenerateContentResponse`` (None if unavailable)."""
    meta = getattr(response, "usage_metadata", None)
    if meta is None:
        return None
    return _usage(
        getattr(meta, "prompt_token_count", None),
        getattr(meta, "candidates_token_count", None),
        getattr(meta, "total_token_count", None),
    )


def usage_from_mistral(response: Any) -> dict[str, int] | None:
    """Token usage from a Mistral chat completion (None if unavailable)."""
    usage = getattr(response, "usage", None)
    if usage is None:
        return None
    return _usage(
        getattr(usage, "prompt_tokens", None),
        getattr(usage, "completion_tokens", None),
        getattr(usage, "total_tokens", None),
    )
