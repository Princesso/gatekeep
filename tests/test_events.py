"""
Tests for the event logger and JSON Lines output format.
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from gatekeep import configure_logger, contract, forbid, require, ContractViolationError


def _make_logger(tmp_path):
    path = str(tmp_path / "events.jsonl")
    return configure_logger(log_path=path), path


def test_allowed_event_written(tmp_path):
    logger, path = _make_logger(tmp_path)

    @contract
    def safe_tool_abc(x):
        require(lambda: x > 0)
        return x

    safe_tool_abc(5)

    events = logger.read_events()
    assert any(e["event"] == "allowed" and e["tool"] == "safe_tool_abc" for e in events)


def test_blocked_event_written(tmp_path):
    logger, path = _make_logger(tmp_path)

    @contract(policy="block")
    def blocked_tool_abc(x):
        require(lambda: x > 0, description="x must be positive")

    with pytest.raises(ContractViolationError):
        blocked_tool_abc(-1)

    events = logger.read_events()
    blocked = [e for e in events if e["event"] == "blocked"]
    assert blocked, "expected a blocked event"
    ev = blocked[-1]
    assert ev["tool"] == "blocked_tool_abc"
    assert ev["rule_type"] == "require"
    assert "x must be positive" in ev["rule_desc"]


def test_monitored_event_written(tmp_path):
    logger, path = _make_logger(tmp_path)

    @contract(policy="monitor")
    def monitor_tool_abc(x):
        forbid(lambda: x < 0, description="x should not be negative")
        return x

    monitor_tool_abc(-1)

    events = logger.read_events()
    monitored = [e for e in events if e["event"] == "monitored"]
    assert monitored, "expected a monitored event"
    assert monitored[-1]["rule_type"] == "forbid"


def test_event_has_required_fields(tmp_path):
    logger, path = _make_logger(tmp_path)

    @contract
    def field_tool_abc(a, b):
        require(lambda: a + b > 0)
        return a + b

    field_tool_abc(1, 2)

    events = logger.read_events()
    ev = events[-1]
    assert "timestamp" in ev
    assert "event" in ev
    assert "tool" in ev
    assert "call_args" in ev


def test_jsonlines_format(tmp_path):
    logger, path = _make_logger(tmp_path)

    @contract
    def fmt_tool_abc(x):
        require(lambda: x > 0)

    fmt_tool_abc(1)

    with open(path) as f:
        lines = [line.strip() for line in f if line.strip()]

    for line in lines:
        obj = json.loads(line)
        assert isinstance(obj, dict)


def test_call_args_captured(tmp_path):
    logger, path = _make_logger(tmp_path)

    @contract
    def arg_tool_abc(name, value):
        require(lambda: value > 0)
        return name

    arg_tool_abc("hello", 5)

    events = logger.read_events()
    ev = next(e for e in reversed(events) if e["tool"] == "arg_tool_abc")
    assert ev["call_args"]["name"] == "hello"
    assert ev["call_args"]["value"] == 5


# ---------------------------------------------------------------------------
# Timeout / non-TTY denial events
# ---------------------------------------------------------------------------

def test_non_tty_denial_logged(tmp_path):
    """When stdin is not a TTY, ask-human should log a denied event with reason."""
    logger, path = _make_logger(tmp_path)

    @contract(policy="ask-human")
    def guarded_tool_abc(x):
        from gatekeep import always_check
        always_check("needs approval")

    # stdin won't be a tty in test runner — denial should be automatic
    with pytest.raises(ContractViolationError):
        guarded_tool_abc(1)

    events = logger.read_events()
    denied = [e for e in events if e["event"] == "denied"]
    assert denied, "expected a denied event"
    ev = denied[-1]
    assert "reason" in ev
    assert "non_tty" in ev["reason"] or "timeout" in ev["reason"]


@pytest.mark.skipif(os.name != "posix", reason="POSIX file permissions only")
def test_new_event_log_is_owner_only(tmp_path):
    import stat

    from gatekeep.storage import LocalFileBackend

    backend = LocalFileBackend(tmp_path / "logs" / "events.jsonl")
    backend.append_event({"event": "allowed"})
    mode = stat.S_IMODE(os.stat(backend.log_path).st_mode)
    assert mode == 0o600
