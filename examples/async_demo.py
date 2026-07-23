"""
gatekeep v2.1 — async approval queue demo

Shows the full async flow:
  1. Configure ask-human with mode="async" + CLIChannel + ApprovalServer
  2. Agent calls a tool → gets PendingApprovalError (does NOT block)
  3. Agent continues doing other work while waiting
  4. A second thread (simulating an external approver) resolves the request
  5. Agent calls e.wait() → gets "approved" → calls e.execute() → runs the tool
  6. Full audit trail printed at the end

Run:
    python examples/async_demo.py
"""
import os
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from gatekeep import always_check, configure_logger, contract
from gatekeep.approval import ApprovalQueue, ApprovalServer
from gatekeep.approval.channels import CLIChannel
from gatekeep.policies import configure_ask_human, reset_ask_human_config

DEMO_LOG = "/tmp/gatekeep_async_demo/events.jsonl"
os.makedirs(os.path.dirname(DEMO_LOG), exist_ok=True)
open(DEMO_LOG, "w").close()
configure_logger(log_path=DEMO_LOG)

RESET  = "\033[0m"
BOLD   = "\033[1m"
GREEN  = "\033[32m"
YELLOW = "\033[33m"
CYAN   = "\033[36m"
DIM    = "\033[2m"
RED    = "\033[31m"
MAGENTA = "\033[35m"


def section(title: str) -> None:
    print(f"\n{BOLD}{CYAN}{'─' * 68}{RESET}", flush=True)
    print(f"{BOLD}{CYAN}  {title}{RESET}", flush=True)
    print(f"{BOLD}{CYAN}{'─' * 68}{RESET}", flush=True)


def agent(msg: str) -> None:
    print(f"\n{BOLD}[AGENT]{RESET}  {msg}", flush=True)


def system(msg: str) -> None:
    print(f"{MAGENTA}[SYSTEM]{RESET} {msg}", flush=True)


def approver(msg: str) -> None:
    print(f"{GREEN}[APPROVER]{RESET} {msg}", flush=True)


def run_demo() -> None:
    # ── Setup ────────────────────────────────────────────────────────────────
    reset_ask_human_config()
    queue = ApprovalQueue()

    server_port = 18766
    server = ApprovalServer(queue, host="localhost", port=server_port)
    server.start()

    configure_ask_human(
        mode="async",
        queue=queue,
        channels=[CLIChannel()],
        server_base_url=server.base_url(),
    )

    section("gatekeep v2.1  —  async approval demo")
    print(f"""
{DIM}Async mode: the agent receives PendingApprovalError immediately and can
continue other work.  Approval arrives via queue.resolve() — or via the
HTTP server at {server.base_url()} — without blocking the agent.

Event log → {DEMO_LOG}{RESET}
""", flush=True)

    # ── Contract definition ──────────────────────────────────────────────────
    @contract(policy="ask-human")
    def send_report(to: str, subject: str):
        always_check("human approval required before sending any report")
        return f"report sent to {to}"

    # ── Step 1: Agent calls the tool — gets PendingApprovalError ────────────
    section("Step 1: Agent calls send_report → gets PendingApprovalError")
    agent('call send_report(to="cto@company.com", subject="Q4 numbers")')
    time.sleep(0.3)

    pending_error = None
    from gatekeep.approval.queue import PendingApprovalError
    try:
        send_report(to="cto@company.com", subject="Q4 numbers")
    except PendingApprovalError as e:
        pending_error = e
        system(f"PendingApprovalError raised — request id: {e.request_id}")
        system("Agent is NOT blocked. Continuing with other work…")

    # ── Step 2: Agent does other work ────────────────────────────────────────
    section("Step 2: Agent continues with other work (non-blocking)")
    for task in ["Fetching latest metrics…", "Generating PDF…", "Checking integrations…"]:
        agent(task)
        time.sleep(0.3)

    # ── Step 3: Approver resolves the request (simulated in a thread) ────────
    section("Step 3: Approver reviews and approves (via queue / HTTP)")
    system(f"Pending requests: {[r.request_id for r in queue.get_pending()]}")
    system("Simulating human approver (resolving in 0.5s)…")

    def _simulate_approval():
        time.sleep(0.5)
        queue.resolve(
            pending_error.request_id,
            "approved",
            resolver="cfo@company.com",
            channel="slack",
            notes="Looks good — send it",
        )
        approver(f"Approved request {pending_error.request_id}")

    approval_thread = threading.Thread(target=_simulate_approval, daemon=True)
    approval_thread.start()

    # ── Step 4: Agent waits for decision ────────────────────────────────────
    section("Step 4: Agent waits for decision (up to 10s)")
    agent("e.wait(timeout=10)  — blocking until resolved…")
    decision = pending_error.wait(timeout=10.0)
    system(f"Decision received: {BOLD}{decision}{RESET}")

    # ── Step 5: Execute the approved call ────────────────────────────────────
    section("Step 5: Agent executes the approved call")
    if decision == "approved":
        result = pending_error.execute()
        print(f"{GREEN}[OK]{RESET}     {result}", flush=True)
    else:
        print(f"{RED}[DENIED]{RESET} request was denied", flush=True)

    approval_thread.join(timeout=2.0)

    # ── Audit trail ──────────────────────────────────────────────────────────
    section("Audit trail  —  event log")
    from gatekeep import get_event_logger
    events = get_event_logger().read_events()
    print(f"\n  {len(events)} events in {DEMO_LOG}\n", flush=True)
    for ev in events:
        ts = ev["timestamp"][11:19]  # HH:MM:SS
        etype = ev["event"]
        tool = ev["tool"]
        color = GREEN if etype == "allowed" else (
            YELLOW if etype == "pending" else (
            GREEN if etype == "approved" else RED
        ))
        extra = ""
        if ev.get("approver"):
            extra = f"  approver={ev['approver']}  channel={ev.get('channel')}"
        print(f"  {ts}  {color}{etype:<10}{RESET}  {tool}{extra}", flush=True)

    print()
    server.stop()


if __name__ == "__main__":
    run_demo()
