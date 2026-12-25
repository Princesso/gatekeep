"""
Tests for the MCP middleware integration.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from gatekeep import configure_logger, contract, forbid, require, ContractViolationError
from gatekeep.mcp import MCPContractMiddleware


@pytest.fixture(autouse=True)
def isolated_logger(tmp_path):
    configure_logger(log_path=str(tmp_path / "events.jsonl"))
    yield


def _make_middleware():
    mw = MCPContractMiddleware()
    return mw


# ---------------------------------------------------------------------------
# Basic dispatch
# ---------------------------------------------------------------------------

def test_dispatch_calls_handler_when_no_contract():
    mw = _make_middleware()
    mw.register_handler("echo", lambda text: f"echo: {text}")
    result = mw.dispatch("echo", {"text": "hello"})
    assert result == "echo: hello"


def test_dispatch_raises_when_no_handler():
    mw = _make_middleware()
    with pytest.raises(KeyError):
        mw.dispatch("nonexistent_tool", {})


# ---------------------------------------------------------------------------
# Contract enforcement via middleware
# ---------------------------------------------------------------------------

def test_middleware_blocks_on_contract_violation():
    @contract(policy="block")
    def mcp_risky_abc(value):
        forbid(lambda: value < 0, description="value must not be negative")

    mw = _make_middleware()
    mw.register_handler("mcp_risky_abc", lambda value: value * 2)

    with pytest.raises(ContractViolationError):
        mw.dispatch("mcp_risky_abc", {"value": -5})


def test_middleware_passes_on_contract_success():
    @contract(policy="block")
    def mcp_safe_abc(value):
        require(lambda: value > 0, description="value must be positive")

    mw = _make_middleware()
    mw.register_handler("mcp_safe_abc", lambda value: value * 2)

    result = mw.dispatch("mcp_safe_abc", {"value": 3})
    assert result == 6


def test_middleware_passes_unchecked_tool():
    """A tool with no registered contract passes through without checks."""
    mw = _make_middleware()
    mw.register_handler("unchecked_tool", lambda x: x + 1)
    assert mw.dispatch("unchecked_tool", {"x": 41}) == 42


# ---------------------------------------------------------------------------
# MCP wire protocol adapter
# ---------------------------------------------------------------------------

def test_mcp_tools_call_success():
    @contract(policy="block")
    def mcp_wire_ok_abc(n):
        require(lambda: n >= 0)

    mw = _make_middleware()
    mw.register_handler("mcp_wire_ok_abc", lambda n: n * n)

    response = mw.mcp_tools_call({
        "method": "tools/call",
        "params": {"name": "mcp_wire_ok_abc", "arguments": {"n": 4}},
    })
    assert response["isError"] is False
    assert "16" in response["content"][0]["text"]


def test_mcp_tools_call_blocked():
    @contract(policy="block")
    def mcp_wire_blocked_abc(cmd):
        forbid(lambda: "rm" in cmd, description="rm is forbidden")

    mw = _make_middleware()
    mw.register_handler("mcp_wire_blocked_abc", lambda cmd: cmd)

    response = mw.mcp_tools_call({
        "method": "tools/call",
        "params": {"name": "mcp_wire_blocked_abc", "arguments": {"cmd": "rm -rf /"}},
    })
    assert response["isError"] is True
    assert "Contract violation" in response["content"][0]["text"]


def test_list_tools():
    mw = _make_middleware()
    mw.register_handler("tool_a", lambda: None)
    mw.register_handler("tool_b", lambda: None)
    tools = mw.list_tools()
    assert "tool_a" in tools
    assert "tool_b" in tools


# ---------------------------------------------------------------------------
# always_check via middleware
# ---------------------------------------------------------------------------

def test_middleware_always_check_triggers_policy():
    from gatekeep import always_check

    @contract(policy="block")
    def must_review_abc(data):
        always_check("all writes require review")

    mw = _make_middleware()
    mw.register_handler("must_review_abc", lambda data: data)

    with pytest.raises(ContractViolationError) as exc_info:
        mw.dispatch("must_review_abc", {"data": "payload"})
    assert "all writes require review" in str(exc_info.value)


# ---------------------------------------------------------------------------
# Malformed arguments
# ---------------------------------------------------------------------------

def _wire(name, arguments="__missing__"):
    params = {"name": name}
    if arguments != "__missing__":
        params["arguments"] = arguments
    return {"method": "tools/call", "params": params}


def _args_middleware():
    @contract(policy="block")
    def mcp_args_tool(value, label="x"):
        require(lambda: value > 0, description="value must be positive")

    mw = MCPContractMiddleware()
    calls = []
    mw.register_handler("mcp_args_tool", lambda value, label="x": calls.append(value) or value)
    return mw, calls


def test_mcp_tools_call_arguments_null_is_handled():
    mw, calls = _args_middleware()
    # Missing required "value": must be an error response, not a crash.
    response = mw.mcp_tools_call(_wire("mcp_args_tool", None))
    assert response["isError"] is True
    assert "Invalid arguments" in response["content"][0]["text"]
    assert calls == []


def test_mcp_tools_call_arguments_null_for_tool_without_required_args():
    mw = MCPContractMiddleware()
    mw.register_handler("mcp_no_args_tool", lambda: "ok")
    response = mw.mcp_tools_call(_wire("mcp_no_args_tool", None))
    assert response["isError"] is False
    assert response["content"][0]["text"] == "ok"


def test_mcp_tools_call_non_dict_arguments():
    mw, calls = _args_middleware()
    for bad in ([1, 2], "value=1", 5):
        response = mw.mcp_tools_call(_wire("mcp_args_tool", bad))
        assert response["isError"] is True
        assert "expected an object" in response["content"][0]["text"]
    assert calls == []


def test_mcp_tools_call_unexpected_argument_key():
    mw, calls = _args_middleware()
    response = mw.mcp_tools_call(_wire("mcp_args_tool", {"value": 1, "surprise": 2}))
    assert response["isError"] is True
    assert "Invalid arguments" in response["content"][0]["text"]
    assert calls == []

    # Also when the tool has no contract.
    mw.register_handler("mcp_plain_tool", lambda a: a)
    response = mw.mcp_tools_call(_wire("mcp_plain_tool", {"b": 1}))
    assert response["isError"] is True
    assert calls == []


def test_mcp_tools_call_missing_required_argument():
    mw, calls = _args_middleware()
    response = mw.mcp_tools_call(_wire("mcp_args_tool", {"label": "y"}))
    assert response["isError"] is True
    assert "Invalid arguments" in response["content"][0]["text"]
    assert calls == []


def test_mcp_tools_call_handler_type_error_is_execution_error():
    @contract(policy="block")
    def mcp_broken_tool(value):
        require(lambda: value > 0, description="value must be positive")

    def broken_handler(value):
        return value["missing"]

    mw = MCPContractMiddleware()
    mw.register_handler("mcp_broken_tool", broken_handler)
    response = mw.mcp_tools_call(_wire("mcp_broken_tool", {"value": 1}))
    assert response["isError"] is True
    text = response["content"][0]["text"]
    assert "Tool execution error" in text
    assert "Invalid arguments" not in text


def test_mcp_tools_call_non_dict_params():
    mw, _ = _args_middleware()
    response = mw.mcp_tools_call({"method": "tools/call", "params": ["x"]})
    assert response["isError"] is True


def test_dispatch_none_arguments_means_no_arguments():
    mw = MCPContractMiddleware()
    mw.register_handler("mcp_none_args_tool", lambda: "ok")
    assert mw.dispatch("mcp_none_args_tool", None) == "ok"
    with pytest.raises(TypeError, match="must be an object"):
        mw.dispatch("mcp_none_args_tool", [1])


# ---------------------------------------------------------------------------
# strict mode
# ---------------------------------------------------------------------------

def test_strict_false_passes_unregistered_tool_through():
    mw = MCPContractMiddleware()
    assert mw.strict is False
    mw.register_handler("mcp_unregistered_default", lambda x: x + 1)
    assert mw.dispatch("mcp_unregistered_default", {"x": 1}) == 2
    response = mw.mcp_tools_call(_wire("mcp_unregistered_default", {"x": 1}))
    assert response["isError"] is False


def test_strict_true_denies_unregistered_tool_and_logs(tmp_path):
    from gatekeep import get_event_logger

    mw = MCPContractMiddleware(strict=True)
    calls = []
    mw.register_handler("mcp_unregistered_strict", lambda x: calls.append(x) or x)

    with pytest.raises(ContractViolationError) as exc_info:
        mw.dispatch("mcp_unregistered_strict", {"x": 1})
    assert exc_info.value.rule_type == "strict"

    response = mw.mcp_tools_call(_wire("mcp_unregistered_strict", {"x": 1}))
    assert response["isError"] is True
    assert "no contract registered" in response["content"][0]["text"]
    assert response["_contract_violation"]["tool"] == "mcp_unregistered_strict"
    assert calls == []

    events = get_event_logger().read_events()
    blocked = [e for e in events if e["tool"] == "mcp_unregistered_strict"]
    assert len(blocked) == 2
    assert all(e["event"] == "blocked" for e in blocked)


def test_strict_true_still_enforces_registered_contracts():
    @contract(policy="block")
    def mcp_strict_registered(value):
        require(lambda: value > 0, description="value must be positive")

    mw = MCPContractMiddleware(strict=True)
    mw.register_handler("mcp_strict_registered", lambda value: value * 2)
    assert mw.dispatch("mcp_strict_registered", {"value": 3}) == 6
    with pytest.raises(ContractViolationError):
        mw.dispatch("mcp_strict_registered", {"value": -1})


# ---------------------------------------------------------------------------
# Double execution hint
# ---------------------------------------------------------------------------

def test_contract_returning_value_warns_about_double_execution():
    @contract(policy="block")
    def mcp_body_returns_value(x):
        require(lambda: x > 0)
        return x * 100

    mw = MCPContractMiddleware()
    mw.register_handler("mcp_body_returns_value", lambda x: x)
    with pytest.warns(UserWarning, match="policy-only"):
        assert mw.dispatch("mcp_body_returns_value", {"x": 2}) == 2


def test_policy_only_contract_does_not_warn():
    import warnings

    @contract(policy="block")
    def mcp_policy_only_stub(x):
        require(lambda: x > 0)

    mw = MCPContractMiddleware()
    mw.register_handler("mcp_policy_only_stub", lambda x: x)
    with warnings.catch_warnings():
        warnings.simplefilter("error", UserWarning)
        assert mw.dispatch("mcp_policy_only_stub", {"x": 2}) == 2
