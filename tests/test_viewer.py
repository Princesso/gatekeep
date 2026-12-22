"""
Tests for gatekeep.viewer: stats computation, CLI rendering, HTML report.
"""
from __future__ import annotations

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from gatekeep.viewer import (
    compute_stats,
    load_events,
    render_html,
    render_stats_cli,
    render_table,
)


# ── fixtures ──────────────────────────────────────────────────────────────────

def _ev(event, tool="my_tool", rule_desc=None, rule_type=None,
        approver=None, channel=None, reason=None, call_args=None,
        timestamp="2024-01-01T00:00:00+00:00"):
    r = {"timestamp": timestamp, "event": event, "tool": tool,
         "call_args": call_args or {}}
    if rule_desc:
        r["rule_desc"] = rule_desc
    if rule_type:
        r["rule_type"] = rule_type
    if approver:
        r["approver"] = approver
    if channel:
        r["channel"] = channel
    if reason:
        r["reason"] = reason
    return r


SAMPLE_EVENTS = [
    _ev("allowed",   tool="shell_execute", timestamp="2024-01-01T10:00:00+00:00"),
    _ev("blocked",   tool="shell_execute", rule_desc="cmd on denylist", rule_type="forbid",
        timestamp="2024-01-01T10:00:01+00:00"),
    _ev("blocked",   tool="shell_execute", rule_desc="cmd on denylist", rule_type="forbid",
        timestamp="2024-01-01T10:00:02+00:00"),
    _ev("approved",  tool="send_email",    rule_desc="always require approval", rule_type="always_check",
        approver="alice", channel="slack",
        timestamp="2024-01-01T10:00:03+00:00"),
    _ev("denied",    tool="send_email",    rule_desc="always require approval", rule_type="always_check",
        approver="bob",   channel="cli",
        timestamp="2024-01-01T10:00:04+00:00"),
    _ev("monitored", tool="read_file",     rule_desc="path contains secrets", rule_type="forbid",
        timestamp="2024-01-01T10:00:05+00:00"),
]


# ── load_events ───────────────────────────────────────────────────────────────

def test_load_events_missing_file(tmp_path):
    result = load_events(str(tmp_path / "nonexistent.jsonl"))
    assert result == []


def test_load_events_reads_jsonl(tmp_path):
    p = tmp_path / "events.jsonl"
    p.write_text('{"event":"allowed","tool":"x","call_args":{}}\n'
                 '{"event":"blocked","tool":"y","call_args":{}}\n')
    events = load_events(str(p))
    assert len(events) == 2
    assert events[0]["event"] == "allowed"
    assert events[1]["tool"] == "y"


def test_load_events_skips_malformed_lines(tmp_path):
    p = tmp_path / "events.jsonl"
    p.write_text('{"event":"allowed","tool":"x","call_args":{}}\n'
                 'NOT VALID JSON\n'
                 '{"event":"blocked","tool":"y","call_args":{}}\n')
    events = load_events(str(p))
    assert len(events) == 2


def test_load_events_skips_blank_lines(tmp_path):
    p = tmp_path / "events.jsonl"
    p.write_text('\n{"event":"allowed","tool":"x","call_args":{}}\n\n')
    events = load_events(str(p))
    assert len(events) == 1


# ── compute_stats: empty ──────────────────────────────────────────────────────

def test_compute_stats_empty():
    stats = compute_stats([])
    assert stats.total == 0
    assert stats.event_counts == {}
    assert stats.per_tool == {}
    assert stats.top_rules == []
    assert stats.approval_times == []
    assert stats.time_range == (None, None)


# ── compute_stats: basic counts ───────────────────────────────────────────────

def test_compute_stats_total():
    stats = compute_stats(SAMPLE_EVENTS)
    assert stats.total == len(SAMPLE_EVENTS)


def test_compute_stats_event_counts():
    stats = compute_stats(SAMPLE_EVENTS)
    assert stats.event_counts["allowed"]   == 1
    assert stats.event_counts["blocked"]   == 2
    assert stats.event_counts["approved"]  == 1
    assert stats.event_counts["denied"]    == 1
    assert stats.event_counts["monitored"] == 1


def test_compute_stats_per_tool_total():
    stats = compute_stats(SAMPLE_EVENTS)
    assert stats.per_tool["shell_execute"].total == 3
    assert stats.per_tool["send_email"].total == 2
    assert stats.per_tool["read_file"].total == 1


