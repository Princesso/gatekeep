"""
v2.4 observability: log viewer, aggregate stats, HTML report.

All data comes from the JSON Lines event log: no separate state.

Public API
----------
    load_events(log_path=None)     -> List[dict]
    compute_stats(events)          -> EventStats
    render_table(events, ...)      -> str   (ANSI CLI table)
    render_stats_cli(stats)        -> str   (ANSI CLI summary)
    render_html(events, stats)     -> str   (self-contained HTML)
"""
from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

_DEFAULT_LOG = os.path.expanduser("~/.gatekeep/events.jsonl")

# ── event-type colours (ANSI) ────────────────────────────────────────────────

_COLOUR = {
    "allowed":   "\033[32m",   # green
    "blocked":   "\033[31m",   # red
    "denied":    "\033[91m",   # bright red
    "approved":  "\033[92m",   # bright green
    "pending":   "\033[33m",   # yellow
    "monitored": "\033[36m",   # cyan
}
_RESET = "\033[0m"
_BOLD  = "\033[1m"
_DIM   = "\033[2m"


def _c(text: str, code: str, tty: bool) -> str:
    return f"{code}{text}{_RESET}" if tty else text


# ── data loading ──────────────────────────────────────────────────────────────

def load_events(log_path: Optional[str] = None) -> List[dict]:
    """Read all events from the JSON Lines log. Returns [] if file missing."""
    path = log_path or _DEFAULT_LOG
    if not os.path.exists(path):
        return []
    events: List[dict] = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    events.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
    return events


# ── stats computation ─────────────────────────────────────────────────────────

@dataclass
class ToolStats:
    tool: str
    counts: Dict[str, int] = field(default_factory=dict)

    @property
    def total(self) -> int:
        return sum(self.counts.values())

    def get(self, event_type: str) -> int:
        return self.counts.get(event_type, 0)

    @property
    def blocked_total(self) -> int:
        return self.get("blocked") + self.get("denied")

    @property
    def block_rate(self) -> float:
        return self.blocked_total / self.total if self.total else 0.0


@dataclass
class EventStats:
    total: int
    event_counts: Dict[str, int]
    per_tool: Dict[str, ToolStats]
    top_rules: List[Tuple[str, str, int]]    # (rule_desc, rule_type, count)
    approval_times: List[float]              # seconds pending→resolved
    time_range: Tuple[Optional[str], Optional[str]]


def compute_stats(events: List[dict]) -> EventStats:
    """Derive all statistics from a flat list of event dicts."""
    if not events:
        return EventStats(
            total=0,
            event_counts={},
            per_tool={},
            top_rules=[],
            approval_times=[],
            time_range=(None, None),
        )

    # ── per-event-type counts ────────────────────────────────────────────────
    event_counts: Dict[str, int] = {}
    for ev in events:
        t = ev.get("event", "unknown")
        event_counts[t] = event_counts.get(t, 0) + 1

    # ── per-tool counts ──────────────────────────────────────────────────────
    per_tool: Dict[str, ToolStats] = {}
    for ev in events:
        tool = ev.get("tool", "unknown")
        if tool not in per_tool:
            per_tool[tool] = ToolStats(tool=tool)
        t = ev.get("event", "unknown")
        per_tool[tool].counts[t] = per_tool[tool].counts.get(t, 0) + 1

    # ── top triggered rules ──────────────────────────────────────────────────
    rule_counts: Dict[Tuple[str, str], int] = {}
    for ev in events:
        desc = ev.get("rule_desc")
        rtype = ev.get("rule_type", "")
        if desc:
            key = (desc, rtype)
            rule_counts[key] = rule_counts.get(key, 0) + 1
    top_rules = sorted(
        [(desc, rtype, cnt) for (desc, rtype), cnt in rule_counts.items()],
        key=lambda x: x[2],
        reverse=True,
    )

    # ── approval response times ───────────────────────────────────────────────
    # Match pending events with their resolved counterpart (FIFO per tool+args key)
    pending_queue: Dict[str, List[datetime]] = {}
    approval_times: List[float] = []
    for ev in events:
        etype = ev.get("event", "")
        tool  = ev.get("tool", "")
        ts_str = ev.get("timestamp", "")
        key = _event_key(ev)
        if etype == "pending":
            pending_queue.setdefault(key, []).append(_parse_ts(ts_str))
        elif etype in ("approved", "denied") and key in pending_queue and pending_queue[key]:
            pending_ts = pending_queue[key].pop(0)
            resolved_ts = _parse_ts(ts_str)
            if pending_ts and resolved_ts and resolved_ts > pending_ts:
                approval_times.append((resolved_ts - pending_ts).total_seconds())

    # ── time range ───────────────────────────────────────────────────────────
    timestamps = [ev.get("timestamp") for ev in events if ev.get("timestamp")]
    time_range = (timestamps[0], timestamps[-1]) if timestamps else (None, None)

    return EventStats(
        total=len(events),
        event_counts=event_counts,
        per_tool=per_tool,
        top_rules=top_rules,
        approval_times=approval_times,
        time_range=time_range,
    )


