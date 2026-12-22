"""
Tests for the ask-human async policy mode.
"""
from __future__ import annotations

import os
import sys
import threading
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from gatekeep import configure_logger, contract, always_check, ContractViolationError
from gatekeep.approval.queue import ApprovalQueue, PendingApprovalError
from gatekeep.policies import configure_ask_human, reset_ask_human_config


@pytest.fixture(autouse=True)
def clean_state(tmp_path):
    configure_logger(log_path=str(tmp_path / "events.jsonl"))
    reset_ask_human_config()
    yield
    reset_ask_human_config()


def _setup_async(queue: ApprovalQueue, channels=None):
    configure_ask_human(mode="async", queue=queue, channels=channels or [])


# ---------------------------------------------------------------------------
# Basic async mode behaviour
# ---------------------------------------------------------------------------

def test_async_mode_raises_pending_error(tmp_path):
    q = ApprovalQueue()
    _setup_async(q)

    @contract(policy="ask-human")
    def async_tool_abc(x):
        always_check("needs review")
        return x

    with pytest.raises(PendingApprovalError):
        async_tool_abc(1)


def test_async_mode_without_queue_raises_value_error(tmp_path):
    configure_ask_human(mode="async", queue=None, channels=[])

    @contract(policy="ask-human")
    def no_queue_tool_abc(x):
        always_check("needs review")

    with pytest.raises(ValueError, match="ApprovalQueue"):
        no_queue_tool_abc(1)


def test_async_mode_sends_notification_to_channels(tmp_path):
    q = ApprovalQueue()
    mock_channel = MagicMock()
    mock_channel.channel_name = "mock"
    _setup_async(q, channels=[mock_channel])

    @contract(policy="ask-human")
    def notified_tool_abc(x):
        always_check("needs review")

    with pytest.raises(PendingApprovalError):
        notified_tool_abc(99)

    mock_channel.notify.assert_called_once()
    call_args = mock_channel.notify.call_args
    assert call_args[0][0].tool_name == "notified_tool_abc"


def test_async_mode_sends_server_base_url_to_channel(tmp_path):
    q = ApprovalQueue()
    mock_channel = MagicMock()
    mock_channel.channel_name = "mock"
    configure_ask_human(
        mode="async", queue=q, channels=[mock_channel],
        server_base_url="http://myserver:8080",
    )

    @contract(policy="ask-human")
    def url_tool_abc(x):
        always_check("needs review")

    with pytest.raises(PendingApprovalError):
        url_tool_abc(1)

    _, kwargs = mock_channel.notify.call_args
    assert kwargs.get("server_base_url") == "http://myserver:8080"


def test_channel_exception_does_not_propagate(tmp_path):
    q = ApprovalQueue()
    bad_channel = MagicMock()
    bad_channel.channel_name = "bad"
    bad_channel.notify.side_effect = RuntimeError("network down")
    _setup_async(q, channels=[bad_channel])

    @contract(policy="ask-human")
    def resilient_tool_abc(x):
        always_check("needs review")

    with pytest.raises(PendingApprovalError):
        resilient_tool_abc(1)  # should raise PendingApprovalError, not RuntimeError


# ---------------------------------------------------------------------------
# Event log
# ---------------------------------------------------------------------------

def test_async_mode_logs_pending_event(tmp_path):
    from gatekeep import get_event_logger
    q = ApprovalQueue()
    _setup_async(q)

    @contract(policy="ask-human")
    def log_pending_tool_abc(x):
        always_check("needs review")

    with pytest.raises(PendingApprovalError):
        log_pending_tool_abc(7)

    events = get_event_logger().read_events()
    pending = [e for e in events if e["event"] == "pending"]
    assert pending, "expected a pending event"
    assert pending[-1]["tool"] == "log_pending_tool_abc"


