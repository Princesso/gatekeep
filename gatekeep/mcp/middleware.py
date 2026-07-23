"""
MCP contract middleware.

Wraps an MCP server's tool-call dispatch so that any @contract-registered
function is checked before the underlying tool handler runs.

Usage in an MCP server:

    from gatekeep.mcp import MCPContractMiddleware

    middleware = MCPContractMiddleware()
    middleware.register_handler("shell_execute", my_shell_handler)

    # In your MCP tools/call handler:
    result = middleware.dispatch(tool_name, arguments)

The middleware is a self-contained adapter — it does not depend on any
specific MCP server library; wire it into whatever MCP framework you use.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from gatekeep.core import ContractViolationError, get_contract


class MCPContractMiddleware:
    """
    Intercepts tool calls, runs contract checks, then calls the real handler.

    Contract functions are looked up from the global gatekeep registry
    (populated by @contract decorators).  You can also supply handlers here
    that have no registered contract — they pass through unchecked.
    """

    def __init__(self):
        self._handlers: Dict[str, Callable] = {}

    def register_handler(self, tool_name: str, handler: Callable) -> None:
        """Register the actual tool implementation for a given tool name."""
        self._handlers[tool_name] = handler

    def dispatch(self, tool_name: str, arguments: dict) -> Any:
        """
        1. Check if a contract is registered for tool_name.
        2. Run it with the provided arguments (may raise ContractViolationError).
        3. If checks pass, invoke the registered handler.

        Raises:
            ContractViolationError: if a contract rule fails and policy=block or denied.
            KeyError: if no handler is registered for tool_name.
        """
        contract_wrapper = get_contract(tool_name)
        if contract_wrapper is not None:
            contract_wrapper.check(**arguments)

        handler = self._handlers.get(tool_name)
        if handler is None:
            raise KeyError(f"No handler registered for tool '{tool_name}'")

        return handler(**arguments)

    def list_tools(self) -> List[str]:
        return list(self._handlers.keys())

    def mcp_tools_call(self, request: dict) -> dict:
        """
        Minimal adapter for the MCP wire protocol.

        Expects: {"method": "tools/call", "params": {"name": "...", "arguments": {...}}}
        Returns:  {"content": [...], "isError": false}  or  {"isError": true, "content": [...]}
        """
        params = request.get("params", {})
        tool_name = params.get("name", "")
        arguments = params.get("arguments", {})

        try:
            result = self.dispatch(tool_name, arguments)
            return {
                "content": [{"type": "text", "text": str(result)}],
                "isError": False,
            }
        except ContractViolationError as e:
            return {
                "content": [{"type": "text", "text": f"Contract violation: {e}"}],
                "isError": True,
                "_contract_violation": {
                    "rule_type": e.rule_type,
                    "description": e.description,
                    "tool": e.tool_name,
                },
            }
        except KeyError as e:
            return {
                "content": [{"type": "text", "text": str(e)}],
                "isError": True,
            }
