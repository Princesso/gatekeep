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

The middleware is a self-contained adapter: it does not depend on any
specific MCP server library; wire it into whatever MCP framework you use.

Contract functions and double execution
---------------------------------------
For a tool with a registered contract, the middleware calls the contract
function first and then the handler.  The contract function body therefore
runs on every call that passes its checks.  Write MCP contract functions as
policy-only stubs that contain just the require(), forbid() and
always_check() rules, and keep the real work in the handler.  If the
contract body does real work, that work happens twice: once in the contract
and once in the handler.  When a contract function returns a value other
than None, the middleware emits a UserWarning as a hint that the contract
may be doing real work.

Strict mode
-----------
By default a tool with no registered contract passes through to its handler
unchecked.  Pass strict=True to deny calls to tools that have no contract.
"""
from __future__ import annotations

import inspect
import warnings
from typing import Any, Callable, Dict, List, Optional

from gatekeep.core import ContractViolationError, get_contract
from gatekeep.events import get_event_logger


def _error(text: str) -> dict:
    return {"content": [{"type": "text", "text": text}], "isError": True}


class _ArgumentBindingError(TypeError):
    """Tool arguments did not match the callable signature."""


def _bind_arguments(func: Callable, arguments: dict) -> None:
    """Raise _ArgumentBindingError if arguments cannot bind to func."""
    try:
        signature = inspect.signature(func)
    except (TypeError, ValueError):
        return
    try:
        signature.bind(**arguments)
    except TypeError as exc:
        raise _ArgumentBindingError(str(exc)) from None


class MCPContractMiddleware:
    """
    Intercepts tool calls, runs contract checks, then calls the real handler.

    Contract functions are looked up from the global gatekeep registry
    (populated by @contract decorators).  You can also supply handlers here
    that have no registered contract: they pass through unchecked unless
    strict=True.

    Parameters
    ----------
    strict:
        When True, a call to a tool with no registered contract is denied
        with ContractViolationError (dispatch) or an isError response
        (mcp_tools_call) and logged as a blocked event.  Default False.
    """

    def __init__(self, strict: bool = False):
        self.strict = strict
        self._handlers: Dict[str, Callable] = {}

    def register_handler(self, tool_name: str, handler: Callable) -> None:
        """Register the actual tool implementation for a given tool name."""
        self._handlers[tool_name] = handler

    def dispatch(self, tool_name: str, arguments: Optional[dict]) -> Any:
        """
        1. Check if a contract is registered for tool_name.
        2. Run it with the provided arguments (may raise ContractViolationError).
        3. If checks pass, invoke the registered handler.

        arguments may be None, which is treated as no arguments.

        The contract function body runs before the handler.  Keep contract
        functions policy-only so real work is not done twice.

        Raises:
            ContractViolationError: if a contract rule fails and policy=block or denied,
                or if strict=True and no contract is registered for tool_name.
            TypeError: if arguments is not a dict, or does not match the
                contract or handler signature.
            KeyError: if no handler is registered for tool_name.
        """
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            raise TypeError(
                f"arguments for tool '{tool_name}' must be an object, "
                f"got {type(arguments).__name__}"
            )

        contract_wrapper = get_contract(tool_name)
        if contract_wrapper is None and self.strict:
            description = f"no contract registered for tool '{tool_name}' (strict mode)"
            get_event_logger().log(
                "blocked",
                tool_name,
                dict(arguments),
                rule_type="strict",
                rule_desc=description,
            )
            raise ContractViolationError(
                rule_type="strict",
                description=description,
                tool_name=tool_name,
                call_args=dict(arguments),
            )

        if contract_wrapper is not None:
            _bind_arguments(contract_wrapper.func, arguments)
            contract_result = contract_wrapper.check(**arguments)
            if contract_result is not None:
                warnings.warn(
                    f"The MCP contract for tool '{tool_name}' returned a value. "
                    "MCP contract functions should be policy-only stubs, because the "
                    "middleware runs the contract body and then the handler.",
                    UserWarning,
                    stacklevel=2,
                )

        handler = self._handlers.get(tool_name)
        if handler is None:
            raise KeyError(f"No handler registered for tool '{tool_name}'")

        _bind_arguments(handler, arguments)
        return handler(**arguments)

    def list_tools(self) -> List[str]:
        return list(self._handlers.keys())

    def mcp_tools_call(self, request: dict) -> dict:
        """
        Minimal adapter for the MCP wire protocol.

        Expects: {"method": "tools/call", "params": {"name": "...", "arguments": {...}}}
        Returns:  {"content": [...], "isError": false}  or  {"isError": true, "content": [...]}

        Malformed requests, including "arguments": null, non-object arguments,
        unexpected argument names and missing required arguments, return an
        isError response instead of raising.
        """
        if not isinstance(request, dict):
            return _error("Invalid request: expected an object")
        params = request.get("params")
        if params is None:
            params = {}
        if not isinstance(params, dict):
            return _error("Invalid params: expected an object")
        tool_name = params.get("name", "")
        arguments = params.get("arguments")
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            return _error(
                f"Invalid arguments for tool '{tool_name}': expected an object, "
                f"got {type(arguments).__name__}"
            )

        try:
            result = self.dispatch(tool_name, arguments)
            return {
                "content": [{"type": "text", "text": str(result)}],
                "isError": False,
            }
        except ContractViolationError as e:
            response = _error(f"Contract violation: {e}")
            response["_contract_violation"] = {
                "rule_type": e.rule_type,
                "description": e.description,
                "tool": e.tool_name,
            }
            return response
        except KeyError as e:
            return _error(str(e))
        except _ArgumentBindingError as e:
            return _error(f"Invalid arguments for tool '{tool_name}': {e}")
        except TypeError as e:
            return _error(f"Tool execution error for tool '{tool_name}': {e}")