def test_resolve_logs_approved_event_with_approver(tmp_path):
    from gatekeep import get_event_logger
    q = ApprovalQueue()
    _setup_async(q)

    @contract(policy="ask-human")
    def log_approved_tool_abc(x):
        always_check("needs review")
        return x

    error = None
    try:
        log_approved_tool_abc(3)
    except PendingApprovalError as e:
        error = e

    q.resolve(error.request_id, "approved", resolver="alice@corp.com", channel="slack")

    events = get_event_logger().read_events()
    approved = [e for e in events if e["event"] == "approved"]
    assert approved, "expected an approved event"
    ev = approved[-1]
    assert ev.get("approver") == "alice@corp.com"
    assert ev.get("channel") == "slack"
    assert ev.get("rule_type") == "always_check"


def test_resolve_logs_denied_event(tmp_path):
    from gatekeep import get_event_logger
    q = ApprovalQueue()
    _setup_async(q)

    @contract(policy="ask-human")
    def log_denied_tool_abc(x):
        always_check("needs review")

    error = None
    try:
        log_denied_tool_abc(1)
    except PendingApprovalError as e:
        error = e

    q.resolve(error.request_id, "denied", resolver="bob", channel="cli")

    events = get_event_logger().read_events()
    denied = [e for e in events if e["event"] == "denied"]
    assert denied
    ev = denied[-1]
    assert ev.get("approver") == "bob"


# ---------------------------------------------------------------------------
# Full async flow
# ---------------------------------------------------------------------------

def test_full_async_flow_approve(tmp_path):
    from gatekeep import get_event_logger
    q = ApprovalQueue()
    _setup_async(q)

    @contract(policy="ask-human")
    def full_flow_tool_abc(x):
        always_check("needs review")
        return x * 3

    # 1. Agent calls tool → PendingApprovalError
    error = None
    try:
        full_flow_tool_abc(4)
    except PendingApprovalError as e:
        error = e

    assert error is not None

    # 2. Agent does other work while waiting...
    # 3. Approval arrives (from another thread / HTTP server)
    def _approve():
        import time
        time.sleep(0.05)
        q.resolve(error.request_id, "approved", resolver="tester", channel="test")

    threading.Thread(target=_approve, daemon=True).start()

    # 4. Agent waits for decision
    decision = error.wait(timeout=2.0)
    assert decision == "approved"

    # 5. Agent executes the approved call
    result = error.execute()
    assert result == 12  # 4 * 3

    # 6. Audit trail check
    events = get_event_logger().read_events()
    event_types = [e["event"] for e in events]
    assert "pending" in event_types
    assert "approved" in event_types


def test_full_async_flow_deny(tmp_path):
    q = ApprovalQueue()
    _setup_async(q)

    @contract(policy="ask-human")
    def deny_flow_tool_abc(x):
        always_check("needs review")
        return x

    error = None
    try:
        deny_flow_tool_abc(1)
    except PendingApprovalError as e:
        error = e

    q.resolve(error.request_id, "denied")
    decision = error.wait(timeout=2.0)
    assert decision == "denied"

    with pytest.raises(ValueError, match="not approved"):
        error.execute()


def test_multiple_channels_all_notified(tmp_path):
    q = ApprovalQueue()
    ch1 = MagicMock(channel_name="ch1")
    ch2 = MagicMock(channel_name="ch2")
    _setup_async(q, channels=[ch1, ch2])

    @contract(policy="ask-human")
    def multi_channel_tool_abc(x):
        always_check("needs review")

    with pytest.raises(PendingApprovalError):
        multi_channel_tool_abc(1)

    ch1.notify.assert_called_once()
    ch2.notify.assert_called_once()


# ---------------------------------------------------------------------------
# Backward compat — sync mode still works alongside async config
# ---------------------------------------------------------------------------

def test_sync_mode_still_auto_denies_when_non_tty(tmp_path):
    """Switching back to sync mode after async must still work."""
    reset_ask_human_config()  # back to sync
    configure_ask_human(mode="sync", timeout=1.0, non_tty_decision="deny")

    @contract(policy="ask-human")
    def sync_compat_tool_abc(x):
        always_check("needs review")

    with pytest.raises(ContractViolationError):
        sync_compat_tool_abc(1)  # non-TTY → auto deny
