"""
Async approval queue for the ask-human policy.

When mode="async", instead of blocking for interactive input, a pending call
is submitted here and the agent receives PendingApprovalError.  The error
exposes wait() and execute() so the agent can either block later or do other
work in the meantime.

Resolution arrives via:
  - Direct call:      queue.resolve(request_id, "approved", resolver="alice")
  - ApprovalServer:   HTTP POST /approve/{request_id}
  - CLI:              python -m gatekeep approve <request_id>

Thread safety: all mutations are protected by a single lock.

Persistence: if a LocalApprovalStore is supplied, every status change is
written to disk.  The in-process threading.Event is never persisted: if the
process restarts, pending approvals lose their event and cannot be woken.
This is a known limitation of the in-process design.
"""
from __future__ import annotations

import copy
import threading
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from gatekeep.core import ContractWrapper, _ContractViolation


# ---------------------------------------------------------------------------
# ApprovalRequest: the serialisable part
# ---------------------------------------------------------------------------

class ApprovalRequest:
    """Serialisable metadata for a pending approval decision."""

    _FIELDS = (
        "request_id", "tool_name", "call_args", "rule_type", "rule_desc",
        "created_at", "status", "resolved_at", "resolver", "channel", "notes",
    )

    def __init__(
        self,
        request_id: str,
        tool_name: str,
        call_args: dict,
        rule_type: str,
        rule_desc: str,
        created_at: str,
        status: str = "pending",
        resolved_at: Optional[str] = None,
        resolver: Optional[str] = None,
        channel: Optional[str] = None,
        notes: Optional[str] = None,
    ):
        self.request_id = request_id
        self.tool_name = tool_name
        self.call_args = call_args
        self.rule_type = rule_type
        self.rule_desc = rule_desc
        self.created_at = created_at
        self.status = status          # pending | approved | denied
        self.resolved_at = resolved_at
        self.resolver = resolver       # "alice@company.com", "cli", "slack", ...
        self.channel = channel         # "cli", "slack", "api", ...
        self.notes = notes

    def to_dict(self) -> dict:
        return {f: getattr(self, f) for f in self._FIELDS}

    @classmethod
    def from_dict(cls, d: dict) -> "ApprovalRequest":
        return cls(**{f: d.get(f) for f in cls._FIELDS})


# ---------------------------------------------------------------------------
# _PendingEntry: in-process, never serialised
# ---------------------------------------------------------------------------

class ApprovalAlreadyExecutedError(RuntimeError):
    """Raised when PendingApprovalError.execute() is called more than once."""


def _snapshot(value: Any, what: str) -> Any:
    """
    Deep copy call arguments so later mutation by the caller cannot change
    what an approved call runs with.
    """
    try:
        return copy.deepcopy(value)
    except Exception as exc:  # deepcopy can fail for many reasons
        raise TypeError(
            f"gatekeep could not copy the {what} of a call queued for approval "
            f"({type(exc).__name__}: {exc}). Arguments of calls that need human "
            "approval must support copy.deepcopy."
        ) from exc


class _PendingEntry:
    __slots__ = ("request", "wrapper", "args", "kwargs", "_event", "_decision", "_executed")

    def __init__(
        self,
        request: ApprovalRequest,
        wrapper: "ContractWrapper",
        args: tuple,
        kwargs: dict,
    ):
        self.request = request
        self.wrapper = wrapper
        self.args = args
        self.kwargs = kwargs
        self._event: threading.Event = threading.Event()
        self._decision: Optional[str] = None
        self._executed: bool = False

    def consume(self) -> bool:
        """Mark the approved call as executed. Returns False if already consumed."""
        if self._executed:
            return False
        self._executed = True
        return True

    def resolve(self, decision: str) -> None:
        self._decision = decision
        self._event.set()

    def wait(self, timeout: Optional[float] = None) -> Optional[str]:
        """Block until resolved. Returns decision string or None on timeout."""
        self._event.wait(timeout=timeout)
        return self._decision  # None when timeout fired before event was set


# ---------------------------------------------------------------------------
# PendingApprovalError: the public exception
# ---------------------------------------------------------------------------