def test_compute_stats_per_tool_blocked_total():
    stats = compute_stats(SAMPLE_EVENTS)
    assert stats.per_tool["shell_execute"].blocked_total == 2
    assert stats.per_tool["send_email"].blocked_total == 1  # denied counts
    assert stats.per_tool["read_file"].blocked_total == 0


def test_compute_stats_block_rate():
    stats = compute_stats(SAMPLE_EVENTS)
    assert stats.per_tool["shell_execute"].block_rate == pytest.approx(2 / 3)
    assert stats.per_tool["read_file"].block_rate == 0.0


def test_compute_stats_block_rate_zero_total():
    # no tools with 0 total: just verify ToolStats.block_rate is safe
    from gatekeep.viewer import ToolStats
    ts_empty = ToolStats(tool="x")
    assert ts_empty.block_rate == 0.0


def test_compute_stats_top_rules_sorted_descending():
    stats = compute_stats(SAMPLE_EVENTS)
    counts = [cnt for _, _, cnt in stats.top_rules]
    assert counts == sorted(counts, reverse=True)


def test_compute_stats_top_rules_content():
    stats = compute_stats(SAMPLE_EVENTS)
    descs = [desc for desc, _, _ in stats.top_rules]
    assert "cmd on denylist" in descs
    assert "always require approval" in descs


def test_compute_stats_time_range():
    stats = compute_stats(SAMPLE_EVENTS)
    assert stats.time_range[0] == "2024-01-01T10:00:00+00:00"
    assert stats.time_range[1] == "2024-01-01T10:00:05+00:00"


# ── compute_stats: approval times ─────────────────────────────────────────────

def _async_pair(tool="send_report", rule_desc="needs review",
                call_args=None, delta_seconds=30.0):
    args = call_args or {"x": 1}
    return [
        _ev("pending",  tool=tool, rule_desc=rule_desc, call_args=args,
            timestamp="2024-01-01T12:00:00+00:00"),
        _ev("approved", tool=tool, rule_desc=rule_desc, call_args=args,
            timestamp=f"2024-01-01T12:00:{int(delta_seconds):02d}+00:00"),
    ]


def test_compute_stats_approval_times_matched():
    events = _async_pair(delta_seconds=30)
    stats = compute_stats(events)
    assert len(stats.approval_times) == 1
    assert stats.approval_times[0] == pytest.approx(30.0, abs=1.0)


def test_compute_stats_approval_times_denied_also_counted():
    args = {"x": 1}
    events = [
        _ev("pending", tool="t", rule_desc="r", call_args=args,
            timestamp="2024-01-01T12:00:00+00:00"),
        _ev("denied",  tool="t", rule_desc="r", call_args=args,
            timestamp="2024-01-01T12:00:10+00:00"),
    ]
    stats = compute_stats(events)
    assert len(stats.approval_times) == 1
    assert stats.approval_times[0] == pytest.approx(10.0, abs=1.0)


def test_compute_stats_no_approval_times_without_pending():
    # approved without preceding pending (e.g. sync approved): no time recorded
    stats = compute_stats(SAMPLE_EVENTS)
    assert stats.approval_times == []


def test_compute_stats_multiple_pending_pairs():
    args1, args2 = {"a": 1}, {"b": 2}
    events = [
        _ev("pending",  tool="t", rule_desc="r", call_args=args1,
            timestamp="2024-01-01T12:00:00+00:00"),
        _ev("pending",  tool="t", rule_desc="r", call_args=args2,
            timestamp="2024-01-01T12:00:05+00:00"),
        _ev("approved", tool="t", rule_desc="r", call_args=args1,
            timestamp="2024-01-01T12:00:20+00:00"),
        _ev("approved", tool="t", rule_desc="r", call_args=args2,
            timestamp="2024-01-01T12:00:40+00:00"),
    ]
    stats = compute_stats(events)
    assert len(stats.approval_times) == 2


# ── render_table ──────────────────────────────────────────────────────────────

def test_render_table_empty():
    result = render_table([], tty=False)
    assert result == "No events."


def test_render_table_contains_event_type():
    result = render_table(SAMPLE_EVENTS, tty=False)
    assert "blocked" in result
    assert "allowed" in result


def test_render_table_contains_tool_name():
    result = render_table(SAMPLE_EVENTS, tty=False)
    assert "shell_execute" in result


