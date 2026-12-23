"""
gatekeep.approval: async approval queue, server, and notification channels.

Quick start::

    from gatekeep.approval import ApprovalQueue, ApprovalServer
    from gatekeep.approval.channels import CLIChannel, SlackWebhookChannel
    from gatekeep.policies import configure_ask_human

    queue = ApprovalQueue()
    server = ApprovalServer(queue, port=8080).start()

    configure_ask_human(
        mode="async",
        queue=queue,
        channels=[CLIChannel()],
        server_base_url=server.base_url(),
    )

    # In your agent loop:
    try:
        result = mw.dispatch("send_email", args)
    except PendingApprovalError as e:
        # Agent can do other work...
        decision = e.wait(timeout=300)
        if decision == "approved":
            result = e.execute()
"""
from gatekeep.approval.queue import (
    ApprovalAlreadyExecutedError,
    ApprovalQueue,
    ApprovalRequest,
    PendingApprovalError,
)
from gatekeep.approval.server import ApprovalServer
from gatekeep.approval.store import LocalApprovalStore

__all__ = [
    "ApprovalAlreadyExecutedError",
    "ApprovalQueue",
    "ApprovalRequest",
    "PendingApprovalError",
    "ApprovalServer",
    "LocalApprovalStore",
]
