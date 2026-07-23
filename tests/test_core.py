"""
Tests for require(), forbid(), always_check(), and the @contract decorator.
"""
import pytest
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from gatekeep import contract, forbid, require, always_check, ContractViolationError
from gatekeep.core import _ContractViolation, _bypass_active


# ---------------------------------------------------------------------------
# require / forbid direct behaviour
# ---------------------------------------------------------------------------

def test_require_passes_when_truthy():
    require(lambda: True)  # no exception


def test_require_raises_on_falsy():
    with pytest.raises(_ContractViolation) as exc_info:
        require(lambda: False)
    assert exc_info.value.rule_type == "require"


def test_forbid_passes_when_falsy():
    forbid(lambda: False)  # no exception


def test_forbid_raises_on_truthy():
    with pytest.raises(_ContractViolation) as exc_info:
        forbid(lambda: True)
    assert exc_info.value.rule_type == "forbid"


def test_require_description():
    with pytest.raises(_ContractViolation) as exc_info:
        require(lambda: False, description="value must be positive")
    assert "value must be positive" in exc_info.value.description


def test_forbid_description():
    with pytest.raises(_ContractViolation) as exc_info:
        forbid(lambda: True, description="admin action is forbidden")
    assert "admin action is forbidden" in exc_info.value.description


# ---------------------------------------------------------------------------
# always_check
# ---------------------------------------------------------------------------

def test_always_check_raises():
    with pytest.raises(_ContractViolation) as exc_info:
        always_check("approval required")
    assert exc_info.value.rule_type == "always_check"
    assert "approval required" in exc_info.value.description


def test_always_check_default_description():
    with pytest.raises(_ContractViolation) as exc_info:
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
    from gatekeep.core import _local
    configure_logger(log_path=str(tmp_path / "events.jsonl"))

    old = getattr(_local, "bypass_checks", False)
    _local.bypass_checks = True
    try:
        always_check("this should be skipped")  # should NOT raise
    finally:
        _local.bypass_checks = old


# ---------------------------------------------------------------------------
# @contract decorator — passing cases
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
# @contract decorator — block policy (default)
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
# @contract decorator — monitor policy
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

    result = loose(-5)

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
# @contract decorator — registry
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
# Stacked rules — first failing rule short-circuits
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