def test_render_table_n_limit():
    events = [_ev("allowed", tool=f"t{i}") for i in range(100)]
    result = render_table(events, n=10, tty=False)
    assert "t99" in result  # last event shown
    assert "t0" not in result  # first event not shown (showing last 10)
    assert "of 100" in result


def test_render_table_tool_filter():
    result = render_table(SAMPLE_EVENTS, tool_filter="read_file", tty=False)
    assert "read_file" in result
    assert "shell_execute" not in result


def test_render_table_event_filter():
    result = render_table(SAMPLE_EVENTS, event_filter="monitored", tty=False)
    assert "monitored" in result
    assert "blocked" not in result


def test_render_table_filter_yields_empty():
    result = render_table(SAMPLE_EVENTS, tool_filter="nonexistent_tool", tty=False)
    assert result == "No events."


def test_render_table_tty_false_no_ansi():
    result = render_table(SAMPLE_EVENTS, tty=False)
    assert "\033[" not in result


def test_render_table_tty_true_has_ansi():
    result = render_table(SAMPLE_EVENTS, tty=True)
    assert "\033[" in result


# ── render_stats_cli ──────────────────────────────────────────────────────────

def test_render_stats_cli_empty():
    stats = compute_stats([])
    result = render_stats_cli(stats, tty=False)
    assert "No events" in result


def test_render_stats_cli_contains_summary():
    stats = compute_stats(SAMPLE_EVENTS)
    result = render_stats_cli(stats, tty=False)
    assert "Total events" in result
    assert str(stats.total) in result


def test_render_stats_cli_contains_block_rate():
    stats = compute_stats(SAMPLE_EVENTS)
    result = render_stats_cli(stats, tty=False)
    assert "Block rate" in result
    assert "%" in result


def test_render_stats_cli_per_tool_section():
    stats = compute_stats(SAMPLE_EVENTS)
    result = render_stats_cli(stats, tty=False)
    assert "shell_execute" in result
    assert "send_email" in result


def test_render_stats_cli_top_rules_section():
    stats = compute_stats(SAMPLE_EVENTS)
    result = render_stats_cli(stats, tty=False)
    assert "Most-triggered" in result
    assert "cmd on denylist" in result


def test_render_stats_cli_approval_time_shown():
    events = _async_pair(delta_seconds=45)
    stats = compute_stats(events)
    result = render_stats_cli(stats, tty=False)
    assert "Approval time" in result
    assert "45" in result


def test_render_stats_cli_no_approval_section_when_none():
    stats = compute_stats([_ev("allowed")])
    result = render_stats_cli(stats, tty=False)
    assert "Approval time" not in result


# ── render_html ───────────────────────────────────────────────────────────────

def test_render_html_is_html():
    stats = compute_stats(SAMPLE_EVENTS)
    html = render_html(SAMPLE_EVENTS, stats)
    assert html.startswith("<!DOCTYPE html>")
    assert "<html" in html
    assert "</html>" in html


def test_render_html_contains_tool_names():
    stats = compute_stats(SAMPLE_EVENTS)
    html = render_html(SAMPLE_EVENTS, stats)
    assert "shell_execute" in html
    assert "send_email" in html
    assert "read_file" in html


def test_render_html_contains_event_types():
    stats = compute_stats(SAMPLE_EVENTS)
    html = render_html(SAMPLE_EVENTS, stats)
    for etype in ("allowed", "blocked", "approved", "denied", "monitored"):
        assert etype in html


def test_render_html_contains_summary_cards():
    stats = compute_stats(SAMPLE_EVENTS)
    html = render_html(SAMPLE_EVENTS, stats)
    assert "Total events" in html
    assert "Block rate" in html
    assert "Unique tools" in html


def test_render_html_contains_top_rules():
    stats = compute_stats(SAMPLE_EVENTS)
    html = render_html(SAMPLE_EVENTS, stats)
    assert "Most-triggered rules" in html
    assert "cmd on denylist" in html


def test_render_html_no_external_deps():
    stats = compute_stats(SAMPLE_EVENTS)
    html = render_html(SAMPLE_EVENTS, stats)
    # No CDN links or external script sources
    assert "cdn." not in html.lower()
    assert 'src="http' not in html
    assert 'href="http' not in html


def test_render_html_escapes_special_chars():
    evil_event = _ev("blocked", tool="<script>alert(1)</script>",
                     rule_desc='"><img src=x onerror=alert(1)>')
    stats = compute_stats([evil_event])
    html = render_html([evil_event], stats)
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html