def _event_key(ev: dict) -> str:
    """Stable string key for matching pending→resolved pairs."""
    tool = ev.get("tool", "")
    args = ev.get("call_args") or {}
    try:
        args_str = json.dumps(args, sort_keys=True)
    except (TypeError, ValueError):
        args_str = str(args)
    rule_desc = ev.get("rule_desc", "")
    return f"{tool}|{rule_desc}|{args_str}"


def _parse_ts(ts: str) -> Optional[datetime]:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts)
    except ValueError:
        return None


# ── CLI: event log table ──────────────────────────────────────────────────────

def render_table(
    events: List[dict],
    n: int = 50,
    tool_filter: Optional[str] = None,
    event_filter: Optional[str] = None,
    tty: Optional[bool] = None,
) -> str:
    """Return a formatted ANSI table of the most recent N events."""
    if tty is None:
        tty = sys.stdout.isatty()

    filtered = events
    if tool_filter:
        filtered = [e for e in filtered if e.get("tool") == tool_filter]
    if event_filter:
        filtered = [e for e in filtered if e.get("event") == event_filter]

    shown = filtered[-n:] if len(filtered) > n else filtered
    if not shown:
        return "No events."

    lines: List[str] = []
    header = f"{'TIME':<8}  {'EVENT':<10}  {'TOOL':<24}  {'RULE':<36}  {'APPROVER'}"
    if tty:
        lines.append(f"{_BOLD}{header}{_RESET}")
        lines.append(_DIM + "─" * len(header) + _RESET)
    else:
        lines.append(header)
        lines.append("─" * len(header))

    for ev in shown:
        ts    = (ev.get("timestamp") or "")
        hhmm  = ts[11:19] if len(ts) >= 19 else ts[:8]
        etype = ev.get("event", "?")
        tool  = _trunc(ev.get("tool", ""), 24)
        rule  = _trunc(ev.get("rule_desc") or ev.get("reason") or "", 36)
        appr  = ev.get("approver") or ""

        colour = _COLOUR.get(etype, "")
        etype_col = _c(f"{etype:<10}", colour, tty)
        lines.append(f"{hhmm:<8}  {etype_col}  {tool:<24}  {rule:<36}  {appr}")

    total = len(filtered)
    if total > n:
        lines.append(f"\n{_DIM if tty else ''}  … showing last {n} of {total} events{_RESET if tty else ''}")

    return "\n".join(lines)


# ── CLI: stats summary ────────────────────────────────────────────────────────

