"""
CLIChannel — prints approval requests to stderr with instructions.

When an ApprovalServer is running, shows curl commands pointing at it.
Otherwise, shows the python -m gatekeep CLI commands.
"""
from __future__ import annotations

import sys
from typing import Optional, TYPE_CHECKING

from gatekeep.approval.channels.base import NotificationChannel

if TYPE_CHECKING:
    from gatekeep.approval.queue import ApprovalRequest


class CLIChannel(NotificationChannel):
    """Prints the approval request to stderr with how-to-approve instructions."""

    channel_name = "cli"

    def notify(
        self,
        request: "ApprovalRequest",
        server_base_url: Optional[str] = None,
    ) -> None:
        args_repr = ", ".join(
            f"{k}={v!r}" for k, v in (request.call_args or {}).items()
        )
        if len(args_repr) > 200:
            args_repr = args_repr[:200] + "…"

        lines = [
            "",
            f"[APPROVAL PENDING]  {request.tool_name}({args_repr})",
            f"  Request ID : {request.request_id}",
            f"  Rule       : {request.rule_type}",
            f"  Check      : {request.rule_desc}",
            f"  Submitted  : {request.created_at}",
            "",
        ]

        if server_base_url:
            approve = f"{server_base_url}/approve/{request.request_id}?approver=you"
            deny = f"{server_base_url}/deny/{request.request_id}?approver=you"
            lines += [
                f"  Approve →  curl -X POST \"{approve}\"",
                f"  Deny    →  curl -X POST \"{deny}\"",
            ]
        else:
            lines += [
                f"  Approve →  python -m gatekeep approve {request.request_id}",
                f"  Deny    →  python -m gatekeep deny    {request.request_id}",
            ]

        lines.append("")
        print("\n".join(lines), file=sys.stderr, flush=True)
