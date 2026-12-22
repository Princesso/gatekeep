"""Tests for approval CLI commands against a token-protected server."""
from __future__ import annotations

import argparse
import os
import sys
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from gatekeep import always_check, configure_logger, contract
from gatekeep.__main__ import cmd_pending, cmd_resolve
from gatekeep.approval.queue import ApprovalQueue, PendingApprovalError
from gatekeep.approval.server import ApprovalServer
from gatekeep.policies import configure_ask_human, reset_ask_human_config

PORT = 18767
TOKEN = "cli-test-token"
SERVER = f"http://localhost:{PORT}"


@pytest.fixture(autouse=True)
def clean_state(tmp_path, monkeypatch):
    configure_logger(log_path=str(tmp_path / "events.jsonl"))
    reset_ask_human_config()
    monkeypatch.delenv("GATEKEEP_APPROVAL_TOKEN", raising=False)
    yield
    reset_ask_human_config()


@pytest.fixture
def protected_queue():
    queue = ApprovalQueue()
    server = ApprovalServer(queue, host="localhost", port=PORT, auth_token=TOKEN)
    server.start()
    time.sleep(0.05)
    yield queue
    server.stop()


def _make_pending(queue):
    configure_ask_human(mode="async", queue=queue, channels=[])

    @contract(policy="ask-human")
    def cli_test_tool(value):
        always_check("needs review")
        return value

    with pytest.raises(PendingApprovalError) as exc_info:
        cli_test_tool(42)
    return exc_info.value


def _resolve_args(request_id):
    return argparse.Namespace(
        server=SERVER, request_id=request_id, approver="alice", notes="reviewed"
    )


def test_pending_with_token_lists_request(protected_queue, monkeypatch, capsys):
    pending = _make_pending(protected_queue)
    monkeypatch.setenv("GATEKEEP_APPROVAL_TOKEN", TOKEN)

    assert cmd_pending(argparse.Namespace(server=SERVER)) == 0
    assert pending.request_id in capsys.readouterr().out


@pytest.mark.parametrize("token", [None, "wrong-token"])
def test_pending_without_valid_token_fails(protected_queue, monkeypatch, capsys, token):
    _make_pending(protected_queue)
    if token is not None:
        monkeypatch.setenv("GATEKEEP_APPROVAL_TOKEN", token)

    assert cmd_pending(argparse.Namespace(server=SERVER)) == 1
    assert "401" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("decision", "status"), [("approve", "approved"), ("deny", "denied")]
)
def test_resolve_with_token(protected_queue, monkeypatch, capsys, decision, status):
    pending = _make_pending(protected_queue)
    monkeypatch.setenv("GATEKEEP_APPROVAL_TOKEN", TOKEN)

    assert cmd_resolve(_resolve_args(pending.request_id), decision) == 0
    assert status in capsys.readouterr().out
    request = protected_queue.get_request(pending.request_id)
    assert request.status == status
    assert request.resolver == "alice"
    assert request.notes == "reviewed"


@pytest.mark.parametrize("decision", ["approve", "deny"])
@pytest.mark.parametrize("token", [None, "wrong-token"])
def test_resolve_without_valid_token_leaves_request_pending(
    protected_queue, monkeypatch, capsys, decision, token
):
    pending = _make_pending(protected_queue)
    if token is not None:
        monkeypatch.setenv("GATEKEEP_APPROVAL_TOKEN", token)

    assert cmd_resolve(_resolve_args(pending.request_id), decision) == 1
    assert capsys.readouterr().err
    assert not protected_queue.is_resolved(pending.request_id)
