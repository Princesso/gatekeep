"""
Tests for require(), forbid(), always_check(), and the @contract decorator.
"""
import pytest
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from gatekeep import contract, forbid, require, always_check, ContractViolationError


# ---------------------------------------------------------------------------
# require / forbid direct behaviour
# ---------------------------------------------------------------------------

def test_require_passes_when_truthy():
    require(lambda: True)  # no exception


def test_require_raises_on_falsy():
    with pytest.raises(ContractViolationError) as exc_info:
        require(lambda: False)
    assert exc_info.value.rule_type == "misuse"


def test_forbid_passes_when_falsy():
    forbid(lambda: False)  # no exception


def test_forbid_raises_on_truthy():
    with pytest.raises(ContractViolationError) as exc_info:
        forbid(lambda: True)
    assert exc_info.value.rule_type == "misuse"


def test_require_description():
    with pytest.raises(ContractViolationError) as exc_info:
        require(lambda: False, description="value must be positive")
    assert "value must be positive" in exc_info.value.description


def test_forbid_description():
    with pytest.raises(ContractViolationError) as exc_info:
        forbid(lambda: True, description="admin action is forbidden")
    assert "admin action is forbidden" in exc_info.value.description


# ---------------------------------------------------------------------------
# always_check
# ---------------------------------------------------------------------------

def test_always_check_raises():
    with pytest.raises(ContractViolationError) as exc_info:
        always_check("approval required")
    assert exc_info.value.rule_type == "misuse"
    assert "approval required" in exc_info.value.description


def test_always_check_default_description():
    with pytest.raises(ContractViolationError) as exc_info:
        always_check()
    assert "manual review required" in exc_info.value.description


def test_always_check_via_contract_policy(tmp_path):
    from gatekeep import configure_logger
    configure_logger(log_path=str(tmp_path / "events.jsonl"))

    @contract(policy="block")
    def must_be_reviewed(x):
        always_check("needs sign-off")
        return x

    with pytest.raises(ContractViolationError) as exc_info:
        must_be_reviewed(42)
    assert "needs sign-off" in str(exc_info.value)


def test_always_check_is_skipped_in_bypass(tmp_path):
    from gatekeep import configure_logger
    configure_logger(log_path=str(tmp_path / "events.jsonl"))

    calls = []

    @contract(policy="monitor")
    def monitored_tool(x):
        always_check("this should be skipped")  # logged, but does not stop the call
        calls.append(x)
        return x

    assert monitored_tool(7) == 7
    assert calls == [7]


# ---------------------------------------------------------------------------
# @contract decorator: passing cases
# ---------------------------------------------------------------------------

def test_contract_allows_passing_require(tmp_path):
    from gatekeep import configure_logger
    configure_logger(log_path=str(tmp_path / "events.jsonl"))

    @contract
    def add(x, y):
        require(lambda: x > 0)
        return x + y

    assert add(1, 2) == 3


def test_contract_allows_passing_forbid(tmp_path):
    from gatekeep import configure_logger
    configure_logger(log_path=str(tmp_path / "events.jsonl"))

    @contract
    def greet(name):
        forbid(lambda: name == "")
        return f"Hello, {name}!"

    assert greet("Alice") == "Hello, Alice!"


def test_contract_multiple_rules_all_pass(tmp_path):
    from gatekeep import configure_logger
    configure_logger(log_path=str(tmp_path / "events.jsonl"))

    @contract
    def process(value):
        require(lambda: value > 0)
        require(lambda: value < 100)
        forbid(lambda: value == 42)
        return value * 2

    assert process(10) == 20


# ---------------------------------------------------------------------------
# @contract decorator: block policy (default)
# ---------------------------------------------------------------------------

def test_contract_block_on_require_failure(tmp_path):
    from gatekeep import configure_logger
    configure_logger(log_path=str(tmp_path / "events.jsonl"))

    @contract(policy="block")
    def positive_only(x):
        require(lambda: x > 0, description="x must be positive")
        return x

    with pytest.raises(ContractViolationError) as exc_info:
        positive_only(-5)
    assert exc_info.value.rule_type == "require"
    assert "x must be positive" in str(exc_info.value)


