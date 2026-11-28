from __future__ import annotations

import logging
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path


_SENSITIVE = re.compile(
    r"(?i)(authorization|cookie|token|secret|pin|验证码|api[_-]?key|bearer)\s*[:=]\s*[^\s,;]+"
)


class _RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        rendered = record.getMessage()
        record.msg = _SENSITIVE.sub(r"\1=[REDACTED]", rendered)
        record.args = ()
        return True


def configure_logging(data_root: Path) -> None:
    log_root = data_root / "logs"
    log_root.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(
        log_root / "agent.log",
        maxBytes=2_000_000,
        backupCount=3,
        encoding="utf-8",
    )
    handler.addFilter(_RedactingFilter())
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler])