def test_render_html_escapes_tampered_timestamps_in_header():
    payload = "<img src=x onerror=alert(1)>"
    events = [
        _ev("allowed", tool="t", timestamp=payload),
        _ev("allowed", tool="t", timestamp=payload + "-later"),
    ]
    stats = compute_stats(events)
    html = render_html(events, stats)
    header = html.split('<div class="meta">', 1)[1].split("</div>", 1)[0]
    assert "<img" not in header
    # Timestamps are truncated to 19 characters in the header.
    assert header.count("&lt;img src=x onerror=") == 2


def test_render_html_approval_section_present_when_times_exist():
    events = _async_pair(delta_seconds=30)
    stats = compute_stats(events)
    html = render_html(events, stats)
    assert "Approval Response Times" in html


def test_render_html_approval_section_absent_when_no_times():
    stats = compute_stats(SAMPLE_EVENTS)
    html = render_html(SAMPLE_EVENTS, stats)
    assert "Approval Response Times" not in html


def test_render_html_empty_events():
    stats = compute_stats([])
    html = render_html([], stats)
    assert "<!DOCTYPE html>" in html
    assert "0 events" in html


def test_render_html_js_filter_present():
    stats = compute_stats(SAMPLE_EVENTS)
    html = render_html(SAMPLE_EVENTS, stats)
    assert "<script>" in html
    assert "ev-row" in html
    assert "search" in html


# ── CLI integration ───────────────────────────────────────────────────────────

def test_cmd_log(tmp_path, capsys):
    p = tmp_path / "events.jsonl"
    p.write_text(
        json.dumps({"event": "allowed", "tool": "t", "call_args": {},
                    "timestamp": "2024-01-01T10:00:00+00:00"}) + "\n"
    )
    import argparse
    from gatekeep.__main__ import cmd_log
    args = argparse.Namespace(path=str(p), n=50, tool=None, event=None)
    rc = cmd_log(args)
    assert rc == 0
    out = capsys.readouterr().out
    assert "allowed" in out
    assert "t" in out


def test_cmd_stats(tmp_path, capsys):
    p = tmp_path / "events.jsonl"
    p.write_text(
        json.dumps({"event": "blocked", "tool": "shell_execute", "call_args": {},
                    "rule_desc": "denylist", "rule_type": "forbid",
                    "timestamp": "2024-01-01T10:00:00+00:00"}) + "\n"
    )
    import argparse
    from gatekeep.__main__ import cmd_stats
    args = argparse.Namespace(path=str(p))
    rc = cmd_stats(args)
    assert rc == 0
    out = capsys.readouterr().out
    assert "shell_execute" in out
    assert "Block rate" in out


def test_cmd_report(tmp_path, capsys):
    p = tmp_path / "events.jsonl"
    p.write_text(
        json.dumps({"event": "allowed", "tool": "t", "call_args": {},
                    "timestamp": "2024-01-01T10:00:00+00:00"}) + "\n"
    )
    out_file = str(tmp_path / "report.html")
    import argparse
    from gatekeep.__main__ import cmd_report
    args = argparse.Namespace(path=str(p), output=out_file)
    rc = cmd_report(args)
    assert rc == 0
    assert os.path.exists(out_file)
    content = open(out_file).read()
    assert "<!DOCTYPE html>" in content
    assert "allowed" in content


def test_cmd_log_empty(tmp_path, capsys):
    import argparse
    from gatekeep.__main__ import cmd_log
    args = argparse.Namespace(path=str(tmp_path / "none.jsonl"), n=50, tool=None, event=None)
    rc = cmd_log(args)
    assert rc == 0
    out = capsys.readouterr().out
    assert "No events" in out


def test_cmd_report_empty_returns_nonzero(tmp_path, capsys):
    import argparse
    from gatekeep.__main__ import cmd_report
    args = argparse.Namespace(path=str(tmp_path / "none.jsonl"), output=str(tmp_path / "r.html"))
    rc = cmd_report(args)
    assert rc != 0


def test_render_html_escapes_single_quotes_in_attributes():
    from gatekeep.viewer import compute_stats, render_html

    events = [
        {
            "timestamp": "2026-01-01T00:00:00Z",
            "event": "blocked",
            "tool": "x' onmouseover='alert(1)",
            "call_args": {},
        }
    ]
    html = render_html(events, compute_stats(events))
    assert "onmouseover='" not in html
    assert "&#x27;" in html
