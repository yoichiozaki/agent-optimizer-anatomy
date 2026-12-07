"""Observation events: one JSON line per event.

Events go to stdout and, when OBS_APPLICATIONINSIGHTS_CONNECTION_STRING is set,
to a dedicated Application Insights resource. That resource is deliberately not
the one connected to the Foundry project, so the detailed observation log never
becomes input the optimizer could read.
"""

from __future__ import annotations

import contextvars
import hashlib
import itertools
import json
import logging
import os
import socket
import sys
import threading
import time
import uuid
from datetime import datetime, timezone

CHUNK_CHARS = 7_500
RECORD_FIELD = "record"
# Keys that logging.LogRecord already owns; passing them via `extra` raises KeyError.
_RESERVED = {
    "name", "msg", "args", "levelname", "levelno", "pathname", "filename", "module", "exc_info", "exc_text",
    "stack_info", "lineno", "funcName", "created", "msecs", "relativeCreated", "thread", "threadName",
    "processName", "process", "message", "asctime", "taskName",
}

_request_fields: contextvars.ContextVar[dict] = contextvars.ContextVar("obs_request_fields", default={})


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical_json(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _local_settings() -> dict:
    """Fallback settings from obs.local.json (gitignored, shipped with the code bundle).

    The optimizer's temporary agent versions might not carry custom environment
    variables, so the observation sink must not depend on them alone.
    """
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "obs.local.json")
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return {}


def _setting(name: str, default: str = "") -> tuple[str, str]:
    """Return (value, origin) where origin is env, file, or default."""
    if os.environ.get(name):
        return os.environ[name], "env"
    value = _local_settings().get(name)
    if value:
        return str(value), "file"
    return default, "default"


class Observer:
    def __init__(self, *, stdout: bool = True, capture: list | None = None, sink: bool = True) -> None:
        self.process_id = uuid.uuid4().hex[:12]
        self.started_monotonic = time.monotonic()
        self.stdout = stdout
        self.capture = capture
        run_tag, run_tag_origin = _setting("OBS_RUN_TAG")
        connection_string, sink_origin = _setting("OBS_APPLICATIONINSIGHTS_CONNECTION_STRING")
        self.base = {
            "process_id": self.process_id,
            "pid": os.getpid(),
            "host": socket.gethostname(),
            "run_tag": run_tag,
            "agent_name": os.environ.get("FOUNDRY_AGENT_NAME", ""),
            "agent_version": os.environ.get("FOUNDRY_AGENT_VERSION", ""),
            "session_env": os.environ.get("FOUNDRY_AGENT_SESSION_ID", ""),
        }
        self.settings_origin = {"run_tag": run_tag_origin, "sink": sink_origin}
        self.config_fp = ""
        self.stdout_full = os.environ.get("OBS_STDOUT", "summary") == "full"
        self._seq = itertools.count(1)
        self._lock = threading.Lock()
        self._provider = None
        # Local evaluations pass sink=False so they never write into a hosted run's workspace.
        self._logger = self._init_sink(connection_string) if sink else None

    def _init_sink(self, connection_string: str):
        if not connection_string:
            return None
        try:
            from azure.monitor.opentelemetry.exporter import AzureMonitorLogExporter
            from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler
            from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
            from opentelemetry.sdk.resources import Resource

            provider = LoggerProvider(resource=Resource.create({"service.name": "anatomy-observer"}))
            provider.add_log_record_processor(
                BatchLogRecordProcessor(AzureMonitorLogExporter(connection_string=connection_string),
                                        schedule_delay_millis=2_000)
            )
            logger = logging.getLogger("anatomy.observer")
            logger.handlers.clear()
            logger.addHandler(LoggingHandler(level=logging.INFO, logger_provider=provider))
            logger.setLevel(logging.INFO)
            logger.propagate = False
            self._provider = provider
            return logger
        except Exception as exc:  # pragma: no cover - only reachable with a broken sink
            print(json.dumps({"event": "observer_sink_error", "error": repr(exc)}), file=sys.stderr, flush=True)
            return None

    # --- request scope -------------------------------------------------------
    def bind_request(self, **fields) -> contextvars.Token:
        merged = {**_request_fields.get(), **{k: v for k, v in fields.items() if v is not None}}
        return _request_fields.set(merged)

    def reset_request(self, token: contextvars.Token) -> None:
        _request_fields.reset(token)

    # --- emitting --------------------------------------------------------------
    def emit(self, event: str, payload: dict | None = None, **fields) -> None:
        """Record one event. ``payload`` holds large text that stdout skips in summary mode."""
        try:
            record = {
                "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                "seq": next(self._seq),
                "event": event,
                "uptime_s": round(time.monotonic() - self.started_monotonic, 3),
                **self.base,
                "config_fp": self.config_fp,
                **_request_fields.get(),
                **fields,
            }
            stdout_record = dict(record)
            if payload:
                if self.stdout_full:
                    stdout_record.update(payload)
                else:
                    stdout_record["payload_fields"] = sorted(payload)
            if self.capture is not None:
                self.capture.append({**record, **(payload or {})})
            if self.stdout:
                with self._lock:
                    sys.stdout.write(json.dumps(stdout_record, ensure_ascii=False, default=str) + "\n")
                    sys.stdout.flush()
            if self._logger is not None:
                self._send(record, payload or {})
        except Exception as exc:  # observation must never break the agent
            print(json.dumps({"event": "observer_error", "error": repr(exc)}), file=sys.stderr, flush=True)

    def _send(self, record: dict, payload: dict) -> None:
        attributes = {
            (f"f_{key}" if key in _RESERVED else key): self._attr(value) for key, value in record.items()
        }
        # Application Insights keeps custom dimensions as strings, so the typed record
        # travels as one more payload field and the collector rebuilds the event from it.
        payload = {RECORD_FIELD: canonical_json(record), **payload}
        payload_id = uuid.uuid4().hex[:12]
        attributes["payload_id"] = payload_id
        attributes["payload_fields"] = ",".join(sorted(payload))
        self._logger.info(record["event"], extra=attributes)
        for field, value in payload.items():
            text = value if isinstance(value, str) else canonical_json(value)
            chunks = [text[i:i + CHUNK_CHARS] for i in range(0, len(text), CHUNK_CHARS)] or [""]
            for index, chunk in enumerate(chunks):
                self._logger.info(
                    "payload_chunk",
                    extra={
                        "process_id": self.process_id,
                        "run_tag": record.get("run_tag", ""),
                        "parent_event": record["event"],
                        "parent_seq": record["seq"],
                        "payload_id": payload_id,
                        "field": field,
                        "chunk_index": index,
                        "chunk_count": len(chunks),
                        "text": chunk,
                    },
                )

    @staticmethod
    def _attr(value):
        if value is None:
            return ""
        if isinstance(value, (str, bool, int, float)):
            return value
        return canonical_json(value)

    def flush(self, *, background: bool = True) -> None:
        if self._provider is None:
            return
        if background:
            threading.Thread(target=self._provider.force_flush, kwargs={"timeout_millis": 10_000}, daemon=True).start()
        else:
            self._provider.force_flush(timeout_millis=10_000)