def render_stats_cli(stats: EventStats, tty: Optional[bool] = None) -> str:
    """Return a formatted ANSI stats summary."""
    if tty is None:
        tty = sys.stdout.isatty()

    if stats.total == 0:
        return "No events in log."

    lines: List[str] = []

    def header(title: str) -> None:
        lines.append("")
        if tty:
            lines.append(f"{_BOLD}{'─' * 60}{_RESET}")
            lines.append(f"{_BOLD}  {title}{_RESET}")
            lines.append(f"{_BOLD}{'─' * 60}{_RESET}")
        else:
            lines.append("─" * 60)
            lines.append(f"  {title}")
            lines.append("─" * 60)

    # ── summary ──────────────────────────────────────────────────────────────
    header("Summary")
    first = stats.time_range[0] or "-"
    last  = stats.time_range[1] or "-"
    lines.append(f"  Total events : {stats.total}")
    lines.append(f"  Time range   : {first[:19]}  →  {last[:19]}")

    total_blocked = sum(
        ts.blocked_total for ts in stats.per_tool.values()
    )
    overall_block_rate = total_blocked / stats.total if stats.total else 0.0
    lines.append(f"  Block rate   : {overall_block_rate:.1%}  ({total_blocked} blocked/denied of {stats.total})")

    if stats.approval_times:
        avg = sum(stats.approval_times) / len(stats.approval_times)
        mn  = min(stats.approval_times)
        mx  = max(stats.approval_times)
        lines.append(f"  Approval time: avg {avg:.1f}s  min {mn:.1f}s  max {mx:.1f}s  (n={len(stats.approval_times)})")

    counts_str = "  ".join(
        f"{_c(k, _COLOUR.get(k, ''), tty)}={v}"
        for k, v in sorted(stats.event_counts.items())
    )
    lines.append(f"  Events       : {counts_str}")

    # ── per-tool breakdown ───────────────────────────────────────────────────
    header("Per-tool breakdown")
    col = f"  {'TOOL':<26}  {'CALLS':>5}  {'BLOCKED':>7}  {'BLOCK%':>7}  {'APPROVED':>8}  TYPES"
    lines.append(col)
    for ts in sorted(stats.per_tool.values(), key=lambda x: x.total, reverse=True):
        rate_str = f"{ts.block_rate:.0%}"
        rate_col = _c(rate_str, _COLOUR["blocked"] if ts.block_rate > 0 else "", tty)
        type_parts = [
            f"{_c(k, _COLOUR.get(k, ''), tty)}:{v}"
            for k, v in sorted(ts.counts.items())
            if k not in ("blocked", "denied")
        ]
        lines.append(
            f"  {_trunc(ts.tool, 26):<26}  {ts.total:>5}  {ts.blocked_total:>7}  "
            f"{rate_col:>7}  {ts.get('approved'):>8}  {'  '.join(type_parts)}"
        )

    # ── top rules ────────────────────────────────────────────────────────────
    if stats.top_rules:
        header("Most-triggered rules")
        lines.append(f"  {'COUNT':>5}  {'TYPE':<12}  RULE")
        for desc, rtype, cnt in stats.top_rules[:10]:
            lines.append(f"  {cnt:>5}  {rtype:<12}  {_trunc(desc, 60)}")

    lines.append("")
    return "\n".join(lines)


# ── HTML report ───────────────────────────────────────────────────────────────

