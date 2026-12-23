"""
Tests for ApprovalQueue, ApprovalRequest, and PendingApprovalError.
"""
from __future__ import annotations

import os
import sys
import threading

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from gatekeep import configure_logger, contract, always_check
from gatekeep.approval.queue import ApprovalQueue, ApprovalRequest, PendingApprovalError
from gatekeep.policies import configure_ask_human, reset_ask_human_config


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def clean_state(tmp_path):
    configure_logger(log_path=str(tmp_path / "events.jsonl"))
    reset_ask_human_config()
    yield
    reset_ask_human_config()


def _make_queue():
    return ApprovalQueue()


def _make_pending(queue: ApprovalQueue, tmp_path):
    """Set up an ask-human async contract and trigger a pending approval."""
    configure_ask_human(mode="async", queue=queue, channels=[])

    @contract(policy="ask-human")
    def tool_needing_approval(x):
        always_check("manual review required")
        return x * 2

    error = None
    try:
        tool_needing_approval(5)
    except PendingApprovalError as e:
        error = e
    return error


# ---------------------------------------------------------------------------
# ApprovalRequest
# ---------------------------------------------------------------------------

def test_request_to_dict_has_all_fields():
    r = ApprovalRequest(
        request_id="req_abc",
        tool_name="my_tool",
        call_args={"x": 1},
        rule_type="always_check",
        rule_desc="needs review",
        created_at="2024-01-01T00:00:00+00:00",
    )
    d = r.to_dict()
    assert d["request_id"] == "req_abc"
    assert d["tool_name"] == "my_tool"
    assert d["status"] == "pending"
    assert d["resolved_at"] is None
    assert d["resolver"] is None


def test_request_round_trips_through_dict():
    r = ApprovalRequest(
        request_id="req_xyz",
        tool_name="foo",
        call_args={"a": "b"},
        rule_type="require",
        rule_desc="must be truthy",
        created_at="2024-01-01T00:00:00+00:00",
        status="approved",
        resolver="alice",
        channel="slack",
    )
    r2 = ApprovalRequest.from_dict(r.to_dict())
    assert r2.request_id == r.request_id
    assert r2.status == "approved"
    assert r2.resolver == "alice"


# ---------------------------------------------------------------------------
# Submit
# ---------------------------------------------------------------------------

def test_submit_returns_pending_error(tmp_path):
    q = _make_queue()
    error = _make_pending(q, tmp_path)
    assert error is not None
    assert isinstance(error, PendingApprovalError)


def test_pending_error_has_request_id(tmp_path):
    q = _make_queue()
    error = _make_pending(q, tmp_path)
    assert error.request_id.startswith("req_")


def test_pending_error_has_request(tmp_path):
    q = _make_queue()
    error = _make_pending(q, tmp_path)
    assert error.request.tool_name == "tool_needing_approval"
    assert error.request.status == "pending"


def test_get_pending_returns_submitted(tmp_path):
    q = _make_queue()
    _make_pending(q, tmp_path)
    pending = q.get_pending()
    assert len(pending) == 1
    assert pending[0].tool_name == "tool_needing_approval"


def test_is_resolved_false_before_resolve(tmp_path):
    q = _make_queue()
    e = _make_pending(q, tmp_path)
    assert not q.is_resolved(e.request_id)
    assert not e.is_resolved()


# ---------------------------------------------------------------------------
# Resolve
# ---------------------------------------------------------------------------

def test_resolve_approved_wakes_wait(tmp_path):
    q = _make_queue()
    e = _make_pending(q, tmp_path)

    result = []
    def _waiter():
        result.append(e.wait(timeout=2.0))

    t = threading.Thread(target=_waiter, daemon=True)
    t.start()
    q.resolve(e.request_id, "approved", resolver="tester", channel="test")
    t.join(timeout=3.0)

    assert result == ["approved"]


def test_resolve_denied_wakes_wait(tmp_path):
    q = _make_queue()
    e = _make_pending(q, tmp_path)

    result = []
    def _waiter():
        result.append(e.wait(timeout=2.0))

    t = threading.Thread(target=_waiter, daemon=True)
    t.start()
    q.resolve(e.request_id, "denied", resolver="tester")
    t.join(timeout=3.0)

    assert result == ["denied"]


def test_wait_returns_none_on_timeout(tmp_path):
    q = _make_queue()
    e = _make_pending(q, tmp_path)
    # Don't resolve: wait should time out
    decision = e.wait(timeout=0.05)
    assert decision is None


def test_is_resolved_true_after_resolve(tmp_path):
    q = _make_queue()
    e = _make_pending(q, tmp_path)
    q.resolve(e.request_id, "approved")
    assert q.is_resolved(e.request_id)
    assert e.is_resolved()


