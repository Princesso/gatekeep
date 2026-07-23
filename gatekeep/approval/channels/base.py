"""NotificationChannel abstract base class."""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from gatekeep.approval.queue import ApprovalRequest


class NotificationChannel(ABC):
    """
    Sends a notification when a tool call is queued for approval.

    Channels are notification-only — they alert a human that a decision
    is needed.  The actual approve/deny response flows back via:
      - ApprovalServer HTTP endpoint
      - Direct queue.resolve() call
      - CLI: python -m gatekeep approve <request_id>
    """

    channel_name: str = "base"

    @abstractmethod
    def notify(
        self,
        request: "ApprovalRequest",
        server_base_url: Optional[str] = None,
    ) -> None:
        """
        Send a notification.

        Args:
            request:         The pending approval request.
            server_base_url: Base URL of the ApprovalServer, if running.
                             Used to build approve/deny links in the message.
        """
