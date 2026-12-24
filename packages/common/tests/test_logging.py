from __future__ import annotations

import json
import logging

import pytest

from mandimind.common.logging import configure_logging, get_logger


def _last_json_line(err: str) -> dict[str, object]:
    line = [ln for ln in err.splitlines() if ln.strip()][-1]
    parsed: dict[str, object] = json.loads(line)
    return parsed


def test_structlog_lines_are_json(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO", json=True)
    get_logger("mm.test").info("ingest_finished", rows=42)
    rec = _last_json_line(capsys.readouterr().err)
    assert rec["event"] == "ingest_finished"
    assert rec["rows"] == 42
    assert rec["level"] == "info"
    assert rec["logger"] == "mm.test"
    assert str(rec["timestamp"]).endswith("Z")


def test_stdlib_loggers_share_the_format(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO", json=True)
    logging.getLogger("uvicorn.access").warning("plain stdlib message")
    rec = _last_json_line(capsys.readouterr().err)
    assert rec["event"] == "plain stdlib message"
    assert rec["level"] == "warning"


def test_level_filters(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("WARNING", json=True)
    get_logger("mm.test").info("hidden")
    assert "hidden" not in capsys.readouterr().err
