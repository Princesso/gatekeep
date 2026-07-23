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
