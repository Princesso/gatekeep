"""
gatekeep — declarative runtime contracts for agent tool calls.

Quick start::

    from gatekeep import contract, require, forbid, always_check

    @contract(policy="ask-human")
    def send_email(to, body):
        require(lambda: to.endswith("@company.com"))
        always_check("human approval required for all outbound email")

Observability (v2.4)::

    python -m gatekeep log     [--path PATH] [--n 100] [--tool TOOL]
    python -m gatekeep stats   [--path PATH]
    python -m gatekeep report  [--path PATH] [--output report.html]

Async approval (v2.1)::

    from gatekeep.approval import ApprovalQueue, ApprovalServer
    from gatekeep.approval.channels import CLIChannel
    from gatekeep.policies import configure_ask_human

    queue = ApprovalQueue()
    server = ApprovalServer(queue, port=8080).start()
    configure_ask_human(
        mode="async",
        queue=queue,
        channels=[CLIChannel()],
        server_base_url=server.base_url(),
    )
"""
from gatekeep.core import (
    ContractViolationError,
    always_check,
    contract,
    forbid,
    get_contract,
    require,
)
from gatekeep.events import configure_logger, get_event_logger
from gatekeep.approval.queue import PendingApprovalError

__all__ = [
    "contract",
    "require",
    "forbid",
    "always_check",
    "ContractViolationError",
    "PendingApprovalError",
    "get_contract",
    "get_event_logger",
    "configure_logger",
]

__version__ = "0.4.0"
