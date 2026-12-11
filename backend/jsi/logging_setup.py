"""JSON line logging with mandatory redaction."""
from __future__ import annotations

import json
import logging
import sys
import time

from .config import get_settings
from .redact import redact_text


class RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        msg = record.getMessage()
        extra = getattr(record, "data", None)
        payload = {"t": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(record.created)),
                   "lvl": record.levelname, "log": record.name, "msg": msg}
        if extra is not None:
            payload["data"] = extra
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return redact_text(json.dumps(payload, default=str, ensure_ascii=False), get_settings().secret_values)


def setup_logging(level: int = logging.INFO) -> None:
    root = logging.getLogger()
    root.handlers.clear()
    h = logging.StreamHandler(sys.stdout)
    h.setFormatter(RedactingFormatter())
    root.addHandler(h)
    root.setLevel(level)
    # httpx logs full URLs (including OAuth codes in redirects); keep it quiet.
    for noisy in ("httpx", "httpcore", "mcp", "uvicorn.access"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def log(name: str, msg: str, **data) -> None:
    logging.getLogger(name).info(msg, extra={"data": data or None})
