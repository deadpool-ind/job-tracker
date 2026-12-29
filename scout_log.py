"""Application telemetry. Pass operational metadata only, never request bodies."""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
import json
import logging
from time import perf_counter

request_id = ContextVar("request_id", default=None)
progress = ContextVar("progress", default=None)
logger = logging.getLogger("scout")
logger.setLevel(logging.INFO)
logger.propagate = False
if not logger.handlers:
    logger.addHandler(logging.StreamHandler())


def event(name, level=logging.INFO, **fields):
    record = dict(time=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                  level=logging.getLevelName(level), event=name, request_id=request_id.get())
    logger.log(level, json.dumps({**record, **fields}, separators=(",", ":")))


def elapsed(start):
    return round((perf_counter() - start) * 1000, 2)


@contextmanager
def timed(name, **fields):
    start = perf_counter()
    try:
        yield fields
    except Exception as exc:
        event(name + ".failed", logging.ERROR, **fields, duration_ms=elapsed(start),
              error=type(exc).__name__, status=getattr(getattr(exc, "response", None), "status_code", None))
        raise
    else:
        event(name + ".complete", **fields, duration_ms=elapsed(start))
