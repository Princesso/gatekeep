"""
The three v1 policies: block, ask-human, monitor.

v2.1 additions to ask-human:
  - mode="async": queues the call instead of blocking; raises PendingApprovalError
  - Pluggable notification channels (CLIChannel, SlackWebhookChannel, ...)
  - Configurable server_base_url for approve/deny links in notifications

Sync mode still works as before: TTY check → interactive prompt with timeout →
auto-deny on non-TTY or timeout.
"""
from __future__ import annotations

import sys
import threading
from typing import Any, List, Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from gatekeep.core import ContractWrapper, _ContractViolation


# ---------------------------------------------------------------------------
# ask-human configuration
# ---------------------------------------------------------------------------

class AskHumanConfig:
    """
    Global configuration for the ask-human policy.

    Sync-mode attributes:
        timeout:           Seconds to wait before falling back. None = no timeout.
        timeout_decision:  "deny" or "approve" when timeout fires.
        non_tty_decision:  "deny" or "approve" when stdin is not a terminal.

    Async-mode attributes:
        mode:              "sync" (default) or "async".
        queue:             ApprovalQueue instance (required when mode="async").
        channels:          List[NotificationChannel] — channels to notify on submit.
        server_base_url:   Base URL of the ApprovalServer, e.g. "http://localhost:8080".
                           Passed to channels for approve/deny link construction.
    """

    def __init__(self) -> None:
        # sync
        self.mode: str = "sync"
        self.timeout: Optional[float] = 30.0
        self.timeout_decision: str = "deny"
        self.non_tty_decision: str = "deny"
        # async
        self.queue: Optional[Any] = None
        self.channels: List[Any] = []
        self.server_base_url: Optional[str] = None


_ask_human_config = AskHumanConfig()


def configure_ask_human(
    mode: str = "sync",
    timeout: Optional[float] = 30.0,
    timeout_decision: str = "deny",
    non_tty_decision: str = "deny",
    queue: Optional[Any] = None,
    channels: Optional[List[Any]] = None,
    server_base_url: Optional[str] = None,
) -> None:
    """
    Configure the ask-human policy globally.

    Sync (default):

        configure_ask_human(timeout=10, timeout_decision="deny")

    Async (v2.1):

        from gatekeep.approval import ApprovalQueue, ApprovalServer
        from gatekeep.approval.channels import CLIChannel

        queue = ApprovalQueue()
        server = ApprovalServer(queue, port=8080).start()
        configure_ask_human(
            mode="async",
            queue=queue,
            channels=[CLIChannel()],
            server_base_url=server.base_url(),
        )
    """
    _ask_human_config.mode = mode
    _ask_human_config.timeout = timeout
    _ask_human_config.timeout_decision = timeout_decision
    _ask_human_config.non_tty_decision = non_tty_decision
    _ask_human_config.queue = queue
    _ask_human_config.channels = channels if channels is not None else []
    _ask_human_config.server_base_url = server_base_url


def reset_ask_human_config() -> None:
    """Reset to defaults.  Useful in tests."""
    global _ask_human_config
    _ask_human_config.__init__()


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

def _fmt_violation(violation: "_ContractViolation", call_args: dict) -> str:
    return "\n".join([
        f"  Rule   : {violation.rule_type}",
        f"  Check  : {violation.description}",
        f"  Args   : {call_args}",
    ])


def _args_display(call_args: dict, max_len: int = 80) -> str:
    parts = [f"{k}={v!r}" for k, v in call_args.items()]
    joined = ", ".join(parts)
    return (joined[:max_len] + "…") if len(joined) > max_len else joined


# ---------------------------------------------------------------------------
# block
# ---------------------------------------------------------------------------

