"""
Core machinery: require(), forbid(), always_check(), and the @contract decorator.

Design notes:
- require/forbid evaluate their lambdas eagerly and raise _ContractViolation on failure.
- Thread-local bypass flag lets the policy layer re-run a function after human approval
  or under monitor policy without re-triggering the checks.
- @contract registers the wrapped function by name in _registry so MCP middleware
  can look it up without needing a direct import reference.
- always_check() is sugar for forbid(lambda: True) — the idiomatic way to say
  "always trigger the configured policy for this call."
"""
from __future__ import annotations

import inspect
import threading
from functools import wraps
from typing import Any, Callable, Dict, Optional

_local = threading.local()

# Global registry: tool_name -> ContractWrapper instance
_registry: Dict[str, "ContractWrapper"] = {}


class _ContractViolation(Exception):
    """Internal signal raised by require/forbid; never escapes the decorator."""
    def __init__(self, rule_type: str, fn: Callable, description: str):
        self.rule_type = rule_type
        self.fn = fn
        self.description = description
        super().__init__(f"{rule_type} violated: {description}")


class ContractViolationError(Exception):
    """Public exception raised when a contract is violated and policy=block (or denied)."""
    def __init__(self, rule_type: str, description: str, tool_name: str, call_args: dict):
        self.rule_type = rule_type
        self.description = description
        self.tool_name = tool_name
        self.call_args = call_args
        super().__init__(
            f"[{tool_name}] Contract violation ({rule_type}): {description}"
        )


def _bypass_active() -> bool:
    return getattr(_local, "bypass_checks", False)


def require(fn: Callable, description: Optional[str] = None) -> None:
    """Assert that fn() returns truthy. Trigger policy if not."""
    if _bypass_active():
        return
    result = fn()
    if not result:
        desc = description or _describe(fn)
        raise _ContractViolation("require", fn, desc)


def forbid(fn: Callable, description: Optional[str] = None) -> None:
    """Assert that fn() returns falsy. Trigger policy if truthy."""
    if _bypass_active():
        return
    result = fn()
    if result:
        desc = description or _describe(fn)
        raise _ContractViolation("forbid", fn, desc)


def always_check(description: str = "manual review required") -> None:
    """
    Unconditionally trigger the configured policy for this contract.

    Use this as the readable way to say "always ask a human before this runs":

        @contract(policy="ask-human")
        def send_email(to, body):
            require(lambda: to.endswith("@company.com"))
            always_check("human approval required for all outbound email")

    Equivalent to forbid(lambda: True, description=description), but far more
    legible to a reader unfamiliar with that idiom.
    """
    if _bypass_active():
        return
    raise _ContractViolation("always_check", lambda: True, description)


def _describe(fn: Callable) -> str:
    """Best-effort human-readable description of a lambda/callable."""
    try:
        src = inspect.getsource(fn).strip()
        if "lambda" in src:
            idx = src.index("lambda")
            src = src[idx:]
        return src[:120]
    except (OSError, TypeError):
        return repr(fn)


class ContractWrapper:
    """Holds a registered contract function, its policy, and the event logger."""

    def __init__(self, func: Callable, policy: str, event_logger: Any):
        self.func = func
        self.policy = policy
        self.event_logger = event_logger
        self.name = func.__name__

    def check(self, *args, **kwargs) -> Any:
        """
        Run the contract function, intercept violations, apply policy.
        Returns the function's return value on success (pass-through).
        Raises ContractViolationError on block or denial.
        """
        from gatekeep.policies import apply_policy

        call_args = _build_call_args(self.func, args, kwargs)

        try:
            result = self.func(*args, **kwargs)
            self.event_logger.log("allowed", self.name, call_args)
            return result
        except _ContractViolation as v:
            return apply_policy(
                policy=self.policy,
                violation=v,
                wrapper=self,
                args=args,
                kwargs=kwargs,
                call_args=call_args,
            )

    def execute_bypass(self, *args, **kwargs) -> Any:
        """Re-run the wrapped function with all contract checks disabled."""
        old = getattr(_local, "bypass_checks", False)
        _local.bypass_checks = True
        try:
            return self.func(*args, **kwargs)
        finally:
            _local.bypass_checks = old


def _build_call_args(func: Callable, args: tuple, kwargs: dict) -> dict:
    try:
        sig = inspect.signature(func)
        bound = sig.bind(*args, **kwargs)
        bound.apply_defaults()
        return dict(bound.arguments)
    except TypeError:
        return {"args": args, "kwargs": kwargs}


def contract(fn: Optional[Callable] = None, *, policy: str = "block"):
    """
    Decorator that attaches runtime contracts to a function.

    Usage:
        @contract
        def my_tool(x):
            require(lambda: x > 0)

        @contract(policy="ask-human")
        def send_email(to, body):
            require(lambda: to.endswith("@company.com"))
            always_check("human approval required")
    """
    def decorator(func: Callable) -> Callable:
        from gatekeep.events import get_event_logger

        wrapper = ContractWrapper(func, policy, get_event_logger())
        _registry[func.__name__] = wrapper

        @wraps(func)
        def wrapped(*args, **kwargs):
            return wrapper.check(*args, **kwargs)

        wrapped._contract_wrapper = wrapper
        return wrapped

    if fn is not None:
        return decorator(fn)
    return decorator


def get_contract(name: str) -> Optional[ContractWrapper]:
    """Look up a registered contract by tool/function name."""
    return _registry.get(name)
