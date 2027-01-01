"""
gatekeep CLI: approval queue management and log observability.

Show the installed version:
    python -m gatekeep --version

Approval queue (requires a running ApprovalServer):
    python -m gatekeep pending  [--server http://localhost:8080]
    python -m gatekeep approve  <request_id>  [--server ...] [--approver alice]
    python -m gatekeep deny     <request_id>  [--server ...] [--approver alice]

Log observability (reads the local JSON Lines event log):
    python -m gatekeep log     [--path PATH] [--n 100] [--tool TOOL] [--event TYPE]
    python -m gatekeep stats   [--path PATH]
    python -m gatekeep report  [--path PATH] [--output report.html]
"""
from __future__ import annotations

import argparse
import os
import json
import sys
import urllib.error
import urllib.request

from gatekeep import __version__


# ── HTTP helpers (approval queue commands) ────────────────────────────────────

def _auth_headers() -> dict:
    """Send the approval token when GATEKEEP_APPROVAL_TOKEN is set."""
    token = os.environ.get("GATEKEEP_APPROVAL_TOKEN")
    return {"Authorization": f"Bearer {token}"} if token else {}


def _get(url: str) -> dict:
    req = urllib.request.Request(url, headers=_auth_headers())
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


def _post(url: str, body: dict) -> dict:
    data = json.dumps(body).encode()
    headers = {"Content-Type": "application/json", **_auth_headers()}
    req = urllib.request.Request(
        url, data=data,
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


# ── approval queue commands ───────────────────────────────────────────────────

def cmd_pending(args: argparse.Namespace) -> int:
    try:
        data = _get(f"{args.server}/pending")
    except urllib.error.URLError as e:
        print(f"Cannot reach server at {args.server}: {e}", file=sys.stderr)
        return 1

    pending = data.get("pending", [])
    if not pending:
        print("No pending approvals.")
        return 0

    for p in pending:
        print(f"  {p['request_id']}  {p['tool_name']}  ({p['created_at']})")
        print(f"    Rule  : {p['rule_type']}")
        print(f"    Check : {p['rule_desc']}")
        print()
    return 0


def cmd_resolve(args: argparse.Namespace, decision: str) -> int:
    url = f"{args.server}/{decision}/{args.request_id}"
    body: dict = {}
    if args.approver:
        body["approver"] = args.approver
    if args.notes:
        body["notes"] = args.notes

    try:
        data = _post(url, body)
        print(f"Request {args.request_id}: {data.get('decision', 'ok')}")
        return 0
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            msg = json.loads(raw).get("error", str(e))
        except Exception:
            msg = str(e)
        print(f"Error: {msg}", file=sys.stderr)
        return 1
    except urllib.error.URLError as e:
        print(f"Cannot reach server at {args.server}: {e}", file=sys.stderr)
        return 1


# ── observability commands ────────────────────────────────────────────────────

def cmd_log(args: argparse.Namespace) -> int:
    from gatekeep.viewer import load_events, render_table
    events = load_events(args.path)
    if not events:
        print(f"No events found at {args.path or '~/.gatekeep/events.jsonl'}")
        return 0
    print(render_table(
        events,
        n=args.n,
        tool_filter=args.tool,
        event_filter=args.event,
    ))
    return 0


def cmd_stats(args: argparse.Namespace) -> int:
    from gatekeep.viewer import load_events, compute_stats, render_stats_cli
    events = load_events(args.path)
    if not events:
        print(f"No events found at {args.path or '~/.gatekeep/events.jsonl'}")
        return 0
    stats = compute_stats(events)
    print(render_stats_cli(stats))
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    from gatekeep.viewer import load_events, compute_stats, render_html
    events = load_events(args.path)
    if not events:
        print(f"No events found at {args.path or '~/.gatekeep/events.jsonl'}")
        return 1
    stats = compute_stats(events)
    html  = render_html(events, stats)

    output = args.output or "gatekeep_report.html"
    with open(output, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"Report written to {output}  ({len(events)} events)")
    return 0


# ── CLI wiring ────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(
        prog="gatekeep",
        description="gatekeep CLI: approval queue and log observability.",
    )

    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")

    sub = parser.add_subparsers(dest="command", required=True)

    # ── approval queue ────────────────────────────────────────────────────────
    _server_flag = dict(
        default="http://localhost:8080",
        help="ApprovalServer base URL (default: http://localhost:8080)",
    )

    p_pending = sub.add_parser("pending", help="List pending approvals")
    p_pending.add_argument("--server", **_server_flag)

    for action in ("approve", "deny"):
        p = sub.add_parser(action, help=f"{action.capitalize()} a pending request")
        p.add_argument("request_id", help="Request ID (e.g. req_abc123)")
        p.add_argument("--server", **_server_flag)
        p.add_argument("--approver", default=None, help="Your name / identifier")
        p.add_argument("--notes", default=None, help="Optional notes")

    # ── observability ─────────────────────────────────────────────────────────
    _path_flag = dict(default=None, help="Path to events.jsonl (default: ~/.gatekeep/events.jsonl)")

    p_log = sub.add_parser("log", help="Show recent events as a table")
    p_log.add_argument("--path", **_path_flag)
    p_log.add_argument("--n", type=int, default=50, metavar="N", help="Max rows (default: 50)")
    p_log.add_argument("--tool", default=None, help="Filter by tool name")
    p_log.add_argument("--event", default=None, metavar="TYPE",
                       help="Filter by event type (allowed/blocked/approved/denied/pending/monitored)")

    p_stats = sub.add_parser("stats", help="Show aggregate stats from the event log")
    p_stats.add_argument("--path", **_path_flag)

    p_report = sub.add_parser("report", help="Generate a single-file HTML report")
    p_report.add_argument("--path", **_path_flag)
    p_report.add_argument("--output", default=None, metavar="FILE",
                          help="Output file path (default: gatekeep_report.html)")

    args = parser.parse_args()

    if args.command == "pending":
        sys.exit(cmd_pending(args))
    elif args.command == "approve":
        sys.exit(cmd_resolve(args, "approve"))
    elif args.command == "deny":
        sys.exit(cmd_resolve(args, "deny"))
    elif args.command == "log":
        sys.exit(cmd_log(args))
    elif args.command == "stats":
        sys.exit(cmd_stats(args))
    elif args.command == "report":
        sys.exit(cmd_report(args))


if __name__ == "__main__":
    main()
