"""
Tests for NotificationChannel implementations.
"""
from __future__ import annotations

import json
import os
import sys
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from gatekeep.approval.queue import ApprovalRequest
from gatekeep.approval.channels.cli import CLIChannel
from gatekeep.approval.channels.slack import SlackWebhookChannel


def _sample_request(request_id: str = "req_test123") -> ApprovalRequest:
    return ApprovalRequest(
        request_id=request_id,
        tool_name="send_email",
        call_args={"to": "alice@company.com", "body": "hello"},
        rule_type="always_check",
        rule_desc="human approval required",
        created_at="2024-01-01T00:00:00+00:00",
    )


# ---------------------------------------------------------------------------
# CLIChannel
# ---------------------------------------------------------------------------

def test_cli_channel_prints_to_stderr(capsys):
    ch = CLIChannel()
    ch.notify(_sample_request())
    captured = capsys.readouterr()
    assert "APPROVAL PENDING" in captured.err


def test_cli_channel_includes_request_id(capsys):
    ch = CLIChannel()
    ch.notify(_sample_request("req_myid"))
    captured = capsys.readouterr()
    assert "req_myid" in captured.err


def test_cli_channel_includes_tool_name(capsys):
    ch = CLIChannel()
    ch.notify(_sample_request())
    captured = capsys.readouterr()
    assert "send_email" in captured.err


def test_cli_channel_shows_curl_when_server_url_given(capsys):
    ch = CLIChannel()
    ch.notify(_sample_request("req_abc"), server_base_url="http://localhost:8080")
    captured = capsys.readouterr()
    assert "curl" in captured.err
    assert "http://localhost:8080/approve/req_abc" in captured.err


def test_cli_channel_shows_python_command_without_server_url(capsys):
    ch = CLIChannel()
    ch.notify(_sample_request("req_abc"))
    captured = capsys.readouterr()
    assert "python -m gatekeep approve req_abc" in captured.err


def test_cli_channel_name():
    assert CLIChannel.channel_name == "cli"


# ---------------------------------------------------------------------------
# SlackWebhookChannel
# ---------------------------------------------------------------------------

def test_slack_channel_name():
    ch = SlackWebhookChannel(webhook_url="https://hooks.slack.com/test")
    assert ch.channel_name == "slack"


def test_slack_channel_posts_to_webhook():
    ch = SlackWebhookChannel(webhook_url="https://hooks.slack.com/test")
    request = _sample_request()

    captured_calls = []

    class _FakeResponse:
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def read(self): return b"ok"

    def _fake_urlopen(req, timeout=None):
        captured_calls.append(req)
        return _FakeResponse()

    with patch("urllib.request.urlopen", side_effect=_fake_urlopen):
        ch.notify(request)

    assert len(captured_calls) == 1
    r = captured_calls[0]
    body = json.loads(r.data)
    assert "blocks" in body
    assert body["text"].startswith("Approval required")


def test_slack_payload_has_header_block():
    ch = SlackWebhookChannel(webhook_url="https://hooks.slack.com/test")
    payload = ch._build_payload(_sample_request(), base_url=None)
    header = next((b for b in payload["blocks"] if b["type"] == "header"), None)
    assert header is not None
    assert "Approval" in header["text"]["text"]


def test_slack_payload_includes_approve_deny_links_when_server_given():
    ch = SlackWebhookChannel(webhook_url="https://hooks.slack.com/test")
    payload = ch._build_payload(_sample_request("req_abc"), base_url="http://host:8080")
    full_text = json.dumps(payload)
    assert "http://host:8080/approve/req_abc" in full_text
    assert "http://host:8080/deny/req_abc" in full_text


def test_slack_payload_shows_cli_command_without_server():
    ch = SlackWebhookChannel(webhook_url="https://hooks.slack.com/test")
    payload = ch._build_payload(_sample_request("req_abc"), base_url=None)
    full_text = json.dumps(payload)
    assert "python -m gatekeep approve req_abc" in full_text


def test_slack_payload_includes_request_id():
    ch = SlackWebhookChannel(webhook_url="https://hooks.slack.com/test")
    payload = ch._build_payload(_sample_request("req_uniqueid"), base_url=None)
    assert "req_uniqueid" in json.dumps(payload)


def test_slack_channel_falls_back_gracefully_on_error(capsys):
    ch = SlackWebhookChannel(webhook_url="https://hooks.slack.com/test")

    with patch("urllib.request.urlopen", side_effect=Exception("network down")):
        ch.notify(_sample_request())  # should not raise

    captured = capsys.readouterr()
    assert "Slack notification failed" in captured.err


def test_slack_channel_server_base_url_in_constructor():
    ch = SlackWebhookChannel(
        webhook_url="https://hooks.slack.com/test",
        server_base_url="http://myhost:9999",
    )
    payload = ch._build_payload(_sample_request("req_z"), base_url=None)
    # server_base_url from constructor is used when base_url arg is None
    assert "myhost:9999" in json.dumps(payload)
