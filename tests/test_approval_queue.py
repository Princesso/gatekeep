"""
Tests for ApprovalQueue, ApprovalRequest, and PendingApprovalError.
"""
from __future__ import annotations

import os
import sys
import threading

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from gatekeep import configure_logger, contract, always_check, ContractViolationError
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
    # Don't resolve — wait should time out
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
