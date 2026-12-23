# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.4.1] - 2026-12-23

### Fixed

- Approving an outer call no longer disables checks for contracts called inside it. The approval bypass is now scoped to the approved contract instead of the whole thread.
- `PendingApprovalError.execute()` can now run an approved call only once. A later call raises the new `ApprovalAlreadyExecutedError`.
- Call arguments are deep copied when an async approval is submitted, so mutating a list or dict after the call is queued no longer changes what runs once it is approved.
- `MCPContractMiddleware.mcp_tools_call` no longer raises `TypeError` when `arguments` is `null` or contains unexpected or missing keys. It treats `null` as an empty object and returns an `isError` response for malformed arguments.
- `require()`, `forbid()` and `always_check()` called outside a `@contract` function now raise the public `ContractViolationError` instead of a private exception type.

### Added

- `MCPContractMiddleware(strict=True)` denies calls to tools that have no registered contract. The default remains `strict=False`, so unregistered tools pass through unchecked.
- `ApprovalServer` accepts an `allowed_hosts` argument for extra host names, such as a tunnel or reverse proxy host name.
- A terminal demo recording, `assets/demo.gif`, embedded near the top of the README.
- A Threat model section in the README and a Threat boundaries section in `SECURITY.md`.

### Security

- `ApprovalServer` rejects requests whose `Host` header does not match the bound address with `403`, which blocks DNS rebinding attacks against a local approval server.
- `ApprovalServer` emits a `UserWarning` when it starts on a non-loopback address without an auth token.
- Registering a second contract under a name that is already registered now emits a `UserWarning` instead of silently replacing the first one.

### Changed

- The MCP middleware runs the contract function and then the tool handler. The docs now state that MCP contract functions should only check rules and return `None`, and the middleware emits a `UserWarning` when a contract function returns another value.
- The approval server docs now state that the recorded approver name is self-asserted unless the server sits behind an authenticating reverse proxy.
- The shell contract in the README MCP example and in `examples/mcp_server.py` now uses a `shlex` parsed allowlist instead of a denylist based on `command.split()[0]`, with a warning explaining why simple denylists are easy to bypass.
- `pip install gatekeep-contracts` is now the primary installation command in the README.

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
[0.4.1]: https://github.com/Princesso/gatekeep/compare/v0.4.0...HEAD
