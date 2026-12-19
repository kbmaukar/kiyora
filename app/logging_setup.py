from __future__ import annotations

import json
import logging
import threading
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler

from . import config

_LOCK = threading.Lock()
_CONFIGURED = False


def setup_logging() -> logging.Logger:
    global _CONFIGURED
    logger = logging.getLogger("kiyora")
    if _CONFIGURED:
        return logger
    logger.setLevel(logging.INFO)
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")

    file_handler = RotatingFileHandler(
        config.LOG_DIR / "app.log", maxBytes=5_000_000, backupCount=5, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)
    logger.addHandler(file_handler)
    logger.addHandler(stream_handler)
    logger.propagate = False
    _CONFIGURED = True
    return logger


log = setup_logging()


def event(name: str, **fields) -> None:
    record = {
        "ts": datetime.now(UTC).isoformat(timespec="milliseconds"),
        "event": name,
        **fields,
    }
    line = json.dumps(record, default=str, ensure_ascii=False)
    with _LOCK, open(config.LOG_DIR / "events.jsonl", "a", encoding="utf-8") as handle:
        handle.write(line + "\n")
    log.info("event=%s %s", name, fields)


def save_error_artifact(job_id: str, text: str) -> str:
    path = config.LOG_DIR / "errors" / f"{job_id}.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return str(path)