def test_contract_block_on_forbid_failure(tmp_path):
    from gatekeep import configure_logger
    configure_logger(log_path=str(tmp_path / "events.jsonl"))

    @contract(policy="block")
    def no_admin(role):
        forbid(lambda: role == "admin", description="admin role forbidden")
        return role

    with pytest.raises(ContractViolationError) as exc_info:
        no_admin("admin")
    assert exc_info.value.rule_type == "forbid"


def test_contract_block_stops_execution(tmp_path):
    from gatekeep import configure_logger
    configure_logger(log_path=str(tmp_path / "events.jsonl"))

    side_effects = []

    @contract(policy="block")
    def risky(x):
        require(lambda: x > 0)
        side_effects.append("executed")  # should NOT run when contract fails
        return x

    with pytest.raises(ContractViolationError):
        risky(-1)

    assert side_effects == [], "actual function body should not have run"


# ---------------------------------------------------------------------------
# @contract decorator: monitor policy
# ---------------------------------------------------------------------------

def test_contract_monitor_logs_but_allows(tmp_path, capsys):
    from gatekeep import configure_logger
    configure_logger(log_path=str(tmp_path / "events.jsonl"))

    side_effects = []

    @contract(policy="monitor")
    def loose(x):
        require(lambda: x > 0, description="x should be positive")
        side_effects.append("ran")
        return x * 10

    loose(-5)

    assert "ran" in side_effects
    captured = capsys.readouterr()
    assert "MONITOR" in captured.err


def test_contract_monitor_returns_value(tmp_path):
    from gatekeep import configure_logger
    configure_logger(log_path=str(tmp_path / "events.jsonl"))

    @contract(policy="monitor")
    def lenient(x):
        forbid(lambda: x < 0)
        return x + 1

    result = lenient(-1)
    assert result == 0  # -1 + 1


# ---------------------------------------------------------------------------
# @contract decorator: registry
# ---------------------------------------------------------------------------

def test_contract_registers_by_name(tmp_path):
    from gatekeep import configure_logger, get_contract
    configure_logger(log_path=str(tmp_path / "events.jsonl"))

    @contract
    def my_unique_tool_xyz(x):
        require(lambda: x > 0)

    wrapper = get_contract("my_unique_tool_xyz")
    assert wrapper is not None
    assert wrapper.name == "my_unique_tool_xyz"


# ---------------------------------------------------------------------------
# Stacked rules: first failing rule short-circuits
# ---------------------------------------------------------------------------

def test_stacked_rules_first_failure_wins(tmp_path):
    from gatekeep import configure_logger
    configure_logger(log_path=str(tmp_path / "events.jsonl"))

    checks_run = []

    @contract(policy="block")
    def stacked(x):
        def check1():
            checks_run.append(1)
            return x > 0
        def check2():
            checks_run.append(2)
            return x < 100

        require(check1)
        require(check2)  # should not run when check1 fails
        return x

    with pytest.raises(ContractViolationError):
        stacked(-1)

    assert checks_run == [1]


# ---------------------------------------------------------------------------
# Rule helpers used outside @contract
# ---------------------------------------------------------------------------

def test_rule_helpers_outside_contract_raise_public_error():
    for call in (
        lambda: require(lambda: False),
        lambda: forbid(lambda: True),
        lambda: always_check("review"),
    ):
        with pytest.raises(ContractViolationError) as exc_info:
            call()
        assert exc_info.value.rule_type == "misuse"
        assert "@contract" in str(exc_info.value)
        assert not type(exc_info.value).__name__.startswith("_")


def test_rule_helper_misuse_is_not_swallowed_by_contract():
    """A misuse error raised by a helper must not be treated as a rule signal."""
    def helper():
        require(lambda: False)

    with pytest.raises(ContractViolationError):
        helper()


