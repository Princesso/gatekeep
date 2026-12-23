# gatekeep

[![CI](https://github.com/Princesso/gatekeep/actions/workflows/ci.yml/badge.svg)](https://github.com/Princesso/gatekeep/actions/workflows/ci.yml)
[![Python versions](https://img.shields.io/badge/python-3.9%20%7C%203.10%20%7C%203.11%20%7C%203.12%20%7C%203.13-blue)](https://github.com/Princesso/gatekeep)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![PRs welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](CONTRIBUTING.md)

**Attach enforceable rules to agent tool calls, evaluated *before* the tool executes.**

`gatekeep` is a small Python library with zero runtime dependencies. You write rules in plain Python, attach them to tool functions with a decorator, and gatekeep checks every call before the underlying tool runs. A failing rule can block the call, route it to a human for approval, or just log it.

![gatekeep terminal demo](assets/demo.gif)

## Why gatekeep

Agent observability tools work *after the fact*: replay logs, inspect traces, audit what the agent did. By the time you see a problem, the damage is done: the file was deleted, the email was sent, the API was hit.

`gatekeep` moves the check *before execution*. Think `assert()`, but for live agent tool calls instead of static code.

## Features

- **Declarative contracts**: `@contract` plus `require()`, `forbid()` and `always_check()` rules written as plain Python callables.
- **Three policies**: `block`, `ask-human` (interactive or async) and `monitor`.
- **Async human approval**: queue calls for review, notify reviewers through the CLI or Slack, and resolve decisions in process, over HTTP or with the CLI.
- **Approval server hardening**: decisions require `POST`, with an optional shared token for servers reachable beyond localhost.
- **MCP middleware**: enforce contracts on Model Context Protocol tool calls.
- **Observability**: a JSON Lines event log with `log`, `stats` and `report` CLI commands and a self-contained HTML report.
- **No runtime dependencies**: only the Python standard library, on Python 3.9 and newer.

## Installation

The distribution is named `gatekeep-contracts`, because the name `gatekeep` on PyPI belongs to an unrelated package. The import name stays `gatekeep`.

Install from PyPI:

```bash
pip install gatekeep-contracts
```

To install a specific release from GitHub instead:

```bash
pip install "gatekeep-contracts @ git+https://github.com/Princesso/gatekeep.git@v0.4.1"
```

Or clone the repository and install it in editable mode:

```bash
git clone https://github.com/Princesso/gatekeep.git
cd gatekeep
pip install -e .
```


## Quick start

```python
from gatekeep import contract, require, forbid, always_check

@contract(policy="ask-human")
def send_email(to, body):
    require(lambda: to.endswith("@company.com"))
    always_check("human approval required for all outbound email")
```

When an agent calls `send_email("attacker@evil.com", "secret data")`:

```
[BLOCKED] send_email(to='attacker@evil.com', body='secret data')
  Rule   : require
  Check  : lambda: to.endswith("@company.com")
  Args   : {'to': 'attacker@evil.com', 'body': 'secret data'}
  Decision: blocked by policy
```

The function body never runs. The event is logged.

## How it works

```
Agent calls tool
      │
      ▼
 ┌────────────────────────────────────┐
 │  gatekeep interceptor              │
 │                                    │
 │  1. match contract for tool name   │
 │  2. run require() / forbid() rules │
 │  3. apply policy:                  │
 │       block     → raise error      │
 │       ask-human → prompt & wait    │
 │       monitor   → log, allow       │
 │  4. (if allowed) execute tool      │
 │  5. emit event to JSON Lines log   │
 └────────────────────────────────────┘
      │
      ▼
 Tool executes (or doesn't)
```

- **`require(fn)`**: the rule fails if `fn()` is falsy.
- **`forbid(fn)`**: the rule fails if `fn()` is truthy.
- **`always_check(description)`**: unconditionally triggers the configured policy. Use this as the readable way to say "always ask a human before this runs." Equivalent to `forbid(lambda: True)` but far more legible.
- Rules are plain Python callables: no DSL, no parser, no magic syntax.
- Stack as many rules as you like; they evaluate in order and short-circuit on first failure.

## Policies

| Policy | Behavior |
|--------|----------|
| `block` | Raise `ContractViolationError`, do not execute the tool. |
| `ask-human` | Prompt for `y/n` (sync) or queue for external review (async); proceed only if approved. |
| `monitor` | Log the violation and allow execution anyway (audit mode). |

```python
@contract(policy="block")
def write_file(path, content):
    require(lambda: path.startswith("/tmp/sandbox"))

@contract(policy="ask-human")
def send_email(to, subject, body):
    require(lambda: to.endswith("@company.com"))
    always_check("human approval required for all outbound email")

@contract(policy="monitor")
def read_file(path):
    forbid(lambda: "/secrets/" in path)
```

## Ask-human: sync mode

By default, `ask-human` prompts interactively at the terminal. It is safe to use in non-interactive environments: it does **not** block forever.

**Behavior when stdin is not a terminal:**

```
[ASK-HUMAN] send_email(to='alice@company.com', ...)
  Rule   : always_check
  Check  : human approval required for all outbound email
  Decision: deny (stdin is not a TTY, reason: non_tty_stdin)
```

The denial is recorded in the event log with an explicit `reason` field:

```json
{"event": "denied", "tool": "send_email", ..., "reason": "non_tty_stdin"}
{"event": "denied", "tool": "send_email", ..., "reason": "approval_timeout"}
```

**Configure the behavior:**

```python
from gatekeep.policies import configure_ask_human

# 10-second timeout; approve automatically on timeout (e.g. in staging)
configure_ask_human(timeout=10, timeout_decision="approve", non_tty_decision="deny")

# Disable timeout entirely (interactive sessions only)
configure_ask_human(timeout=None)
```

| Setting | Default | Options |
|---------|---------|---------|
| `timeout` | `30.0` seconds | Any float, or `None` to disable |
| `timeout_decision` | `"deny"` | `"deny"` or `"approve"` |
| `non_tty_decision` | `"deny"` | `"deny"` or `"approve"` |

## Ask-human: async mode

In production agent systems the agent shouldn't block at a terminal prompt. Async mode queues the call for external review, raises `PendingApprovalError` immediately, and lets the agent continue doing other work. When a human approves or denies, the agent wakes up and executes (or skips) the call.

```python
from gatekeep import contract, always_check
from gatekeep.approval import ApprovalQueue, ApprovalServer
from gatekeep.approval.channels import CLIChannel, SlackWebhookChannel
from gatekeep.policies import configure_ask_human

# 1. Set up the queue and notification channels
queue = ApprovalQueue()
server = ApprovalServer(queue, host="localhost", port=8080)
server.start()

configure_ask_human(
    mode="async",
    queue=queue,
    channels=[
        CLIChannel(),
        SlackWebhookChannel(
            webhook_url="https://hooks.slack.com/services/...",
            server_base_url=server.base_url(),
        ),
    ],
    server_base_url=server.base_url(),
)

# 2. Define a tool as usual
@contract(policy="ask-human")
def send_report(to, subject):
    always_check("human approval required before sending any report")
    return f"report sent to {to}"

# 3. Agent calls the tool and gets PendingApprovalError immediately (does NOT block)
from gatekeep.approval import PendingApprovalError

pending = None
try:
    send_report(to="cto@company.com", subject="Q4 numbers")
except PendingApprovalError as e:
    pending = e
    print(f"Request queued: {e.request_id}")

# 4. Agent does other work while waiting...
fetch_metrics()
generate_pdf()

# 5. When ready, wait for the human decision (blocks until resolved or timeout)
decision = pending.wait(timeout=300)   # "approved", "denied", or None (timeout)

# 6. Execute the approved call
if decision == "approved":
    result = pending.execute()
```

### PendingApprovalError API

| Method | Returns | Description |
|--------|---------|-------------|
| `e.request_id` | `str` | Unique ID for this pending request |
| `e.request` | `ApprovalRequest` | Full metadata (tool, args, status, timestamps) |
| `e.wait(timeout=None)` | `str \| None` | Block until resolved; returns `"approved"`, `"denied"`, or `None` on timeout |
| `e.execute()` | `Any` | Re-run the original call with contract checks bypassed; only valid after `"approved"`, and only once. A second call raises `ApprovalAlreadyExecutedError` |
| `e.is_resolved()` | `bool` | Non-blocking check whether a decision has arrived |

### Resolving requests

**Via queue (in-process):**
```python
queue.resolve(
    request_id,
    "approved",              # or "denied"
    resolver="cfo@company.com",
    channel="slack",
    notes="Looks good, send it",
)
```

**Via HTTP server:**
```bash
# Approve
curl -X POST "http://localhost:8080/approve/req_abc123?approver=alice"

# Deny
curl -X POST "http://localhost:8080/deny/req_abc123?approver=alice"

# List all pending
curl http://localhost:8080/pending

# Check one request
curl http://localhost:8080/status/req_abc123
```

If the server requires a token, add `-H "Authorization: Bearer $GATEKEEP_APPROVAL_TOKEN"` to each request.

**Via CLI:**
```bash
python -m gatekeep pending --server http://localhost:8080
python -m gatekeep approve req_abc123 --server http://localhost:8080 --approver alice
python -m gatekeep deny   req_abc123 --server http://localhost:8080 --approver alice
```

### Notification channels

When a request is queued, gatekeep notifies all configured channels. Channel failures are caught and logged to stderr; they never prevent the `PendingApprovalError` from being raised.

**CLIChannel** prints to stderr immediately:
```
════════════════════════════════════════════
  [APPROVAL PENDING]  send_report
════════════════════════════════════════════
  Tool      : send_report
  Check     : human approval required before sending any report
  Request ID: req_abc123def456

  Approve:  curl -X POST "http://localhost:8080/approve/req_abc123def456?approver=you"
  Deny:     curl -X POST "http://localhost:8080/deny/req_abc123def456?approver=you"
════════════════════════════════════════════
```

**SlackWebhookChannel** posts a rich message to Slack with clickable approve/deny links:
```python
from gatekeep.approval.channels import SlackWebhookChannel

channel = SlackWebhookChannel(
    webhook_url="https://hooks.slack.com/services/T.../B.../...",
    server_base_url="http://your-host:8080",   # optional: for clickable links in Slack
)
```

Setup: create a Slack app, enable Incoming Webhooks, add a webhook to your channel, then copy the URL.

The links open a confirmation page. The decision is only recorded when the reviewer presses the Approve or Deny button on that page.

### ApprovalServer

`ApprovalServer` runs a lightweight HTTP server in a daemon thread. It has no external dependencies and uses stdlib `http.server`.

```python
server = ApprovalServer(queue, host="localhost", port=8080)
server.start()
# ...
server.stop()

# Or use as a context manager:
with ApprovalServer(queue, port=8080) as server:
    configure_ask_human(mode="async", queue=queue, server_base_url=server.base_url())
    # ...
```

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/pending` | GET | List all pending requests as JSON |
| `/approve/{id}` | GET | Show a confirmation page (does not approve) |
| `/approve/{id}` | POST | Approve a request (`approver` and `notes` in the query string or a JSON body) |
| `/deny/{id}` | GET | Show a confirmation page (does not deny) |
| `/deny/{id}` | POST | Deny a request (`approver` and `notes` in the query string or a JSON body) |
| `/status/{id}` | GET | Get full request metadata as JSON |

**Securing the server.** Decisions are only accepted through `POST`, so link unfurling, prefetching or a stray click on a `GET` link cannot approve or deny a request. The server binds to `localhost` by default. If you expose it beyond localhost, require a token:

```bash
export GATEKEEP_APPROVAL_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
```

```python
server = ApprovalServer(queue, auth_token="...")   # or read GATEKEEP_APPROVAL_TOKEN from the environment
```

When a token is set, every request must send it as an `Authorization: Bearer <token>` header or a `?token=<token>` query parameter. The `python -m gatekeep` approval commands send the token from `GATEKEEP_APPROVAL_TOKEN` automatically. If the server starts on a non-loopback address without a token, it emits a `UserWarning`.

The server also checks the `Host` header of every request and rejects unknown host names with `403`, which blocks DNS rebinding attacks from a browser on the same machine. A server bound to a loopback address accepts `localhost`, `127.0.0.1` and `[::1]`. If reviewers reach the server through another name, such as a tunnel or reverse proxy host name, pass it in `allowed_hosts`:

```python
server = ApprovalServer(
    queue,
    host="0.0.0.0",
    auth_token="...",
    allowed_hosts=["approvals.example.com"],
)
```

The `approver` name recorded with a decision is taken from the request and is self-asserted: anyone who can reach the server can claim any name. Put the server behind an authenticating reverse proxy if decisions must be tied to a verified identity. See [SECURITY.md](SECURITY.md) for more.

### Persistent approval store

To survive process restarts and keep a durable record of all approvals:

```python
from gatekeep.approval import ApprovalQueue, LocalApprovalStore

store = LocalApprovalStore("~/.gatekeep/approvals.jsonl")
queue = ApprovalQueue(store=store)
```

Every status change (submit, approve, deny) is written atomically to the store file. Note: the in-process `threading.Event` is not persisted, so if the process restarts, pending requests lose their event and cannot be woken. This is a known limitation.

### Run the async demo

```bash
python examples/async_demo.py
```

Shows the full async flow: setup, agent calls tool, `PendingApprovalError`, agent does other work, background thread approves, `wait()`, `execute()`, audit trail.

## Running in non-interactive environments

See [Ask-human: sync mode](#ask-human-sync-mode) above for timeout and non-TTY options, or use [async mode](#ask-human-async-mode) for production agent deployments where you want external approval workflows.

## Observability

gatekeep ships a built-in log viewer so you can inspect, summarise, and report on the event log without reading raw JSONL.

### CLI table view

```bash
# Show the 50 most-recent events (default)
python -m gatekeep log

# Show the last 200 events for one tool
python -m gatekeep log --n 200 --tool send_email

# Show only blocked events
python -m gatekeep log --event blocked

# Use a non-default log file
python -m gatekeep log --path /var/log/myapp/contracts.jsonl
```

Sample output:
```
TIME      EVENT       TOOL                      RULE                                  APPROVER
────────────────────────────────────────────────────────────────────────────────────────────────
10:00:00  allowed     shell_execute
10:00:01  blocked     shell_execute             command 'sudo reboot' is not a single allowlisted command
10:00:03  approved    send_email                human approval required               alice@corp
10:00:04  pending     send_report               needs review before sending
```

### Aggregate stats

```bash
python -m gatekeep stats
python -m gatekeep stats --path /var/log/myapp/contracts.jsonl
```

Reports:
- **Summary**: total events, time range, overall block rate, approval response time (avg/min/max)
- **Per-tool breakdown**: calls, blocked+denied count, block%, approved count, event-type breakdown
- **Most-triggered rules**: top 10 rule descriptions by frequency

### HTML report

```bash
python -m gatekeep report
python -m gatekeep report --output my_report.html
```

Generates a single self-contained HTML file (no CDN, no external dependencies, safe to open as `file://`). Contains:
- Summary cards: total events, unique tools, block rate, avg approval time
- Per-tool breakdown table with a colour-coded block-rate bar
- Most-triggered rules table
- Approval response time stats (if async approvals exist)
- Full searchable/filterable event log table

### Python API

The viewer can also be used directly from Python:

```python
from gatekeep.viewer import load_events, compute_stats, render_stats_cli, render_html

events = load_events()          # reads ~/.gatekeep/events.jsonl by default
stats  = compute_stats(events)

print(render_stats_cli(stats))  # ANSI table to stdout

# Write an HTML report
with open("report.html", "w") as f:
    f.write(render_html(events, stats))
```

`EventStats` fields:

| Field | Type | Description |
|-------|------|-------------|
| `total` | `int` | Total event count |
| `event_counts` | `Dict[str, int]` | Counts by event type |
| `per_tool` | `Dict[str, ToolStats]` | Per-tool aggregate (see below) |
| `top_rules` | `List[Tuple[str, str, int]]` | `(rule_desc, rule_type, count)` sorted by count |
| `approval_times` | `List[float]` | Seconds from `pending` to `approved`/`denied` (matched pairs) |
| `time_range` | `Tuple[str, str]` | ISO timestamps of first and last event |

`ToolStats` fields:

| Field | Type | Description |
|-------|------|-------------|
| `tool` | `str` | Tool name |
| `total` | `int` | Total events for this tool |
| `blocked_total` | `int` | `blocked` + `denied` count |
| `block_rate` | `float` | `blocked_total / total` |
| `get(event_type)` | `int` | Count for any specific event type |

## MCP integration

`gatekeep` ships a middleware adapter for MCP (Model Context Protocol) tool calls. Define contracts for tool names; the middleware enforces them on every `tools/call` before the handler runs.

```python
import shlex

from gatekeep import contract, require
from gatekeep.mcp import MCPContractMiddleware

# Allowlist of programs the agent may run. Anything not listed is blocked.
ALLOWED_PROGRAMS = {"ls", "cat", "head", "tail", "wc", "pwd", "echo", "grep"}
# Characters that let a shell chain, redirect or substitute commands.
SHELL_METACHARACTERS = set(";&|<>(){}$" + chr(96) + "\\\n\r")


def is_allowed_command(command):
    """Return True only for a single simple command whose program is allowlisted."""
    if not isinstance(command, str) or not command.strip():
        return False
    if any(ch in SHELL_METACHARACTERS for ch in command):
        return False
    try:
        tokens = shlex.split(command)
    except ValueError:
        return False
    # Reject paths such as /bin/ls or ./ls so only the bare program name counts.
    return bool(tokens) and "/" not in tokens[0] and tokens[0] in ALLOWED_PROGRAMS


@contract(policy="block")
def shell_execute(command):
    require(
        lambda: is_allowed_command(command),
        description=f"command {command!r} is not a single allowlisted command",
    )

# Wire up the middleware
mw = MCPContractMiddleware()
mw.register_handler("shell_execute", real_shell_handler)

# In your MCP tools/call handler:
result = mw.dispatch(tool_name, arguments)
```

> **Warning: avoid simple denylists on shell strings.** A check such as `command.split()[0] in DENY` is trivially bypassed. It lets through `/bin/rm` (a path to the program), `RM` (on case-insensitive file systems), `env rm` (the program run through another program), `ls; rm` (a second command chained with a shell operator) and `sh -c 'rm ...'` (a command passed to a shell). Prefer an allowlist that permits only known-safe commands, as above.

**Contract functions should only check rules.** The middleware runs the contract function and then the tool handler. If the contract body does real work, that work happens twice. Keep MCP contract functions as policy-only stubs that contain rules and return `None`, and put the real work in the handler. The middleware emits a `UserWarning` when a contract function returns a value other than `None`.

**Malformed requests.** `mcp_tools_call` treats `"arguments": null` as an empty object, and returns an `isError` response for arguments that are not an object or that do not match the tool signature, instead of raising.

**Strict mode.** By default, a call to a tool that has no registered contract passes through to its handler unchecked. Pass `strict=True` to deny those calls instead:

```python
mw = MCPContractMiddleware(strict=True)
```

In strict mode, `dispatch` raises `ContractViolationError` for an unregistered tool, `mcp_tools_call` returns an `isError` response, and the call is logged as a `blocked` event.

See [`examples/mcp_server.py`](examples/mcp_server.py) for a complete toy server with three tools.

## CLI reference

```
python -m gatekeep pending [--server URL]
python -m gatekeep approve REQUEST_ID [--server URL] [--approver NAME] [--notes TEXT]
python -m gatekeep deny    REQUEST_ID [--server URL] [--approver NAME] [--notes TEXT]
python -m gatekeep log     [--path PATH] [--n N] [--tool TOOL] [--event TYPE]
python -m gatekeep stats   [--path PATH]
python -m gatekeep report  [--path PATH] [--output FILE]
```

| Command | Description |
|---------|-------------|
| `pending` | List pending approvals from a running `ApprovalServer` (default `http://localhost:8080`) |
| `approve` | Approve a pending request |
| `deny` | Deny a pending request |
| `log` | Show recent events as a table (default log: `~/.gatekeep/events.jsonl`) |
| `stats` | Show aggregate stats from the event log |
| `report` | Generate a single-file HTML report (default `gatekeep_report.html`) |

Run `python -m gatekeep <command> --help` for all options. The approval commands read `GATEKEEP_APPROVAL_TOKEN` from the environment when the server requires a token.

## Run the demos

```bash
git clone https://github.com/Princesso/gatekeep.git
cd gatekeep
pip install -e .

# Sync demo: 6 scenarios, scenario 6 asks for live approval
python examples/demo.py

# Async demo: full async approval queue flow
python examples/async_demo.py

# Toy MCP server with three tools
python examples/mcp_server.py
```

## Event log

Every call (allowed, blocked, approved, denied, monitored, pending) appends a JSON Lines record to `~/.gatekeep/events.jsonl`.

**Sync events:**
```jsonl
{"timestamp":"2024-01-01T00:00:00Z","event":"allowed","tool":"shell_execute","call_args":{"command":"ls /tmp"}}
{"timestamp":"2024-01-01T00:00:01Z","event":"blocked","tool":"shell_execute","call_args":{"command":"rm -rf /"},"rule_type":"require","rule_desc":"command 'rm -rf /' is not a single allowlisted command"}
{"timestamp":"2024-01-01T00:00:02Z","event":"denied","tool":"send_email","call_args":{...},"reason":"non_tty_stdin"}
```

**Async events:**
```jsonl
{"timestamp":"2024-01-01T00:00:03Z","event":"pending","tool":"send_report","call_args":{"to":"cto@company.com","subject":"Q4 numbers"},"rule_type":"always_check","rule_desc":"human approval required"}
{"timestamp":"2024-01-01T00:01:15Z","event":"approved","tool":"send_report","call_args":{"to":"cto@company.com","subject":"Q4 numbers"},"approver":"cfo@company.com","channel":"slack","rule_type":"always_check","rule_desc":"human approval required"}
```

Async and rule fields:

| Field | When present | Description |
|-------|-------------|-------------|
| `approver` | approved / denied async events | Who resolved the request |
| `channel` | approved / denied async events | How the resolution arrived (`"slack"`, `"cli"`, `"api"`) |
| `rule_type` | blocked / pending / approved / denied | `"require"`, `"forbid"`, or `"always_check"` |
| `rule_desc` | blocked / pending / approved / denied | Human-readable rule description |
| `reason` | sync denied events | `"non_tty_stdin"` or `"approval_timeout"` |

Customize the log path:

```python
from gatekeep import configure_logger
configure_logger(log_path="/var/log/myapp/contracts.jsonl")
```

## Configuration

gatekeep reads one environment variable:

| Variable | Used by | Description |
|----------|---------|-------------|
| `GATEKEEP_APPROVAL_TOKEN` | `ApprovalServer` and the `python -m gatekeep` approval commands | Optional shared token. When set, every approval request must send it as an `Authorization: Bearer <token>` header or a `?token=<token>` query parameter. Leave it unset for localhost-only servers. See [ApprovalServer](#approvalserver) and [CLI reference](#cli-reference). |

[`.env.example`](.env.example) lists the variable with a short comment and no real secret. Copy it to `.env` or export the variable in your shell.

Two functions configure gatekeep in code:

- `configure_ask_human()` from `gatekeep.policies` sets the ask-human behaviour: `mode` (`"sync"` by default, or `"async"`), `timeout` (30 seconds by default, `None` disables it), `timeout_decision` and `non_tty_decision` (`"deny"` by default), plus `queue`, `channels` and `server_base_url` for async mode. See [Ask-human: sync mode](#ask-human-sync-mode) and [Ask-human: async mode](#ask-human-async-mode).
- `configure_logger()` from `gatekeep` replaces the global event logger: pass `log_path` for a custom JSON Lines file, or `backend` for a custom storage backend. Call it before defining any contracts. See [Event log](#event-log).

## Project structure

```
gatekeep/
├── core.py              # @contract, require(), forbid(), always_check(), registry
├── policies.py          # block / ask-human (sync+async) / monitor implementations
├── events.py            # EventLogger, JSON Lines emission
├── storage.py           # StorageBackend ABC + LocalFileBackend
├── viewer.py            # load_events, compute_stats, render_table, render_html
├── __main__.py          # python -m gatekeep CLI (approval + observability)
├── mcp/
│   └── middleware.py    # MCPContractMiddleware
└── approval/
    ├── queue.py         # ApprovalQueue, PendingApprovalError, ApprovalRequest
    ├── store.py         # LocalApprovalStore (durable approval records)
    ├── server.py        # ApprovalServer (HTTP approve/deny endpoints)
    └── channels/
        ├── base.py      # NotificationChannel ABC
        ├── cli.py       # CLIChannel (stderr)
        └── slack.py     # SlackWebhookChannel (incoming webhook)

examples/
├── mcp_server.py        # Toy MCP server (shell, file, email tools)
├── demo.py              # Scripted sync agent demo
└── async_demo.py        # Async approval queue demo

tests/
├── test_core.py
├── test_events.py
├── test_mcp.py
├── test_approval_queue.py
├── test_approval_server.py
├── test_channels.py
├── test_async_policy.py
└── test_viewer.py
```

## Threat model

`gatekeep` is an application-level guardrail, not a sandbox or an operating system isolation layer. It only checks calls that go through a function decorated with `@contract` or through `MCPContractMiddleware` with a registered contract. Code that calls the underlying tool directly, or that runs outside the Python process, is not checked. Treat contracts as one layer of defence, and combine them with real isolation such as containers, restricted users or OS sandboxes when a tool can cause serious damage.

- **Unregistered tools pass through unchecked.** If an MCP tool has no contract, `MCPContractMiddleware` calls its handler without any checks unless you use `MCPContractMiddleware(strict=True)`.
- **Rules are only as strong as you write them.** A rule that matches strings loosely can be bypassed, as with the denylist described in [MCP integration](#mcp-integration). Prefer allowlists and parse inputs before checking them.
- **Approver names are self-asserted.** The approval server records the `approver` value sent with the request. Anyone who can reach the server can claim any name, unless the server sits behind an authenticating reverse proxy.
- **Protect exposed approval servers.** The server binds to `localhost` by default. If you expose it beyond localhost, set `GATEKEEP_APPROVAL_TOKEN` (or `auth_token`) and list any extra host names in `allowed_hosts`. Host header validation and the bearer token protect the server against DNS rebinding and unauthenticated requests.
- **The event log is an audit aid, not tamper-proof storage.** Anyone who can write to the log file can change it.

## Limitations and planned work

These are deliberate exclusions, not oversights:

- **Multi-agent contract sharing**: single-agent / single-process scope for now.
- **Hosted dashboard**: the CLI log viewer and HTML report (`python -m gatekeep log/stats/report`) are built. A live hosted web dashboard is still out of scope.
- **LangChain / LangGraph adapters**: MCP only for now.
- **TypeScript port**: Python only.
- **Custom rule DSL**: lambdas and named functions only.
- **Cross-process event wakeup**: if a process restarts with pending async approvals, `wait()` cannot be resumed. Resolving via HTTP still writes to the store but the in-process event is lost.

## Python compatibility

Requires Python 3.9 or newer. CI tests Python 3.9, 3.10, 3.11, 3.12 and 3.13. No runtime dependencies.

## Contributing

Contributions are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) for local setup, how to run the tests and lint, and the pull request workflow. Issues labelled [good first issue](https://github.com/Princesso/gatekeep/issues?q=is%3Aissue+is%3Aopen+label%3A%22good+first+issue%22) are a good place to start. Please follow the [Code of Conduct](CODE_OF_CONDUCT.md).

To report a security vulnerability, follow [SECURITY.md](SECURITY.md) instead of opening a public issue.

See [CHANGELOG.md](CHANGELOG.md) for release notes.

See [ROADMAP.md](ROADMAP.md) for planned work over the next 6 to 12 months, [GOVERNANCE.md](GOVERNANCE.md) for how the project is governed, and [MAINTAINERS.md](MAINTAINERS.md) for the current maintainers.

## License

[MIT](LICENSE) (c) Oluebube Princess Egbuna
