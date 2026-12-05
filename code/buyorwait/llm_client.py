"""Anthropic Messages API wrapper: response cache, JSONL call log, schema validation with retries.

The model only extracts facts; every response is validated against a Pydantic schema and
retried at most SCHEMA_RETRIES times with the validation error. Claude Opus 5.5 does not accept
`temperature`, so reproducibility comes from the cache: the final output is one recorded run."""
import copy
import hashlib
import json
import os
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from pydantic import BaseModel, ValidationError

from buyorwait import config


@dataclass
class TransportResponse:
    text: str
    input_tokens: int
    output_tokens: int
    model: str
    stop_reason: str | None


Transport = Callable[[dict], TransportResponse]


def _strict_schema(schema: dict) -> dict:
    """Structured outputs need additionalProperties: false and every property required."""
    schema = copy.deepcopy(schema)

    def visit(node: object) -> None:
        if isinstance(node, dict):
            if node.get("type") == "object" and "properties" in node:
                node["additionalProperties"] = False
                node["required"] = list(node["properties"])
            for value in node.values():
                visit(value)
        elif isinstance(node, list):
            for value in node:
                visit(value)

    visit(schema)
    return schema


def anthropic_transport() -> Transport:
    """Real transport. The key is read from the environment only; the SDK retries transient
    errors (API_RETRIES) with backoff and applies the timeout."""
    import anthropic

    key = os.environ.get(config.API_KEY_ENV)
    if not key:
        raise RuntimeError(f"environment variable {config.API_KEY_ENV} is not set")
    client = anthropic.Anthropic(api_key=key, max_retries=config.API_RETRIES, timeout=config.API_TIMEOUT_SECONDS)

    def send(request: dict) -> TransportResponse:
        response = client.beta.messages.create(
            betas=["server-side-fallback-2026-07-01"], fallbacks="default", **request)
        text = "".join(block.text for block in response.content if block.type == "text")
        return TransportResponse(text, response.usage.input_tokens, response.usage.output_tokens,
                                 response.model, response.stop_reason)

    return send


def _loggable(value: object) -> object:
    """Copy of a request with base64 image data replaced by its size and hash."""
    if isinstance(value, dict):
        if value.get("type") == "base64" and "data" in value:
            data = value["data"]
            digest = hashlib.sha256(data.encode("ascii")).hexdigest()[:16]
            return {**value, "data": f"<base64 omitted: {len(data)} chars, sha256 {digest}>"}
        return {k: _loggable(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_loggable(v) for v in value]
    return value


class LlmClient:
    def __init__(self, cache_dir: Path, call_log: Path, transport: Transport | None = None):
        self._transport = transport
        self.cache_dir = cache_dir
        self.call_log = call_log
        self._log_lock = threading.Lock()  # extraction runs in a thread pool; one JSONL line per call
        cache_dir.mkdir(parents=True, exist_ok=True)
        call_log.parent.mkdir(parents=True, exist_ok=True)

    def _send(self, request: dict) -> TransportResponse:
        with self._log_lock:
            if self._transport is None:
                self._transport = anthropic_transport()
        return self._transport(request)

    def _log(self, entry: dict) -> None:
        entry = {"time": datetime.now(timezone.utc).isoformat(), **entry}
        with self._log_lock, self.call_log.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")

    def extract[M: BaseModel](self, system: str, content: list[dict], schema: type[M]) -> M | None:
        """One validated record, or None after SCHEMA_RETRIES failed retries or an API error."""
        key_source = json.dumps({"model": config.MODEL, "system": system, "content": content,
                                 "schema": schema.model_json_schema()}, sort_keys=True)
        key = hashlib.sha256(key_source.encode("utf-8")).hexdigest()
        cache_file = self.cache_dir / f"{key}.json"
        if cache_file.exists():
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            self._log({"cache_key": key, "model": cached["model"], "cached": True, "input_tokens": 0,
                       "output_tokens": 0, "schema": schema.__name__})
            return schema.model_validate_json(cached["text"])
        messages: list[dict] = [{"role": "user", "content": content}]
        for attempt in range(config.SCHEMA_RETRIES + 1):
            request = {
                "model": config.MODEL,
                "max_tokens": config.MAX_OUTPUT_TOKENS,
                "system": system,
                "messages": messages,
                "output_config": {"effort": config.EFFORT,
                                  "format": {"type": "json_schema", "schema": _strict_schema(schema.model_json_schema())}},
            }
            try:
                response = self._send(request)
            except Exception as error:  # API failure after SDK retries: the item is left unused
                self._log({"cache_key": key, "model": config.MODEL, "cached": False, "attempt": attempt,
                           "error": f"{type(error).__name__}: {error}", "request": _loggable(request)})
                return None
            entry = {"cache_key": key, "model": response.model, "cached": False, "attempt": attempt,
                     "input_tokens": response.input_tokens, "output_tokens": response.output_tokens,
                     "stop_reason": response.stop_reason, "schema": schema.__name__,
                     "request": _loggable(request), "response_text": response.text}
            try:
                parsed = schema.model_validate_json(response.text)
            except ValidationError as error:
                self._log({**entry, "valid": False})
                messages = messages + [
                    {"role": "assistant", "content": response.text or "(empty)"},
                    {"role": "user", "content": f"That output was invalid: {str(error)[:800]}. "
                                                "Return only JSON that matches the schema."},
                ]
                continue
            self._log({**entry, "valid": True})
            cache_file.write_text(json.dumps({"model": response.model, "text": response.text}), encoding="utf-8")
            return parsed
        return None