# ---------------------------------------------------------------------------
# Nested contracts and scoped bypass
# ---------------------------------------------------------------------------

def _nested_tools(outer_policy, calls):
    @contract(policy="block")
    def nested_inner_delete(path):
        forbid(lambda: path.startswith("/etc"), description="protected path")
        calls.append(("inner", path))
        return f"deleted {path}"

    @contract(policy=outer_policy)
    def nested_outer_cleanup(paths):
        always_check("cleanup needs approval")
        return [nested_inner_delete(p) for p in paths]

    return nested_outer_cleanup, nested_inner_delete


def test_monitor_outer_does_not_bypass_inner_contract(tmp_path):
    from gatekeep import configure_logger
    configure_logger(log_path=str(tmp_path / "events.jsonl"))
    calls = []
    outer, _ = _nested_tools("monitor", calls)

    with pytest.raises(ContractViolationError) as exc_info:
        outer(["/tmp/a", "/etc/passwd"])
    assert exc_info.value.tool_name == "nested_inner_delete"
    assert ("inner", "/etc/passwd") not in calls


def test_approved_outer_does_not_bypass_inner_contract(tmp_path, monkeypatch):
    from gatekeep import configure_logger
    from gatekeep.policies import configure_ask_human
    configure_logger(log_path=str(tmp_path / "events.jsonl"))
    configure_ask_human(timeout=None)
    calls = []
    outer, _ = _nested_tools("ask-human", calls)

    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("gatekeep.policies._read_with_timeout", lambda prompt, timeout: "y")

    # Safe inner calls are approved along with the outer call and run.
    assert outer(["/tmp/a"]) == ["deleted /tmp/a"]

    # The inner contract still blocks a protected path after outer approval.
    with pytest.raises(ContractViolationError) as exc_info:
        outer(["/etc/passwd"])
    assert exc_info.value.tool_name == "nested_inner_delete"
    assert ("inner", "/etc/passwd") not in calls


def test_async_approved_outer_does_not_bypass_inner_contract(tmp_path):
    from gatekeep import configure_logger, PendingApprovalError
    from gatekeep.approval import ApprovalQueue
    from gatekeep.policies import configure_ask_human, reset_ask_human_config
    configure_logger(log_path=str(tmp_path / "events.jsonl"))
    queue = ApprovalQueue()
    configure_ask_human(mode="async", queue=queue)
    calls = []
    outer, _ = _nested_tools("ask-human", calls)
    try:
        with pytest.raises(PendingApprovalError) as exc_info:
            outer(["/etc/passwd"])
        pending = exc_info.value
        queue.resolve(pending.request_id, "approved", resolver="tester")
        assert pending.wait(timeout=1) == "approved"
        with pytest.raises(ContractViolationError) as inner_exc:
            pending.execute()
        assert inner_exc.value.tool_name == "nested_inner_delete"
        assert ("inner", "/etc/passwd") not in calls
    finally:
        reset_ask_human_config()


def test_bypass_does_not_leak_after_monitored_call(tmp_path):
    from gatekeep import configure_logger
    configure_logger(log_path=str(tmp_path / "events.jsonl"))

    @contract(policy="monitor")
    def nested_monitored(x):
        always_check("logged")
        return x

    @contract(policy="block")
    def nested_blocked_after(x):
        forbid(lambda: True, description="always blocked")
        return x

    nested_monitored(1)
    with pytest.raises(ContractViolationError):
        nested_blocked_after(1)


def test_duplicate_contract_name_warns(tmp_path):
    from gatekeep import configure_logger
    from gatekeep.core import get_contract
    configure_logger(log_path=str(tmp_path / "events.jsonl"))

    @contract(policy="block")
    def duplicate_tool_xyz(x):
        return x

    first = get_contract("duplicate_tool_xyz")

    with pytest.warns(UserWarning, match="already registered"):
        @contract(policy="block")
        def duplicate_tool_xyz(x):  # noqa: F811
            return x * 2

    assert get_contract("duplicate_tool_xyz") is not first
