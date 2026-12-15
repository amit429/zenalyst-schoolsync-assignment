import io
import json
import logging

import pytest

from app.logging import make_handler, request_id_var, tenant_var


@pytest.fixture
def capture():
    stream = io.StringIO()
    handler = make_handler(stream)
    logger = logging.getLogger("test.capture")
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    yield logger, stream
    logger.removeHandler(handler)


def lines(stream: io.StringIO) -> list[dict]:
    return [json.loads(line) for line in stream.getvalue().splitlines()]


def test_formatter_emits_json_with_context(capture):
    logger, stream = capture
    rid, tid = request_id_var.set("r1"), tenant_var.set("green_valley")
    try:
        logger.info("hello", extra={"job_id": "j"})
    finally:
        request_id_var.reset(rid)
        tenant_var.reset(tid)
    [line] = lines(stream)
    assert line["message"] == "hello"
    assert line["level"] == "INFO"
    assert line["logger"] == "test.capture"
    assert line["request_id"] == "r1"
    assert line["tenant"] == "green_valley"
    assert line["job_id"] == "j"
    assert line["ts"].endswith("Z")


def test_context_is_null_outside_a_request(capture):
    logger, stream = capture
    logger.warning("background")
    [line] = lines(stream)
    assert line["request_id"] is None and line["tenant"] is None


def test_exception_is_logged_as_text_field(capture):
    logger, stream = capture
    try:
        raise ValueError("bad thing")
    except ValueError:
        logger.exception("failed")
    [line] = lines(stream)
    assert line["level"] == "ERROR"
    assert "ValueError: bad thing" in line["exception"]


def test_each_record_is_exactly_one_line(capture):
    logger, stream = capture
    logger.info("multi\nline\nmessage")
    assert len(stream.getvalue().splitlines()) == 1
