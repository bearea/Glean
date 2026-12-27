"""Local operation timing and token counts. Never log prompts, outputs, keys or reasoning."""

import contextvars
import json
import logging
import time
from contextlib import contextmanager

active_call = contextvars.ContextVar("glean_llm_call_metrics", default=None)
active_report = contextvars.ContextVar("glean_report_metrics", default=None)


def safe_log(value):
    try:
        logging.getLogger("glean.generation").info("%s", json.dumps(value, separators=(",", ":")))
    except Exception:
        pass  # Diagnostic sinks cannot change a published business result.


def note(name, **counts):
    call = active_call.get()
    if call is not None:
        call.setdefault(name + "_ms", round((time.monotonic() - call["_started"]) * 1000, 3))
        call.update(counts)


class ReportMetrics:
    def __init__(self, operation_id, product, model=None):
        self.operation_id = operation_id
        self.product = product
        self.started = time.monotonic()
        self.stages = []
        self.calls = []
        self.model = model

    @contextmanager
    def phase(self, name, **counts):
        started = time.monotonic()
        item = {"stage": name, **counts}
        self.stages.append(item)
        try:
            yield item
        except BaseException as exc:
            item["error_code"] = getattr(exc, "code", type(exc).__name__)
            raise
        finally:
            item["elapsed_ms"] = round((time.monotonic() - started) * 1000, 3)

    @contextmanager
    def call(self, source, messages=None):
        call = {
            "index": len(self.calls) + 1,
            "_started": time.monotonic(),
            "phase": self.stages[-1]["stage"] if self.stages else "unknown",
            "input_characters": len(source),
            "input_utf8_bytes": len(source.encode()),
            "outcome": "failed",
        }
        self.calls.append(call)
        token = active_call.set(call)
        try:
            yield call
            call["outcome"] = "completed"
        except BaseException as exc:
            call["error_code"] = getattr(exc, "code", type(exc).__name__)
            raise
        finally:
            call["elapsed_ms"] = round((time.monotonic() - call.pop("_started")) * 1000, 3)
            active_call.reset(token)
            safe_log(
                {
                    "event": "llm_call",
                    "operation_id": self.operation_id,
                    "product": self.product,
                    **call,
                }
            )

    def snapshot(self, state, error):
        return {
            "operation_id": self.operation_id,
            "product": self.product,
            "state": state,
            "error_code": error,
            "elapsed_ms": round((time.monotonic() - self.started) * 1000, 3),
            "call_count": len(self.calls),
            "stages": self.stages,
            "calls": self.calls,
        }
