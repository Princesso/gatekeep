"""
Core machinery: require(), forbid(), always_check(), and the @contract decorator.

Design notes:
- require/forbid evaluate their lambdas eagerly and raise _ContractViolation on failure.
- A thread-local bypass set lets the policy layer re-run one approved function after
  human approval or under monitor policy without re-triggering its own checks.
  The bypass is scoped to that one contract: contracts called from inside the
  approved function are still checked.
- @contract registers the wrapped function by name in _registry so MCP middleware
  can look it up without needing a direct import reference. Re-registering a name
  emits a warning.
- always_check() is sugar for forbid(lambda: True): the idiomatic way to say
  "always trigger the configured policy for this call."
"""
from __future__ import annotations

import inspect
import threading
import warnings
from functools import wraps
from typing import Any, Callable, Dict, Optional

_local = threading.local()

# Global registry: tool_name -> ContractWrapper instance
_registry: Dict[str, "ContractWrapper"] = {}


class _ContractViolation(Exception):
    """Internal signal raised by require/forbid inside a contract."""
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


def _stack() -> list:
    """Stack of contracts currently being evaluated on this thread."""
    stack = getattr(_local, "stack", None)
    if stack is None:
        stack = []
        _local.stack = stack
    return stack


def _bypassed() -> set:
    """Contracts whose own checks are currently bypassed on this thread."""
    bypassed = getattr(_local, "bypassed", None)
    if bypassed is None:
        bypassed = set()
        _local.bypassed = bypassed
    return bypassed


def _bypass_active() -> bool:
    """
    True only when the innermost contract on this thread is being re-run after
    approval or under monitor policy.  A contract called from inside another
    contract's body is a different entry on the stack, so it is never bypassed
    by the outer approval.
    """
    stack = _stack()
    return bool(stack) and stack[-1] in _bypassed()


def _raise_violation(rule_type: str, fn: Callable, description: str) -> None:
    """
    Raise the internal violation signal inside a contract, or a public
    ContractViolationError when a rule helper is misused outside @contract.
    """
    if not _stack():
        raise ContractViolationError(
            rule_type="misuse",
            description=(
                f"{rule_type}() failed outside a contract: {description}. "
                "Rule helpers can only enforce policy inside a function decorated with @contract"
            ),
            tool_name="<no contract>",
            call_args={},
        )
    raise _ContractViolation(rule_type, fn, description)


def require(fn: Callable, description: Optional[str] = None) -> None:
    """Assert that fn() returns truthy. Trigger policy if not."""
    if _bypass_active():
        return
    result = fn()
    if not result:
        desc = description or _describe(fn)
        _raise_violation("require", fn, desc)


def forbid(fn: Callable, description: Optional[str] = None) -> None:
    """Assert that fn() returns falsy. Trigger policy if truthy."""
    if _bypass_active():
        return
    result = fn()
    if result:
        desc = description or _describe(fn)
        _raise_violation("forbid", fn, desc)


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
    _raise_violation("always_check", lambda: True, description)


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

        bypassed = _bypassed()
        if self in bypassed:
            # Re-entry into a contract that is being re-run after approval
            # (for example a recursive call).  Enforce its checks again.
            bypassed.discard(self)

        call_args = _build_call_args(self.func, args, kwargs)

        stack = _stack()
        stack.append(self)
        try:
            try:
                result = self.func(*args, **kwargs)
            except _ContractViolation as v:
                return apply_policy(
                    policy=self.policy,
                    violation=v,
                    wrapper=self,
                    args=args,
                    kwargs=kwargs,
                    call_args=call_args,
                )
            self.event_logger.log("allowed", self.name, call_args)
            return result
        finally:
            stack.pop()

    def execute_bypass(self, *args, **kwargs) -> Any:
        """
        Re-run the wrapped function with this contract's own checks disabled.

        The bypass applies only to this contract.  Any other contract called
        from inside the function body is checked as usual.
        """
        bypassed = _bypassed()
        already = self in bypassed
        bypassed.add(self)
        stack = _stack()
        stack.append(self)
        try:
            return self.func(*args, **kwargs)
        finally:
            stack.pop()
            if not already:
                bypassed.discard(self)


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
        previous = _registry.get(func.__name__)
        if previous is not None and previous.func is not func:
            warnings.warn(
                f"A contract named {func.__name__!r} is already registered and will be "
                "replaced. Contracts are looked up by function name, so MCP middleware "
                "will enforce the new contract for that tool.",
                UserWarning,
                stacklevel=2,
            )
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
