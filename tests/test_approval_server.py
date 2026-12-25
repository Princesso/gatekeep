"""
Tests for ApprovalServer HTTP endpoints.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.error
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

def test_get_approve_shows_confirmation_without_approving(queue_and_server):
    q, _ = queue_and_server
    e = _make_pending(q)
    with urllib.request.urlopen(
        f"http://localhost:{PORT}/approve/{e.request_id}?approver=alice", timeout=5
    ) as r:
        assert r.status == 200
        assert r.headers.get("Content-Type", "").startswith("text/html")
        page = r.read().decode()
    assert '<form method="post"' in page
    assert not q.is_resolved(e.request_id)


def test_get_deny_shows_confirmation_without_denying(queue_and_server):
    q, _ = queue_and_server
    e = _make_pending(q)
    with urllib.request.urlopen(
        f"http://localhost:{PORT}/deny/{e.request_id}", timeout=5
    ) as r:
        page = r.read().decode()
    assert "Confirm Deny" in page
    assert not q.is_resolved(e.request_id)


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


# ---------------------------------------------------------------------------
# Security hardening
# ---------------------------------------------------------------------------

def _status_of(path: str, method: str = "GET", headers: dict = None, data: bytes = None):
    req = urllib.request.Request(
        f"http://localhost:{PORT}{path}", data=data, headers=headers or {}, method=method
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_auth_token_required_when_configured():

    q = ApprovalQueue()
    server = ApprovalServer(q, host="localhost", port=PORT + 1, auth_token="s3cret")
    server.start()
    time.sleep(0.05)
    try:
        e = _make_pending(q)
        base = f"http://localhost:{PORT + 1}"

        def call(path, method="GET", headers=None):
            req = urllib.request.Request(base + path, headers=headers or {}, method=method,
                                         data=b"{}" if method == "POST" else None)
            try:
                with urllib.request.urlopen(req, timeout=5) as r:
                    return r.status
            except urllib.error.HTTPError as err:
                return err.code

        assert call("/pending") == 401
        assert call(f"/approve/{e.request_id}", "POST") == 401
        assert call(f"/approve/{e.request_id}", "POST", {"Authorization": "Bearer wrong"}) == 401
        assert not q.is_resolved(e.request_id)
        assert call("/pending", headers={"Authorization": "Bearer s3cret"}) == 200
        assert call(f"/approve/{e.request_id}?token=s3cret", "POST") == 200
        assert q.get_request(e.request_id).status == "approved"
    finally:
        server.stop()


def test_confirmation_page_keeps_token_out_of_form_action():
    q = ApprovalQueue()
    server = ApprovalServer(q, host="localhost", port=PORT + 3, auth_token="s3cret")
    server.start()
    time.sleep(0.05)
    try:
        e = _make_pending(q)
        url = (
            f"http://localhost:{PORT + 3}/approve/{e.request_id}"
            "?token=s3cret&approver=alice&notes=lgtm"
        )
        with urllib.request.urlopen(url, timeout=5) as r:
            page = r.read().decode()

        match = re.search(r'action="([^"]*)"', page)
        assert match is not None
        action = match[1]
        assert action.startswith(f"/approve/{e.request_id}")
        assert "token" not in action
        assert "approver=alice" in action and "notes=lgtm" in action
        assert 'name="token" value="s3cret"' in page
        assert "token=s3cret" not in page
    finally:
        server.stop()


def test_form_post_authenticates_with_hidden_token():
    q = ApprovalQueue()
    server = ApprovalServer(q, host="localhost", port=PORT + 4, auth_token="s3cret")
    server.start()
    time.sleep(0.05)
    try:
        e = _make_pending(q)
        url = f"http://localhost:{PORT + 4}/approve/{e.request_id}"
        headers = {"Content-Type": "application/x-www-form-urlencoded"}

        bad = urllib.request.Request(
            url, data=b"token=wrong", headers=headers, method="POST"
        )
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(bad, timeout=5)
        assert exc_info.value.code == 401
        assert not q.is_resolved(e.request_id)

        good = urllib.request.Request(
            url, data=b"token=s3cret", headers=headers, method="POST"
        )
        with urllib.request.urlopen(good, timeout=5) as r:
            data = json.loads(r.read())
        assert data["status"] == "ok"
        assert q.get_request(e.request_id).status == "approved"
    finally:
        server.stop()


def test_oversized_body_returns_413(queue_and_server):

    q, _ = queue_and_server
    e = _make_pending(q)
    big = json.dumps({"notes": "x" * (70 * 1024)}).encode()
    status, _ = _status_of(
        f"/approve/{e.request_id}", "POST", {"Content-Type": "application/json"}, big
    )
    assert status == 413
    assert not q.is_resolved(e.request_id)


def test_confirmation_page_escapes_tool_metadata(queue_and_server):
    q, _ = queue_and_server
    e = _make_pending(q)
    q.get_request(e.request_id).tool_name = "<script>alert(1)</script>"
    with urllib.request.urlopen(
        f"http://localhost:{PORT}/approve/{e.request_id}", timeout=5
    ) as r:
        page = r.read().decode()
    assert "<script>alert(1)</script>" not in page
    assert "&lt;script&gt;" in page


# ---------------------------------------------------------------------------
# Host header validation
# ---------------------------------------------------------------------------

def _raw_request(port: int, path: str, host_header, method: str = "GET") -> int:
    import http.client

    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
    if isinstance(host_header, (list, tuple)):
        for h in host_header:
            conn.putheader("Host", h)
    elif host_header is not None:
        conn.putheader("Host", host_header)
    if method == "POST":
        conn.putheader("Content-Length", "2")
        conn.endheaders(b"{}")
    else:
        conn.endheaders()
    status = conn.getresponse().status
    conn.close()
    return status


def test_loopback_host_headers_accepted(queue_and_server):
    for host in (f"localhost:{PORT}", f"127.0.0.1:{PORT}", "localhost", f"[::1]:{PORT}"):
        assert _raw_request(PORT, "/pending", host) == 200


def test_mismatched_host_header_rejected(queue_and_server):
    q, _ = queue_and_server
    e = _make_pending(q)
    assert _raw_request(PORT, "/pending", "evil.example") == 403
    assert _raw_request(PORT, "/pending", f"evil.example:{PORT}") == 403
    assert _raw_request(PORT, f"/approve/{e.request_id}", "evil.example", "POST") == 403
    assert _raw_request(PORT, f"/approve/{e.request_id}", ["localhost", "evil.example"], "POST") == 403
    assert not q.is_resolved(e.request_id)


def test_missing_host_header_rejected(queue_and_server):
    assert _raw_request(PORT, "/pending", None) == 403


def test_allowed_hosts_accepts_tunnel_name():
    q = ApprovalQueue()
    server = ApprovalServer(
        q, host="localhost", port=PORT + 2, allowed_hosts=["approve.example.com"]
    )
    server.start()
    time.sleep(0.05)
    try:
        assert _raw_request(PORT + 2, "/pending", "approve.example.com") == 200
        assert _raw_request(PORT + 2, "/pending", "other.example.com") == 403
    finally:
        server.stop()


# ---------------------------------------------------------------------------
# Warning when exposed without a token
# ---------------------------------------------------------------------------

def test_non_loopback_without_token_warns(monkeypatch):
    monkeypatch.delenv("GATEKEEP_APPROVAL_TOKEN", raising=False)
    server = ApprovalServer(ApprovalQueue(), host="0.0.0.0", port=0)
    with pytest.warns(UserWarning, match="without an auth token"):
        server.start()
    server.stop()


def test_non_loopback_with_token_does_not_warn(monkeypatch):
    import warnings

    monkeypatch.delenv("GATEKEEP_APPROVAL_TOKEN", raising=False)
    server = ApprovalServer(ApprovalQueue(), host="0.0.0.0", port=0, auth_token="t0ken")
    with warnings.catch_warnings():
        warnings.simplefilter("error", UserWarning)
        server.start()
    server.stop()


def test_loopback_without_token_does_not_warn(monkeypatch):
    import warnings

    monkeypatch.delenv("GATEKEEP_APPROVAL_TOKEN", raising=False)
    server = ApprovalServer(ApprovalQueue(), host="127.0.0.1", port=0)
    with warnings.catch_warnings():
        warnings.simplefilter("error", UserWarning)
        server.start()
    server.stop()
