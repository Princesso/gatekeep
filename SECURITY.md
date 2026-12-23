# Security Policy

## Supported versions

gatekeep is pre-1.0 software. Security fixes are made on the latest release.

| Version | Supported |
|---------|-----------|
| 0.4.x   | Yes       |
| < 0.4   | No        |

## Reporting a vulnerability

Please do not report security vulnerabilities in public issues, pull requests or discussions.

Report them privately through [GitHub private vulnerability reporting](https://github.com/Princesso/gatekeep/security/advisories/new) on this repository. Include:

- A description of the issue and its impact.
- The gatekeep version and Python version you used.
- Steps or a minimal example that reproduces the problem.
- Any suggested fix, if you have one.

You should receive an acknowledgement within a few days. Please allow time for a fix before disclosing the issue publicly.

## Securing the approval server

`ApprovalServer` exposes HTTP endpoints that approve or deny pending tool calls.

- Decisions are only accepted through `POST /approve/{id}` and `POST /deny/{id}`. A `GET` request to those paths only shows a confirmation page and never changes state.
- The server binds to `localhost` by default. If you expose it beyond localhost, for example through a tunnel or by binding to another interface, set the `GATEKEEP_APPROVAL_TOKEN` environment variable (or pass `auth_token` to `ApprovalServer`). Every request must then present the token as an `Authorization: Bearer <token>` header or a `?token=<token>` query parameter.
- Set the same `GATEKEEP_APPROVAL_TOKEN` value in the environment where you run `python -m gatekeep approve`, `deny` or `pending`, so the CLI sends the token.
- Prefer the `Authorization` header over the query parameter, because URLs can end up in logs and browser history.
- Use a long, random token and keep it out of source control.
- When the server starts on a non-loopback address, for example `0.0.0.0`, without a token, it emits a `UserWarning`. Treat that warning as a configuration error and set a token before exposing the server.
- The server checks the `Host` header of every request and rejects unknown host names with `403`. This blocks DNS rebinding attacks, where a web page open in a browser on the same machine sends requests to the local server under an attacker-controlled host name. A server bound to a loopback address accepts `localhost`, `127.0.0.1` and `[::1]`. If reviewers reach the server through another name, such as the public host name of a tunnel or reverse proxy, pass that name in the `allowed_hosts` argument of `ApprovalServer`.
- The `approver` name recorded with a decision is taken from the request and is self-asserted. Anyone who can reach the server can claim any name. If decisions must be tied to a verified identity, put the server behind an authenticating reverse proxy.

## Threat boundaries

gatekeep is an application-level guardrail, not a sandbox. It only checks calls that pass through a `@contract` function or through `MCPContractMiddleware` with a registered contract. By default, MCP tools without a contract pass through unchecked; use `MCPContractMiddleware(strict=True)` to deny them. Rules are plain Python, so a loosely written rule, such as a denylist matched against the first word of a shell command, can be bypassed. Prefer allowlists, and combine gatekeep with operating system isolation when a tool can cause serious damage. See the Threat model section in [README.md](README.md) for details.

## Event logs

The event log records tool call arguments in `~/.gatekeep/events.jsonl`. Long strings are truncated, but values are not redacted. Avoid passing secrets to tools that are covered by contracts, or review the log before sharing it. Log files and approval stores created by gatekeep use owner-only file permissions.