class PendingApprovalError(Exception):
    """
    Raised by ask-human policy (async mode) when a call is queued for review.

    The agent catches this, optionally stores it, and can:

        try:
            result = mw.dispatch("send_email", args)
        except PendingApprovalError as e:
            pending[e.request_id] = e
            # ... do other work ...
            decision = e.wait(timeout=300)   # block until resolved
            if decision == "approved":
                result = e.execute()         # re-run with bypass
    """

    def __init__(
        self,
        request_id: str,
        request: ApprovalRequest,
        entry: _PendingEntry,
        queue: "ApprovalQueue",
    ):
        self.request_id = request_id
        self.request = request
        self._entry = entry
        self._queue = queue
        super().__init__(
            f"Call to '{request.tool_name}' is pending approval "
            f"(id: {request_id})"
        )

    def wait(self, timeout: Optional[float] = None) -> Optional[str]:
        """
        Block until the request is resolved.

        Returns 'approved', 'denied', or None if timeout fires first.
        """
        return self._entry.wait(timeout=timeout)

    def execute(self) -> Any:
        """
        Execute the original call with this contract's own checks bypassed.
        Only valid after wait() returns 'approved'.

        Each approval can be executed once.  The arguments are the snapshot
        taken when the call was queued, so changing the original objects after
        submission does not change what runs.

        Raises:
            ValueError: the request is not approved.
            ApprovalAlreadyExecutedError: this approval was already executed.
        """
        if self._entry._decision != "approved":
            raise ValueError(
                f"Cannot execute: request {self.request_id} is not approved "
                f"(status: {self._entry._decision!r})"
            )
        with self._queue._lock:
            consumed = self._entry.consume()
        if not consumed:
            raise ApprovalAlreadyExecutedError(
                f"Cannot execute: request {self.request_id} has already been executed. "
                "Each approval can be used once."
            )
        return self._entry.wrapper.execute_bypass(*self._entry.args, **self._entry.kwargs)

    def is_resolved(self) -> bool:
        return self._entry._event.is_set()


# ---------------------------------------------------------------------------
# ApprovalQueue
# ---------------------------------------------------------------------------

class ApprovalQueue:
    """
    Thread-safe in-process queue for pending tool-call approvals.

    Optionally backed by a LocalApprovalStore for durable audit records.
    The in-process threading.Event is never persisted: process restarts
    will leave old "pending" records in the store but cannot resolve them.
    """

    def __init__(self, store: Optional[Any] = None):
        self._store = store
        self._entries: Dict[str, _PendingEntry] = {}
        self._lock = threading.Lock()

    def submit(
        self,
        violation: "_ContractViolation",
        wrapper: "ContractWrapper",
        args: tuple,
        kwargs: dict,
        call_args: dict,
    ) -> PendingApprovalError:
        """
        Submit a pending call. Returns a PendingApprovalError to be raised
        by the caller (the async policy handler).

        args and kwargs are deep copied here, so mutating them after the call
        was queued cannot change what runs once the call is approved.
        """
        request_id = _new_id()
        request = ApprovalRequest(
            request_id=request_id,
            tool_name=wrapper.name,
            call_args=call_args,
            rule_type=violation.rule_type,
            rule_desc=violation.description,
            created_at=_now(),
        )
        entry = _PendingEntry(
            request,
            wrapper,
            _snapshot(tuple(args), "positional arguments"),
            _snapshot(dict(kwargs), "keyword arguments"),
        )

        with self._lock:
            self._entries[request_id] = entry
            if self._store is not None:
                self._store.save(request)

        return PendingApprovalError(request_id, request, entry, self)

    def resolve(
        self,
        request_id: str,
        decision: str,
        resolver: Optional[str] = None,
        channel: Optional[str] = None,
        notes: Optional[str] = None,
    ) -> ApprovalRequest:
        """
        Resolve a pending request with decision = 'approved' or 'denied'.

        Wakes any thread blocked in PendingApprovalError.wait() and writes
        an audit event to the event log.

        Raises:
            KeyError:   unknown request_id
            ValueError: already resolved, or invalid decision string
        """
        if decision not in ("approved", "denied"):
            raise ValueError(
                f"decision must be 'approved' or 'denied', got {decision!r}"
            )

        with self._lock:
            entry = self._entries.get(request_id)
            if entry is None:
                raise KeyError(f"No pending approval with id {request_id!r}")
            if entry.request.status != "pending":
                raise ValueError(
                    f"Request {request_id!r} is already {entry.request.status!r}"
                )

            entry.request.status = decision
            entry.request.resolved_at = _now()
            entry.request.resolver = resolver
            entry.request.channel = channel
            entry.request.notes = notes

            if self._store is not None:
                self._store.save(entry.request)

        # Log the resolution audit event via the wrapper's event logger
        entry.wrapper.event_logger.log(
            decision,  # "approved" or "denied"
            entry.request.tool_name,
            entry.request.call_args,
            rule_type=entry.request.rule_type,
            rule_desc=entry.request.rule_desc,
            approver=resolver,
            channel=channel,
        )

        # Wake any waiting thread last: the log entry is written before waking
        entry.resolve(decision)
        return entry.request

    def get_pending(self) -> List[ApprovalRequest]:
        with self._lock:
            return [
                e.request for e in self._entries.values()
                if e.request.status == "pending"
            ]

    def get_request(self, request_id: str) -> Optional[ApprovalRequest]:
        with self._lock:
            entry = self._entries.get(request_id)
            return entry.request if entry else None

    def is_resolved(self, request_id: str) -> bool:
        with self._lock:
            entry = self._entries.get(request_id)
            return entry is not None and entry.request.status != "pending"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _new_id() -> str:
    return "req_" + uuid.uuid4().hex[:12]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()