def test_resolve_updates_request_fields(tmp_path):
    q = _make_queue()
    e = _make_pending(q, tmp_path)
    q.resolve(e.request_id, "approved", resolver="alice", channel="slack", notes="lgtm")
    r = q.get_request(e.request_id)
    assert r.status == "approved"
    assert r.resolver == "alice"
    assert r.channel == "slack"
    assert r.notes == "lgtm"
    assert r.resolved_at is not None


def test_resolve_unknown_id_raises_key_error(tmp_path):
    q = _make_queue()
    with pytest.raises(KeyError):
        q.resolve("req_nonexistent", "approved")


def test_double_resolve_raises_value_error(tmp_path):
    q = _make_queue()
    e = _make_pending(q, tmp_path)
    q.resolve(e.request_id, "approved")
    with pytest.raises(ValueError, match="already"):
        q.resolve(e.request_id, "denied")


def test_resolve_invalid_decision_raises(tmp_path):
    q = _make_queue()
    e = _make_pending(q, tmp_path)
    with pytest.raises(ValueError, match="must be"):
        q.resolve(e.request_id, "maybe")


def test_get_pending_excludes_resolved(tmp_path):
    q = _make_queue()
    e = _make_pending(q, tmp_path)
    q.resolve(e.request_id, "approved")
    assert q.get_pending() == []


# ---------------------------------------------------------------------------
# execute()
# ---------------------------------------------------------------------------

def test_execute_after_approval_runs_bypass(tmp_path):
    q = _make_queue()
    e = _make_pending(q, tmp_path)
    q.resolve(e.request_id, "approved", resolver="tester")
    result = e.execute()
    assert result == 10  # tool_needing_approval(5) returns 5 * 2


def test_execute_before_approval_raises(tmp_path):
    q = _make_queue()
    e = _make_pending(q, tmp_path)
    with pytest.raises(ValueError, match="not approved"):
        e.execute()


def test_execute_after_denial_raises(tmp_path):
    q = _make_queue()
    e = _make_pending(q, tmp_path)
    q.resolve(e.request_id, "denied")
    with pytest.raises(ValueError, match="not approved"):
        e.execute()


# ---------------------------------------------------------------------------
# execute() is single use
# ---------------------------------------------------------------------------

def test_execute_twice_after_one_approval_raises(tmp_path):
    from gatekeep.approval.queue import ApprovalAlreadyExecutedError

    runs = []
    configure_ask_human(mode="async", queue=(q := _make_queue()), channels=[])

    @contract(policy="ask-human")
    def replay_guarded_tool(x):
        always_check("manual review required")
        runs.append(x)
        return x

    with pytest.raises(PendingApprovalError) as exc_info:
        replay_guarded_tool(1)
    pending = exc_info.value
    q.resolve(pending.request_id, "approved", resolver="tester")

    assert pending.execute() == 1
    with pytest.raises(ApprovalAlreadyExecutedError, match="already been executed"):
        pending.execute()
    assert runs == [1]


def test_concurrent_execute_runs_tool_once(tmp_path):
    from gatekeep.approval.queue import ApprovalAlreadyExecutedError

    runs = []
    q = _make_queue()
    configure_ask_human(mode="async", queue=q, channels=[])

    @contract(policy="ask-human")
    def concurrent_guarded_tool(x):
        always_check("manual review required")
        runs.append(x)
        return x

    with pytest.raises(PendingApprovalError) as exc_info:
        concurrent_guarded_tool(1)
    pending = exc_info.value
    q.resolve(pending.request_id, "approved")

    outcomes = []

    def run():
        try:
            pending.execute()
            outcomes.append("ran")
        except ApprovalAlreadyExecutedError:
            outcomes.append("rejected")

    threads = [threading.Thread(target=run) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert outcomes.count("ran") == 1
    assert runs == [1]


# ---------------------------------------------------------------------------
# Arguments are snapshotted at submit time
# ---------------------------------------------------------------------------

def test_mutating_arguments_after_approval_does_not_change_execution(tmp_path):
    seen = []
    q = _make_queue()
    configure_ask_human(mode="async", queue=q, channels=[])

    @contract(policy="ask-human")
    def snapshot_tool(paths, options):
        always_check("manual review required")
        seen.append((list(paths), dict(options)))
        return "done"

    paths = ["/tmp/a"]
    options = {"force": False}
    with pytest.raises(PendingApprovalError) as exc_info:
        snapshot_tool(paths, options=options)
    pending = exc_info.value

    paths.append("/etc/passwd")
    options["force"] = True
    q.resolve(pending.request_id, "approved")
    paths.append("/root/.ssh")

    assert pending.execute() == "done"
    assert seen == [(["/tmp/a"], {"force": False})]


def test_uncopyable_arguments_raise_clear_error(tmp_path):
    q = _make_queue()
    configure_ask_human(mode="async", queue=q, channels=[])

    @contract(policy="ask-human")
    def uncopyable_tool(lock):
        always_check("manual review required")
        return lock

    with pytest.raises(TypeError, match="could not copy"):
        uncopyable_tool(threading.Lock())
    assert q.get_pending() == []