def render_html(events: List[dict], stats: EventStats) -> str:
    """Return a self-contained single-file HTML report (no external deps)."""
    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    first = (stats.time_range[0] or "")[:19]
    last  = (stats.time_range[1] or "")[:19]

    total_blocked = sum(ts.blocked_total for ts in stats.per_tool.values())
    overall_rate = f"{total_blocked / stats.total:.1%}" if stats.total else "-"

    if stats.approval_times:
        avg_t = f"{sum(stats.approval_times) / len(stats.approval_times):.1f}s"
    else:
        avg_t = "-"

    # ── summary cards ────────────────────────────────────────────────────────
    cards_html = _summary_cards(stats, total_blocked, overall_rate, avg_t)

    # ── per-tool table ───────────────────────────────────────────────────────
    tool_rows = ""
    for ts in sorted(stats.per_tool.values(), key=lambda x: x.total, reverse=True):
        pct = ts.block_rate
        bar_width = int(pct * 80)
        bar_colour = "#ef4444" if pct > 0.5 else ("#f59e0b" if pct > 0.1 else "#22c55e")
        bar = (
            f'<div style="background:{bar_colour};width:{bar_width}px;'
            f'height:10px;border-radius:3px;display:inline-block"></div>'
        )
        tool_rows += (
            f"<tr>"
            f"<td class='mono'>{_he(ts.tool)}</td>"
            f"<td>{ts.total}</td>"
            f"<td class='cnt blocked'>{ts.get('blocked')}</td>"
            f"<td class='cnt denied'>{ts.get('denied')}</td>"
            f"<td class='cnt approved'>{ts.get('approved')}</td>"
            f"<td class='cnt allowed'>{ts.get('allowed')}</td>"
            f"<td class='cnt monitored'>{ts.get('monitored')}</td>"
            f"<td class='cnt pending'>{ts.get('pending')}</td>"
            f"<td>{bar} {pct:.0%}</td>"
            f"</tr>\n"
        )

    # ── top rules table ──────────────────────────────────────────────────────
    rule_rows = ""
    for desc, rtype, cnt in stats.top_rules[:15]:
        rule_rows += (
            f"<tr>"
            f"<td>{cnt}</td>"
            f"<td><span class='badge {_he(rtype)}'>{_he(rtype)}</span></td>"
            f"<td class='mono'>{_he(desc)}</td>"
            f"</tr>\n"
        )
    if not rule_rows:
        rule_rows = "<tr><td colspan='3' style='color:#6b7280'>No rule violations recorded</td></tr>"

    # ── approval times section ───────────────────────────────────────────────
    appr_section = ""
    if stats.approval_times:
        times_sorted = sorted(stats.approval_times)
        mn = times_sorted[0]
        mx = times_sorted[-1]
        median = times_sorted[len(times_sorted) // 2]
        appr_section = f"""
        <section>
          <h2>Approval Response Times</h2>
          <div class="card-row">
            {_mini_card("Avg", f"{sum(stats.approval_times)/len(stats.approval_times):.1f}s")}
            {_mini_card("Median", f"{median:.1f}s")}
            {_mini_card("Min", f"{mn:.1f}s")}
            {_mini_card("Max", f"{mx:.1f}s")}
            {_mini_card("Samples", str(len(stats.approval_times)))}
          </div>
        </section>
        """

    # ── full event log ────────────────────────────────────────────────────────
    event_rows = ""
    for ev in reversed(events):
        ts    = (ev.get("timestamp") or "")[:19]
        etype = ev.get("event", "")
        tool  = ev.get("tool", "")
        rule  = ev.get("rule_desc") or ev.get("reason") or ""
        appr  = ev.get("approver") or ""
        chan  = ev.get("channel") or ""
        args_raw = ev.get("call_args") or {}
        try:
            args_str = json.dumps(args_raw)
        except (TypeError, ValueError):
            args_str = str(args_raw)
        if len(args_str) > 120:
            args_str = args_str[:120] + "…"
        event_rows += (
            f"<tr class='ev-row' data-event='{_he(etype)}' data-tool='{_he(tool)}'>"
            f"<td class='mono ts'>{_he(ts)}</td>"
            f"<td><span class='badge {_he(etype)}'>{_he(etype)}</span></td>"
            f"<td class='mono'>{_he(tool)}</td>"
            f"<td class='mono dim'>{_he(rule)}</td>"
            f"<td class='mono dim'>{_he(args_str)}</td>"
            f"<td class='dim'>{_he(appr)}</td>"
            f"<td class='dim'>{_he(chan)}</td>"
            f"</tr>\n"
        )

    event_type_options = "".join(
        f"<option value='{_he(k)}'>{_he(k)}</option>"
        for k in sorted(stats.event_counts)
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>gatekeep: Event Log Report</title>
<style>
  :root {{
    --bg: #0f172a; --bg2: #1e293b; --bg3: #334155;
    --text: #e2e8f0; --dim: #94a3b8; --border: #334155;
    --allowed:   #22c55e; --blocked: #ef4444; --denied: #f97316;
    --approved:  #34d399; --pending: #fbbf24; --monitored: #38bdf8;
    --font: 'SF Mono', 'Fira Code', 'Cascadia Code', monospace;
  }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{ background: var(--bg); color: var(--text); font-family: var(--font);
          font-size: 13px; line-height: 1.6; padding: 24px; }}
  h1 {{ font-size: 1.4rem; color: #f1f5f9; margin-bottom: 4px; }}
  h2 {{ font-size: 1rem; color: #cbd5e1; margin: 28px 0 12px; letter-spacing:.04em; text-transform:uppercase; }}
  .meta {{ color: var(--dim); font-size: 11px; margin-bottom: 24px; }}
  section {{ margin-bottom: 32px; }}
  .card-row {{ display: flex; gap: 12px; flex-wrap: wrap; margin-bottom: 8px; }}
  .card {{ background: var(--bg2); border: 1px solid var(--border);
           border-radius: 8px; padding: 16px 20px; min-width: 140px; }}
  .card .label {{ color: var(--dim); font-size: 10px; text-transform: uppercase;
                  letter-spacing: .08em; margin-bottom: 4px; }}
  .card .value {{ font-size: 1.6rem; font-weight: 700; color: #f1f5f9; }}
  .card .value.bad  {{ color: var(--blocked); }}
  .card .value.warn {{ color: var(--pending); }}
  table {{ width: 100%; border-collapse: collapse; background: var(--bg2);
           border-radius: 8px; overflow: hidden; }}
  th {{ background: var(--bg3); color: var(--dim); text-transform: uppercase;
        font-size: 10px; letter-spacing: .06em; padding: 8px 12px; text-align: left; }}
  td {{ padding: 6px 12px; border-bottom: 1px solid var(--border); vertical-align: middle; }}
  tr:last-child td {{ border-bottom: none; }}
  tr:hover td {{ background: #ffffff08; }}
  .mono {{ font-family: var(--font); }}
  .dim  {{ color: var(--dim); }}
  .ts   {{ color: var(--dim); font-size: 11px; white-space: nowrap; }}
  .cnt  {{ text-align: right; color: var(--dim); }}
  .cnt.blocked  {{ color: var(--blocked); }}
  .cnt.denied   {{ color: var(--denied); }}
  .cnt.approved {{ color: var(--approved); }}
  .cnt.allowed  {{ color: var(--allowed); }}
  .cnt.monitored {{ color: var(--monitored); }}
  .cnt.pending  {{ color: var(--pending); }}
  .badge {{ display: inline-block; padding: 2px 8px; border-radius: 4px;
            font-size: 11px; font-weight: 600; }}
  .badge.allowed   {{ background:#166534; color:var(--allowed); }}
  .badge.blocked   {{ background:#7f1d1d; color:var(--blocked); }}
  .badge.denied    {{ background:#7c2d12; color:var(--denied); }}
  .badge.approved  {{ background:#064e3b; color:var(--approved); }}
  .badge.pending   {{ background:#78350f; color:var(--pending); }}
  .badge.monitored {{ background:#0c4a6e; color:var(--monitored); }}
  .badge.always_check {{ background:#4c1d95; color:#c4b5fd; }}
  .badge.require      {{ background:#1e3a5f; color:#93c5fd; }}
  .badge.forbid       {{ background:#3b0764; color:#e879f9; }}
  .filter-bar {{ display:flex; gap:8px; margin-bottom:10px; flex-wrap:wrap; }}
  .filter-bar input, .filter-bar select {{
    background: var(--bg2); border: 1px solid var(--border);
    color: var(--text); padding: 6px 10px; border-radius: 4px;
    font-family: var(--font); font-size: 12px; outline: none;
  }}
  .filter-bar input:focus, .filter-bar select:focus {{ border-color: #60a5fa; }}
  #event-count {{ color: var(--dim); font-size: 11px; align-self:center; }}
</style>
</head>
<body>
<h1>gatekeep: Event Log Report</h1>
<div class="meta">Generated {generated_at} &nbsp;·&nbsp; {stats.total} events
  &nbsp;·&nbsp; {_he(first)} → {_he(last)}</div>

<section>
  <h2>Summary</h2>
  {cards_html}
</section>

<section>
  <h2>Per-tool breakdown</h2>
  <table>
    <thead><tr>
      <th>Tool</th><th>Calls</th>
      <th>Blocked</th><th>Denied</th><th>Approved</th>
      <th>Allowed</th><th>Monitored</th><th>Pending</th>
      <th>Block rate</th>
    </tr></thead>
    <tbody>{tool_rows}</tbody>
  </table>
</section>

<section>
  <h2>Most-triggered rules</h2>
  <table>
    <thead><tr><th>Count</th><th>Type</th><th>Rule</th></tr></thead>
    <tbody>{rule_rows}</tbody>
  </table>
</section>

{appr_section}

<section>
  <h2>Event log</h2>
  <div class="filter-bar">
    <input id="search" placeholder="Search tool / rule / args…" style="width:260px">
    <select id="evt-filter">
      <option value="">All event types</option>
      {event_type_options}
    </select>
    <span id="event-count"></span>
  </div>
  <table>
    <thead><tr>
      <th>Timestamp</th><th>Event</th><th>Tool</th>
      <th>Rule</th><th>Args</th><th>Approver</th><th>Channel</th>
    </tr></thead>
    <tbody id="log-body">{event_rows}</tbody>
  </table>
</section>

<script>
(function() {{
  var rows = Array.from(document.querySelectorAll('.ev-row'));
  var search = document.getElementById('search');
  var evtFilter = document.getElementById('evt-filter');
  var count = document.getElementById('event-count');

  function update() {{
    var q = search.value.toLowerCase();
    var ef = evtFilter.value;
    var shown = 0;
    rows.forEach(function(r) {{
      var text = r.textContent.toLowerCase();
      var evType = r.dataset.event;
      var visible = (!q || text.includes(q)) && (!ef || evType === ef);
      r.style.display = visible ? '' : 'none';
      if (visible) shown++;
    }});
    count.textContent = shown + ' of ' + rows.length + ' events';
  }}

  search.addEventListener('input', update);
  evtFilter.addEventListener('change', update);
  update();
}})();
</script>
</body>
</html>"""


# ── HTML helpers ──────────────────────────────────────────────────────────────

def _he(s: str) -> str:
    """HTML-escape a string."""
    return (
        str(s)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&#x27;")
    )


def _mini_card(label: str, value: str) -> str:
    return (
        f'<div class="card">'
        f'<div class="label">{_he(label)}</div>'
        f'<div class="value">{_he(value)}</div>'
        f'</div>'
    )


def _summary_cards(
    stats: EventStats,
    total_blocked: int,
    overall_rate: str,
    avg_t: str,
) -> str:
    rate_class = "bad" if stats.total and total_blocked / stats.total > 0.1 else ""
    return (
        f'<div class="card-row">'
        f'{_mini_card("Total events", str(stats.total))}'
        f'{_mini_card("Unique tools", str(len(stats.per_tool)))}'
        f'<div class="card"><div class="label">Block rate</div>'
        f'<div class="value {rate_class}">{_he(overall_rate)}</div></div>'
        f'{_mini_card("Avg approval time", avg_t)}'
        f'{_mini_card("Async samples", str(len(stats.approval_times)))}'
        f'</div>'
    )


# ── misc ──────────────────────────────────────────────────────────────────────

def _trunc(s: str, n: int) -> str:
    return s if len(s) <= n else s[:n - 1] + "…"
