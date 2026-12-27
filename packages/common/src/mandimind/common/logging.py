"""Structured logging: one JSON object per line in containers, readable console output locally.

Both ``structlog`` loggers and plain ``logging`` loggers (uvicorn, SQLAlchemy, Prefect) go
through the same formatter, so every line in a container log has the same shape.

Secrets never reach a log line. HTTP client loggers (which print full request URLs, query string
and all) are held at WARNING, and every string field is scrubbed of credential-looking query
parameters (``api-key=...``, ``token=...``) as a second line of defence.
"""

from __future__ import annotations

import logging
import re
import sys
from collections.abc import MutableMapping
from typing import Any

import structlog
from structlog.typing import Processor

_THIRD_PARTY_LOGGERS = ("uvicorn", "uvicorn.error", "uvicorn.access")
# These log every request URL at INFO. data.gov.in takes its key as a query parameter.
_QUIET_HTTP_LOGGERS = ("httpx", "httpcore", "urllib3")
_SECRET_PARAM = re.compile(
    r"(?i)([?&;](?:api[-_]?key|apikey|key|token|access[-_]?token|secret|password)=)[^&\s\"']+"
)
REDACTED = "REDACTED"


def redact(text: str) -> str:
    """Mask the value of credential-looking query parameters in ``text``."""
    return _SECRET_PARAM.sub(rf"\g<1>{REDACTED}", text)


def _redact_secrets(
    _logger: Any, _method: str, event_dict: MutableMapping[str, Any]
) -> MutableMapping[str, Any]:
    for k, v in event_dict.items():
        if isinstance(v, str):
            event_dict[k] = redact(v)
    return event_dict


def configure_logging(level: str = "INFO", *, json: bool = True) -> None:
    """Route stdlib and structlog output through one formatter on stderr."""
    shared: list[Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        _redact_secrets,
    ]
    renderer: Processor
    if json:
        renderer = structlog.processors.JSONRenderer()
        exc: Processor = structlog.processors.dict_tracebacks
    else:
        renderer = structlog.dev.ConsoleRenderer()
        exc = structlog.processors.StackInfoRenderer()

    structlog.configure(
        processors=[*shared, structlog.stdlib.ProcessorFormatter.wrap_for_formatter],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=False,
    )
    formatter = structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=shared,
        processors=[structlog.stdlib.ProcessorFormatter.remove_processors_meta, exc, renderer],
    )
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(formatter)
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)

    # uvicorn and Prefect install their own handlers on these loggers; hand them back to root
    # so every line in a container log has the same shape.
    for name in _THIRD_PARTY_LOGGERS:
        lg = logging.getLogger(name)
        lg.handlers.clear()
        lg.propagate = True
    for name in _QUIET_HTTP_LOGGERS:
        logging.getLogger(name).setLevel(max(logging.WARNING, root.level))


def get_logger(name: str) -> structlog.stdlib.BoundLogger:
    """A structlog logger bound to ``name``."""
    logger: structlog.stdlib.BoundLogger = structlog.stdlib.get_logger(name)
    return logger
