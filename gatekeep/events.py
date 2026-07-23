"""
Event logger: emits a structured JSON Lines record for every contract decision.

Event types: allowed | blocked | approved | denied | monitored | pending

Each record (fields present only when relevant):
  {
    "timestamp":  "<ISO-8601>",
    "event":      "approved",
    "tool":       "send_email",
    "call_args":  {"to": "...", "body": "..."},
    "rule_type":  "always_check",
    "rule_desc":  "human approval required",
    "reason":     "non_tty_stdin",   # on timeout/non-tty denials
    "approver":   "alice@corp.com",  # on approved/denied (async)
    "channel":    "slack"            # on approved/denied (async)
  }
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Dict, List, Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from gatekeep.core import _ContractViolation

from gatekeep.storage import LocalFileBackend, StorageBackend

_default_logger: Optional["EventLogger"] = None


class EventLogger:
    def __init__(self, backend: StorageBackend = None):
        self.backend = backend or LocalFileBackend()

    def log(
        self,
        event_type: str,
        tool_name: str,
        call_args: dict,
        violation: Optional["_ContractViolation"] = None,
        reason: Optional[str] = None,
        approver: Optional[str] = None,
        channel: Optional[str] = None,
        rule_type: Optional[str] = None,
        rule_desc: Optional[str] = None,
    ) -> None:
        """
        Emit one event record.

        violation:  If provided, rule_type/rule_desc are taken from it.
        rule_type,
        rule_desc:  Used for async-resolution events where the original
                    violation object is no longer in scope.
        reason:     Human-readable reason for non-interactive denials
                    (e.g. "non_tty_stdin", "approval_timeout").
        approver:   Who made the approve/deny decision (async mode).
        channel:    Which channel the decision arrived on (async mode).
        """
        record: dict = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "event": event_type,
            "tool": tool_name,
            "call_args": _sanitize(call_args),
        }
        if violation is not None:
            record["rule_type"] = violation.rule_type
            record["rule_desc"] = violation.description
        elif rule_type is not None:
            record["rule_type"] = rule_type
            if rule_desc is not None:
                record["rule_desc"] = rule_desc
        if reason is not None:
            record["reason"] = reason
        if approver is not None:
            record["approver"] = approver
        if channel is not None:
            record["channel"] = channel
        self.backend.append_event(record)

    def read_events(self) -> List[dict]:
        return self.backend.read_events()


def _sanitize(obj: object, max_str_len: int = 200) -> object:
    """Truncate long strings so log lines stay readable."""
    if isinstance(obj, dict):
        return {k: _sanitize(v, max_str_len) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_sanitize(v, max_str_len) for v in obj]
    if isinstance(obj, str) and len(obj) > max_str_len:
        return obj[:max_str_len] + "…"
    return obj


def get_event_logger() -> EventLogger:
    global _default_logger
    if _default_logger is None:
        _default_logger = EventLogger()
    return _default_logger


def configure_logger(
    backend: StorageBackend = None,
    log_path: str = None,
) -> EventLogger:
    """
    Replace the global event logger.
    Call before defining any contracts if you want a custom log path.
    """
    global _default_logger
    if backend is None and log_path:
        backend = LocalFileBackend(log_path)
    _default_logger = EventLogger(backend)
    return _default_logger
