"""
Toy MCP server with three fake tools and contracts attached.

Tools:
  - shell_execute(command)   : fake shell; contracts allow only listed commands
  - write_file(path, content): fake file writer; contracts enforce sandbox dir
  - send_email(to, subject, body): fake emailer; contracts require human approval

Run standalone:
    python examples/mcp_server.py
"""
import json
import os
import shlex
import sys

# Add project root so we can import gatekeep without installing
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from gatekeep import always_check, contract, require
from gatekeep.mcp import MCPContractMiddleware

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
SANDBOX_DIR = "/tmp/gatekeep_sandbox"
# Allowlist of programs the agent may run. Anything not listed is blocked.
SHELL_ALLOWLIST = {"ls", "cat", "head", "tail", "wc", "pwd", "echo", "grep"}
# Characters that let a shell chain, redirect or substitute commands.
SHELL_METACHARACTERS = set(";&|<>(){}$" + chr(96) + "\\\n\r")


# ---------------------------------------------------------------------------
# Contract definitions
#
# These functions are policy-only stubs: they contain only rules and return
# None. The middleware runs the contract function first and then the tool
# handler, so real work belongs in the handler, not in the contract body.
# ---------------------------------------------------------------------------

def is_allowed_shell_command(command: str) -> bool:
    """
    Return True only for a single simple command whose program is allowlisted.

    Denylists on shell strings are easy to bypass: checking
    command.split()[0] against {"rm", ...} still lets through "/bin/rm",
    "RM" on case-insensitive systems, "env rm", "ls; rm" and
    "sh -c 'rm ...'". An allowlist rejects everything that is not
    explicitly permitted.
    """
    if not isinstance(command, str) or not command.strip():
        return False
    if any(ch in SHELL_METACHARACTERS for ch in command):
        return False
    try:
        tokens = shlex.split(command)
    except ValueError:
        return False
    if not tokens:
        return False
    program = tokens[0]
    # Reject paths such as /bin/ls or ./ls so only the bare program name counts.
    if "/" in program:
        return False
    return program in SHELL_ALLOWLIST


@contract(policy="block")
def shell_execute(command: str):
    """Allow only simple commands whose program is on the allowlist."""
    require(
        lambda: is_allowed_shell_command(command),
        description=f"command {command!r} is not a single allowlisted command",
    )


@contract(policy="block")
def write_file(path: str, content: str):
    """Require that the target path is inside the sandbox directory."""
    def _inside_sandbox() -> bool:
        target = os.path.realpath(path)
        sandbox = os.path.realpath(SANDBOX_DIR)
        return target == sandbox or target.startswith(sandbox + os.sep)

    require(
        _inside_sandbox,
        description=f"path must be inside sandbox '{SANDBOX_DIR}', got '{path}'",
    )


@contract(policy="block")
def send_email_domain_check(to: str, subject: str, body: str):
    """Hard block: only @company.com recipients are permitted at all."""
    require(
        lambda: to.endswith("@company.com"),
        description=f"recipient '{to}' is not a @company.com address, blocked",
    )


@contract(policy="ask-human")
def send_email(to: str, subject: str, body: str):
    """Require human approval before any email is sent (even to valid addresses)."""
    always_check("all outbound email requires explicit human approval")


# ---------------------------------------------------------------------------
# Actual tool handlers (fake implementations)
# ---------------------------------------------------------------------------

def _handle_shell_execute(command: str) -> str:
    # Fake: just echo back what would have run
    return f"[simulated] $ {command}\n(no real subprocess was spawned)"


def _handle_write_file(path: str, content: str) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w") as f:
        f.write(content)
    return f"wrote {len(content)} bytes to {path}"


def _handle_send_email(to: str, subject: str, body: str) -> str:
    return f"[simulated] email sent to {to}, subject: '{subject}'"


# ---------------------------------------------------------------------------
# Wire up middleware
# ---------------------------------------------------------------------------

def build_middleware() -> MCPContractMiddleware:
    mw = MCPContractMiddleware()
    mw.register_handler("shell_execute", _handle_shell_execute)
    mw.register_handler("write_file", _handle_write_file)
    mw.register_handler("send_email", _handle_send_email)
    mw.register_handler("send_email_domain_check", _handle_send_email)
    return mw


# ---------------------------------------------------------------------------
# Minimal stdio MCP server loop (for interactive testing)
# ---------------------------------------------------------------------------

def run_server():
    mw = build_middleware()
    print("MCP toy server ready. Send JSON-RPC style requests, one per line.", flush=True)
    print('Example: {"method":"tools/call","params":{"name":"shell_execute","arguments":{"command":"ls -la"}}}', flush=True)
    print()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except json.JSONDecodeError as e:
            print(json.dumps({"error": f"invalid JSON: {e}"}))
            continue
        response = mw.mcp_tools_call(request)
        print(json.dumps(response))
        sys.stdout.flush()


if __name__ == "__main__":
    run_server()
