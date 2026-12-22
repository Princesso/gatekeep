# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.4.0] - 2026-12-22

First public open-source release.

### Added

- `@contract` decorator with `require()`, `forbid()` and `always_check()` rules that are evaluated before a tool runs.
- `block`, `ask-human` and `monitor` policies.
- Configurable sync `ask-human` behaviour with timeout and non-TTY handling.
- Async approval queue with `PendingApprovalError`, `ApprovalQueue` and a persistent `LocalApprovalStore`.
- `ApprovalServer`, a standard library HTTP server for listing, approving and denying pending requests.
- `CLIChannel` and `SlackWebhookChannel` notification channels.
- MCP middleware (`MCPContractMiddleware`) that enforces contracts on tool calls.
- JSON Lines event log, plus the `log`, `stats` and `report` CLI commands and a self-contained HTML report.
- Examples: a scripted sync demo, an async approval demo and a toy MCP server.
- MIT license, code of conduct, contributing guide, security policy, issue and pull request templates, and CI.

### Security

- Approval decisions are only accepted through `POST`. A `GET` request to `/approve/{id}` or `/deny/{id}` now shows a confirmation page and does not change state.
- `ApprovalServer` accepts an optional `auth_token`, or reads `GATEKEEP_APPROVAL_TOKEN` from the environment, and requires it on every request when set. The CLI sends the same token as a bearer token.
- The approval server limits request body size and adds security headers to responses.
- HTML reports escape single quotes, which prevents attribute injection.
- The `write_file` sandbox check in the MCP example rejects sibling paths and path traversal.
- Event logs and approval stores are created with owner-only file permissions.

### Changed

- The package version is now `0.4.0` in both `pyproject.toml` and `gatekeep/__init__.py`.
- Project URLs point to `https://github.com/Princesso/gatekeep`.
- The distribution name is `gatekeep-contracts`, because `gatekeep` on PyPI belongs to an unrelated package. The import name stays `gatekeep`.

[0.4.0]: https://github.com/Princesso/gatekeep/releases/tag/v0.4.0
