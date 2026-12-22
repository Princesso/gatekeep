# Roadmap

This roadmap describes the planned direction for gatekeep (distributed on PyPI as `gatekeep-contracts`) over the next 6 to 12 months. It is a guide, not a commitment. Priorities can change based on user feedback, security needs and contributor interest.

Timelines are approximate and measured from December 2026.

## Where gatekeep is today

- Contracts (`@contract`, `require()`, `forbid()`, `always_check()`) with the `block`, `ask-human` and `monitor` policies.
- Asynchronous human approval through `ApprovalQueue`, with `LocalApprovalStore` for persistence, an `ApprovalServer` that only accepts decisions through `POST` and supports an optional `GATEKEEP_APPROVAL_TOKEN`, and CLI and Slack notification channels.
- MCP middleware for enforcing contracts on Model Context Protocol tool calls.
- A JSON Lines event log with the `log`, `stats` and `report` CLI commands.
- Zero runtime dependencies, on Python 3.9 and newer.

## Near term (0 to 3 months)

Focus: a reliable public package, safer defaults, and small improvements that are easy for new contributors to pick up.

- **Publish `gatekeep-contracts` on PyPI.** Automate releases from version tags with PyPI trusted publishing, so `pip install gatekeep-contracts` works.
- **Redact sensitive call arguments in the event log.** Optional redaction of secrets and personal data before events are written to `~/.gatekeep/events.jsonl`. Tracked in [#2](https://github.com/Princesso/gatekeep/issues/2).
- **CLI ergonomics.**
  - `--json` output for the `log` and `stats` commands ([#3](https://github.com/Princesso/gatekeep/issues/3)).
  - A `--version` flag ([#4](https://github.com/Princesso/gatekeep/issues/4)).
  - Report malformed lines when loading the event log instead of skipping them silently ([#5](https://github.com/Princesso/gatekeep/issues/5)).
- **Approval CLI tests and configuration docs.** Tests for the approval CLI commands when `GATEKEEP_APPROVAL_TOKEN` is set ([#6](https://github.com/Princesso/gatekeep/issues/6)), and documentation of environment variables in `.env.example` and the README ([#7](https://github.com/Princesso/gatekeep/issues/7)).
- **Approval server hardening.** Decisions already require `POST`, and an optional shared token is supported. Next steps are CSRF and `Origin` checks on decision requests, and safer handling of approval tokens for notification links, including Slack approval links, so tokens are not exposed in URLs, browser history or link previews.
- **Security and supply chain baseline.** Enable CodeQL scanning and work toward an [OpenSSF Best Practices](https://www.bestpractices.dev/) passing badge.

## Mid term (3 to 6 months)

Focus: running gatekeep across processes and connecting it to existing observability and agent stacks.

- **Pluggable durable storage.** Today events go to a local JSON Lines file and approvals can persist through `LocalApprovalStore`. Define stable storage interfaces and add SQLite, PostgreSQL and Redis backends so pending approvals and events can be shared across processes and distributed deployments. This also addresses the current limitation that an in-process `wait()` cannot be resumed after a restart.
- **OpenTelemetry export.** Export traces and metrics for contract checks and approval decisions, so they flow into existing observability backends.
- **Additional notification channels.** Reviewers can currently be notified through the CLI or a Slack incoming webhook. Add Microsoft Teams, generic webhooks and email.
- **Broader MCP and agent framework adapters.** Extend the MCP middleware and add adapters for agent frameworks such as LangChain and LangGraph.

## Long term (6 to 12 months)

Focus: portable governance rules and a broader maintainer community.

- **Declarative policy as code.** YAML or JSON contract bundles, so teams can share, review and version governance rules without writing every rule in Python.
- **Multi-approver quorum and role-based approval policies.** Require more than one approver, or approval from specific roles, before a sensitive tool call proceeds.
- **Tamper-evident audit logs.** Sign or hash-chain event log records so later edits or deletions can be detected.
- **Multi-organization maintainership.** Grow a maintainer group that includes people from more than one organization, following the open governance in [GOVERNANCE.md](GOVERNANCE.md).

## How to propose roadmap items

Open a [GitHub issue](https://github.com/Princesso/gatekeep/issues/new/choose) describing the problem, who it helps, and a rough approach. Link any related issues or pull requests. Maintainers discuss proposals in the open and update this roadmap when an item is accepted.

If you want to work on an item that is already listed, comment on the linked issue first so effort is not duplicated.
