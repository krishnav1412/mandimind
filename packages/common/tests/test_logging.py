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


SYNTHETIC_URL = "https://api.example/resource?api-key=synthetic0secret&format=json&limit=10"


def test_http_client_request_lines_are_not_logged(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO", json=True)
    logging.getLogger("httpx").info("HTTP Request: GET %s", SYNTHETIC_URL)
    assert "synthetic0secret" not in capsys.readouterr().err


def test_secret_query_params_are_redacted_everywhere(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO", json=True)
    get_logger("mm.test").warning("fetch_failed", url=SYNTHETIC_URL)
    logging.getLogger("mm.plain").warning("GET %s failed", SYNTHETIC_URL)
    err = capsys.readouterr().err
    assert "synthetic0secret" not in err
    assert err.count("api-key=REDACTED&format=json") == 2