def policy_block(
    violation: "_ContractViolation",
    wrapper: "ContractWrapper",
    args: tuple,
    kwargs: dict,
    call_args: dict,
) -> Any:
    from gatekeep.core import ContractViolationError

    print(
        f"\n[BLOCKED] {wrapper.name}({_args_display(call_args)})\n"
        f"{_fmt_violation(violation, call_args)}\n"
        f"  Decision: blocked by policy\n",
        file=sys.stderr,
        flush=True,
    )
    wrapper.event_logger.log("blocked", wrapper.name, call_args, violation=violation)
    raise ContractViolationError(
        rule_type=violation.rule_type,
        description=violation.description,
        tool_name=wrapper.name,
        call_args=call_args,
    )


# ---------------------------------------------------------------------------
# ask-human — sync path (v1 behaviour, unchanged)
# ---------------------------------------------------------------------------

def _read_with_timeout(prompt: str, timeout: Optional[float]) -> Optional[str]:
    """Read a line from stdin with an optional timeout via a daemon thread."""
    print(prompt, end="", flush=True)

    if timeout is None:
        line = sys.stdin.readline()
        return line.strip().lower() if line else ""

    result: list = []
    exc: list = []

    def _reader() -> None:
        try:
            line = sys.stdin.readline()
            result.append(line.strip().lower() if line else "")
        except Exception as e:
            exc.append(e)

    t = threading.Thread(target=_reader, daemon=True)
    t.start()
    t.join(timeout)

    if exc:
        raise exc[0]
    if not result:
        print()  # newline so the next output doesn't appear on the prompt line
        return None  # timeout
    return result[0]


def _policy_ask_human_sync(
    violation: "_ContractViolation",
    wrapper: "ContractWrapper",
    args: tuple,
    kwargs: dict,
    call_args: dict,
) -> Any:
    from gatekeep.core import ContractViolationError

    cfg = _ask_human_config

    # ── non-interactive check ────────────────────────────────────────────────
    stdin_is_tty = hasattr(sys.stdin, "isatty") and sys.stdin.isatty()
    if not stdin_is_tty:
        decision = cfg.non_tty_decision
        reason = "non_tty_stdin"
        print(
            f"\n[ASK-HUMAN] {wrapper.name}({_args_display(call_args)})\n"
            f"{_fmt_violation(violation, call_args)}\n"
            f"  Decision: {decision} (stdin is not a TTY — reason: {reason})\n",
            file=sys.stderr,
            flush=True,
        )
        if decision == "approve":
            wrapper.event_logger.log(
                "approved", wrapper.name, call_args,
                violation=violation, reason=reason,
            )
            return wrapper.execute_bypass(*args, **kwargs)
        else:
            wrapper.event_logger.log(
                "denied", wrapper.name, call_args,
                violation=violation, reason=reason,
            )
            raise ContractViolationError(
                rule_type=violation.rule_type,
                description=violation.description,
                tool_name=wrapper.name,
                call_args=call_args,
            )

    # ── interactive prompt ───────────────────────────────────────────────────
    print(
        f"\n[APPROVAL REQUIRED] {wrapper.name}({_args_display(call_args)})\n"
        f"{_fmt_violation(violation, call_args)}\n",
        file=sys.stderr,
        flush=True,
    )

    timeout_label = f"{cfg.timeout}s" if cfg.timeout else "∞"
    try:
        answer = _read_with_timeout(
            f"  Approve this call? [y/N] (timeout {timeout_label}): ",
            cfg.timeout,
        )
    except (EOFError, KeyboardInterrupt):
        answer = None

    if answer is None:
        decision = cfg.timeout_decision
        reason = "approval_timeout"
        print(
            f"  Decision: {decision} (timeout after {cfg.timeout}s)\n",
            file=sys.stderr,
            flush=True,
        )
        if decision == "approve":
            wrapper.event_logger.log(
                "approved", wrapper.name, call_args,
                violation=violation, reason=reason,
            )
            return wrapper.execute_bypass(*args, **kwargs)
        else:
            wrapper.event_logger.log(
                "denied", wrapper.name, call_args,
                violation=violation, reason=reason,
            )
            raise ContractViolationError(
                rule_type=violation.rule_type,
                description=violation.description,
                tool_name=wrapper.name,
                call_args=call_args,
            )

    if answer in ("y", "yes"):
        print(f"  Decision: approved by human\n", file=sys.stderr, flush=True)
        wrapper.event_logger.log("approved", wrapper.name, call_args, violation=violation)
        return wrapper.execute_bypass(*args, **kwargs)
    else:
        print(f"  Decision: denied by human\n", file=sys.stderr, flush=True)
        wrapper.event_logger.log("denied", wrapper.name, call_args, violation=violation)
        raise ContractViolationError(
            rule_type=violation.rule_type,
            description=violation.description,
            tool_name=wrapper.name,
            call_args=call_args,
        )


