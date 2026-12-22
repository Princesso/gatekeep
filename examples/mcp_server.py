"""
Toy MCP server with three fake tools and contracts attached.

Tools:
  - shell_execute(command)    — fake shell; contracts block dangerous commands
  - write_file(path, content) — fake file writer; contracts enforce sandbox dir
  - send_email(to, subject, body) — fake emailer; contracts require human approval

Run standalone:
    python examples/mcp_server.py
"""
import json
import os
import sys

# Add project root so we can import gatekeep without installing
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from gatekeep import always_check, contract, forbid, require
from gatekeep.mcp import MCPContractMiddleware

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
SANDBOX_DIR = "/tmp/gatekeep_sandbox"
SHELL_DENYLIST = {"rm", "sudo", "chmod", "chown", "dd", "mkfs", "shutdown", "reboot", "kill"}


# ---------------------------------------------------------------------------
# Contract definitions
# ---------------------------------------------------------------------------

@contract(policy="block")
def shell_execute(command: str):
    """Forbid shell commands whose first token is on the denylist."""
    first_token = command.strip().split()[0] if command.strip() else ""
    forbid(
        lambda: first_token in SHELL_DENYLIST,
        description=f"command '{first_token}' is on the shell denylist",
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
        description=f"recipient '{to}' is not a @company.com address — blocked",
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
    return f"[simulated] email sent to {to} — subject: '{subject}'"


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
