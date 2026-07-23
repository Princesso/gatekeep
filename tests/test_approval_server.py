"""
Tests for ApprovalServer HTTP endpoints.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from gatekeep import configure_logger, contract, always_check
from gatekeep.approval.queue import ApprovalQueue, PendingApprovalError
from gatekeep.approval.server import ApprovalServer
from gatekeep.policies import configure_ask_human, reset_ask_human_config


PORT = 18765   # use a non-standard port to avoid conflicts


@pytest.fixture(autouse=True)
def clean_state(tmp_path):
    configure_logger(log_path=str(tmp_path / "events.jsonl"))
    reset_ask_human_config()
    yield
    reset_ask_human_config()


@pytest.fixture
def queue_and_server():
    q = ApprovalQueue()
    server = ApprovalServer(q, host="localhost", port=PORT)
    server.start()
    time.sleep(0.05)  # give the thread a moment to bind
    yield q, server
    server.stop()


def _get(path: str) -> dict:
    with urllib.request.urlopen(f"http://localhost:{PORT}{path}", timeout=5) as r:
        return json.loads(r.read())


def _post(path: str, body: dict = None) -> dict:
    data = json.dumps(body or {}).encode()
    req = urllib.request.Request(
        f"http://localhost:{PORT}{path}",
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.loads(r.read())


def _make_pending(q: ApprovalQueue) -> PendingApprovalError:
    configure_ask_human(mode="async", queue=q, channels=[])

    @contract(policy="ask-human")
    def server_test_tool(v):
        always_check("needs review")
        return v

    error = None
    try:
        server_test_tool(42)
    except PendingApprovalError as e:
        error = e
    return error


# ---------------------------------------------------------------------------
# Basic connectivity
# ---------------------------------------------------------------------------

def test_server_starts_and_responds(queue_and_server):
    q, server = queue_and_server
    data = _get("/pending")
    assert "pending" in data


# ---------------------------------------------------------------------------
# /pending
# ---------------------------------------------------------------------------

def test_get_pending_empty(queue_and_server):
    q, _ = queue_and_server
    data = _get("/pending")
    assert data["pending"] == []


def test_get_pending_with_request(queue_and_server):
    q, _ = queue_and_server
    e = _make_pending(q)
    data = _get("/pending")
    assert len(data["pending"]) == 1
    assert data["pending"][0]["request_id"] == e.request_id


# ---------------------------------------------------------------------------
# /approve/{id}
# ---------------------------------------------------------------------------

def test_approve_via_get(queue_and_server):
    q, _ = queue_and_server
    e = _make_pending(q)
    data = _get(f"/approve/{e.request_id}?approver=alice")
    assert data["decision"] == "approved"
    assert q.is_resolved(e.request_id)


def test_approve_via_post_with_body(queue_and_server):
    q, _ = queue_and_server
    e = _make_pending(q)
    data = _post(f"/approve/{e.request_id}", {"approver": "bob", "notes": "lgtm"})
    assert data["status"] == "ok"
    assert data["decision"] == "approved"
    r = q.get_request(e.request_id)
    assert r.resolver == "bob"
    assert r.notes == "lgtm"


# ---------------------------------------------------------------------------
# /deny/{id}
# ---------------------------------------------------------------------------

def test_deny_via_post(queue_and_server):
    q, _ = queue_and_server
    e = _make_pending(q)
    data = _post(f"/deny/{e.request_id}", {"approver": "carol"})
    assert data["decision"] == "denied"
    assert q.get_request(e.request_id).status == "denied"


# ---------------------------------------------------------------------------
# /status/{id}
# ---------------------------------------------------------------------------

def test_status_endpoint_pending(queue_and_server):
    q, _ = queue_and_server
    e = _make_pending(q)
    data = _get(f"/status/{e.request_id}")
    assert data["status"] == "pending"
    assert data["request_id"] == e.request_id


def test_status_endpoint_after_approve(queue_and_server):
    q, _ = queue_and_server
    e = _make_pending(q)
    _post(f"/approve/{e.request_id}", {"approver": "dan"})
    data = _get(f"/status/{e.request_id}")
    assert data["status"] == "approved"


# ---------------------------------------------------------------------------
# Error cases
# ---------------------------------------------------------------------------

def test_approve_unknown_id_returns_404(queue_and_server):
    _, _ = queue_and_server
    import urllib.error
    with pytest.raises(urllib.error.HTTPError) as exc_info:
        _post("/approve/req_nonexistent")
    assert exc_info.value.code == 404


def test_double_approve_returns_409(queue_and_server):
    q, _ = queue_and_server
    e = _make_pending(q)
    _post(f"/approve/{e.request_id}")
    import urllib.error
    with pytest.raises(urllib.error.HTTPError) as exc_info:
        _post(f"/approve/{e.request_id}")
    assert exc_info.value.code == 409


def test_unknown_path_returns_404(queue_and_server):
    _, _ = queue_and_server
    import urllib.error
    with pytest.raises(urllib.error.HTTPError) as exc_info:
        _get("/nonexistent")
    assert exc_info.value.code == 404
