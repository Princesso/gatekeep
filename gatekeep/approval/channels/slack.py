"""
SlackWebhookChannel — outbound Slack notification via incoming webhook.

Uses only stdlib (urllib.request).  Zero external dependencies.

Setup
-----
1. Create a Slack app at https://api.slack.com/apps
2. Enable "Incoming Webhooks" and add a webhook to your channel
3. Copy the webhook URL (https://hooks.slack.com/services/...)

Usage
-----
    from gatekeep.approval.channels.slack import SlackWebhookChannel
    from gatekeep.approval.server import ApprovalServer

    channel = SlackWebhookChannel(
        webhook_url="https://hooks.slack.com/services/T.../B.../...",
        server_base_url="http://your-host:8080",  # optional: for clickable links
    )

If server_base_url is set, the Slack message includes both clickable links
(for desktop users) and curl commands (for terminal users).

The channel falls back gracefully if Slack is unreachable: it prints a
warning to stderr and continues.  It does not raise.
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from typing import Optional, TYPE_CHECKING

from gatekeep.approval.channels.base import NotificationChannel

if TYPE_CHECKING:
    from gatekeep.approval.queue import ApprovalRequest


class SlackWebhookChannel(NotificationChannel):
    """Posts a rich approval-request message to a Slack channel."""

    channel_name = "slack"

    def __init__(
        self,
        webhook_url: str,
        server_base_url: Optional[str] = None,
        timeout: float = 10.0,
    ):
        self.webhook_url = webhook_url
        self.server_base_url = server_base_url
        self.timeout = timeout

    def notify(
        self,
        request: "ApprovalRequest",
        server_base_url: Optional[str] = None,
    ) -> None:
        base = server_base_url or self.server_base_url
        payload = self._build_payload(request, base)
        try:
            body = json.dumps(payload).encode()
            req = urllib.request.Request(
                self.webhook_url,
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=self.timeout):
                pass
        except Exception as exc:
            print(
                f"[gatekeep] Slack notification failed: {exc}",
                file=sys.stderr,
                flush=True,
            )

    def _build_payload(
        self, request: "ApprovalRequest", base_url: Optional[str]
    ) -> dict:
        # Caller may pass None to use the constructor-level server_base_url
        effective_base = base_url if base_url is not None else self.server_base_url

        args_str = ", ".join(
            f"{k}={v!r}" for k, v in (request.call_args or {}).items()
        )
        if len(args_str) > 300:
            args_str = args_str[:300] + "…"

        summary = (
            f"*Tool:* `{request.tool_name}`\n"
            f"*Check:* {request.rule_desc}\n"
            f"*Args:* `{args_str}`\n"
            f"*Request ID:* `{request.request_id}`"
        )

        blocks = [
            {
                "type": "header",
                "text": {"type": "plain_text", "text": "⚠️ Approval Required"},
            },
            {
                "type": "section",
                "text": {"type": "mrkdwn", "text": summary},
            },
        ]

        if effective_base:
            approve_url = f"{effective_base}/approve/{request.request_id}"
            deny_url = f"{effective_base}/deny/{request.request_id}"
            action_text = (
                f"*Approve:*  "
                f"<{approve_url}?approver=slack|Click to approve>  "
                f"or `curl -X POST \"{approve_url}?approver=you\"`\n"
                f"*Deny:*     "
                f"<{deny_url}?approver=slack|Click to deny>  "
                f"or `curl -X POST \"{deny_url}?approver=you\"`"
            )
        else:
            action_text = (
                "Run in your terminal:\n"
                f"```python -m gatekeep approve {request.request_id}```\n"
                f"```python -m gatekeep deny    {request.request_id}```"
            )

        blocks.append({
            "type": "section",
            "text": {"type": "mrkdwn", "text": action_text},
        })

        return {
            "text": f"Approval required for `{request.tool_name}` "
                    f"(id: {request.request_id})",
            "blocks": blocks,
        }