# ---------------------------------------------------------------------------
# ask-human — async path (v2.1)
# ---------------------------------------------------------------------------

def _policy_ask_human_async(
    violation: "_ContractViolation",
    wrapper: "ContractWrapper",
    args: tuple,
    kwargs: dict,
    call_args: dict,
) -> Any:
    cfg = _ask_human_config

    if cfg.queue is None:
        raise ValueError(
            "ask-human mode='async' requires a configured ApprovalQueue.\n"
            "Call configure_ask_human(mode='async', queue=ApprovalQueue(), ...)"
        )

    # Submit to queue — get a PendingApprovalError to raise
    error = cfg.queue.submit(violation, wrapper, args, kwargs, call_args)

    # Send notifications via each configured channel
    for ch in cfg.channels:
        try:
            ch.notify(error.request, server_base_url=cfg.server_base_url)
        except Exception as exc:
            print(
                f"[gatekeep] Notification failed on channel "
                f"{getattr(ch, 'channel_name', repr(ch))}: {exc}",
                file=sys.stderr,
                flush=True,
            )

    # Log the pending event
    wrapper.event_logger.log("pending", wrapper.name, call_args, violation=violation)

    raise error


# ---------------------------------------------------------------------------
# ask-human — dispatcher
# ---------------------------------------------------------------------------

def policy_ask_human(
    violation: "_ContractViolation",
    wrapper: "ContractWrapper",
    args: tuple,
    kwargs: dict,
    call_args: dict,
) -> Any:
    if _ask_human_config.mode == "async":
        return _policy_ask_human_async(violation, wrapper, args, kwargs, call_args)
    return _policy_ask_human_sync(violation, wrapper, args, kwargs, call_args)


# ---------------------------------------------------------------------------
# monitor
# ---------------------------------------------------------------------------

def policy_monitor(
    violation: "_ContractViolation",
    wrapper: "ContractWrapper",
    args: tuple,
    kwargs: dict,
    call_args: dict,
) -> Any:
    print(
        f"\n[MONITOR] {wrapper.name}({_args_display(call_args)})\n"
        f"{_fmt_violation(violation, call_args)}\n"
        f"  Decision: violation logged, execution allowed\n",
        file=sys.stderr,
        flush=True,
    )
    wrapper.event_logger.log("monitored", wrapper.name, call_args, violation=violation)
    return wrapper.execute_bypass(*args, **kwargs)


# ---------------------------------------------------------------------------
# Policy registry
# ---------------------------------------------------------------------------

_POLICY_MAP = {
    "block": policy_block,
    "ask-human": policy_ask_human,
    "monitor": policy_monitor,
}


def apply_policy(
    policy: str,
    violation: "_ContractViolation",
    wrapper: "ContractWrapper",
    args: tuple,
    kwargs: dict,
    call_args: dict,
) -> Any:
    handler = _POLICY_MAP.get(policy)
    if handler is None:
        raise ValueError(
            f"Unknown policy {policy!r}. Choose from: {list(_POLICY_MAP)}"
        )
    return handler(violation, wrapper, args, kwargs, call_args)
