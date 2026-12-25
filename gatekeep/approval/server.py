"""
ApprovalServer: minimal stdlib HTTP server for approval decisions.

Runs in a daemon thread.  Can be exposed via ngrok/cloudflare tunnel
for remote (Slack-click) approval.

Endpoints
---------
GET  /pending                    -> JSON list of pending requests
GET  /status/{request_id}        -> JSON status of one request
GET  /approve/{request_id}       -> shows a confirmation page (does not approve)
POST /approve/{request_id}       -> approve with JSON body {"approver":"...","notes":"..."}
GET  /deny/{request_id}          -> shows a confirmation page (does not deny)
POST /deny/{request_id}          -> deny with JSON body
Query params ?approver=alice&notes=lgtm work on POST.

All responses are JSON, except the GET confirmation pages which are HTML.
Access logs are silenced by default.

Security
--------
Approving or denying changes state, so decisions are only accepted via POST.
A plain GET link (for example one unfurled or prefetched by Slack, a link
scanner, or a browser) only shows a confirmation page with a button that
submits the POST.

Pass auth_token (or set the GATEKEEP_APPROVAL_TOKEN environment variable)
to require callers to present the token, either as an
"Authorization: Bearer <token>" header or as a "?token=<token>" query
parameter.  Always set a token when the server is reachable from outside
localhost.  When the server starts on a non-loopback address without a
token, it emits a UserWarning.

Requests whose Host header does not match the bound address are rejected
with 403.  This blocks DNS rebinding attacks, where a web page in a
browser on the same machine sends requests to the local server under an
attacker-controlled host name.  When bound to a loopback address, the
loopback names localhost, 127.0.0.1 and [::1] are accepted.  Pass
allowed_hosts to accept other names, for example the public host name of
a tunnel or reverse proxy.

POST requests with an Origin header that does not match the allowed hosts
are rejected with 403 as well, so a cross-site form cannot approve or deny
a request.  Requests without an Origin header (for example curl) are still
accepted.

The approver name recorded with a decision is taken from the request and
is self-asserted: anyone who can reach the server can claim any name.
Put the server behind an authenticating reverse proxy if decisions must
be tied to a verified identity.
"""
from __future__ import annotations

import hmac
import html
import ipaddress
import json
import os
import threading
import warnings
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Iterable, Optional, TYPE_CHECKING
from urllib.parse import parse_qs, urlencode, urlparse

if TYPE_CHECKING:
    from gatekeep.approval.queue import ApprovalQueue

# Largest request body accepted on POST (bytes).
MAX_BODY_BYTES = 64 * 1024

_CONFIRM_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Confirm {decision_label}</title>
</head>
<body style="font-family:sans-serif;max-width:40rem;margin:3rem auto;padding:0 1rem">
<h1>Confirm {decision_label}</h1>
<p>Tool: <code>{tool}</code></p>
<p>Check: {rule}</p>
<p>Request ID: <code>{request_id}</code></p>
<p>Current status: <strong>{status}</strong></p>
<form method="post" action="{action}">
<button type="submit" style="font-size:1rem;padding:.5rem 1rem">{decision_label}</button>
</form>
<p>Nothing changes until you press the button.</p>
</body>
</html>
"""


_LOOPBACK_NAMES = ("localhost", "127.0.0.1", "::1")


def _normalise_host(host: str) -> str:
    return host.strip().strip("[]").lower()


def _is_loopback(host: str) -> bool:
    name = _normalise_host(host)
    if name == "localhost":
        return True
    try:
        return ipaddress.ip_address(name).is_loopback
    except ValueError:
        return False


def _split_host_header(value: str) -> Optional[str]:
    """Return the host part of a Host header, or None if it is malformed."""
    value = value.strip()
    if not value:
        return None
    if value.startswith("["):
        end = value.find("]")
        if end == -1:
            return None
        rest = value[end + 1:]
        if rest and not (rest.startswith(":") and rest[1:].isdigit()):
            return None
        return value[1:end].lower()
    if value.count(":") == 1:
        host, port = value.split(":")
        if port and not port.isdigit():
            return None
        return host.lower() or None
    if ":" in value:
        # Bare IPv6 without brackets is not valid in a Host header.
        return None
    return value.lower()


def build_allowed_hosts(
    bound_host: str,
    allowed_hosts: Optional[Iterable[str]] = None,
) -> set:
    """Host names accepted in the Host header for a server bound to bound_host."""
    allowed = set()
    bound = _normalise_host(bound_host or "")
    if bound in ("", "0.0.0.0", "::"):
        # Bound to all interfaces: the reachable names are not known, so
        # accept loopback names.  Add others through allowed_hosts.
        allowed.update(_LOOPBACK_NAMES)
    else:
        allowed.add(bound)
        if _is_loopback(bound):
            allowed.update(_LOOPBACK_NAMES)
    for host in allowed_hosts or ():
        allowed.add(_normalise_host(host))
    return allowed


class _Handler(BaseHTTPRequestHandler):
    # Subclass sets these before starting the server
    queue: "ApprovalQueue"
    auth_token: Optional[str] = None
    allowed_hosts: Optional[set] = None

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        pass  # silence default access log

    # -- helpers -------------------------------------------------------------

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, status: int, data: dict) -> None:
        body = json.dumps(data, indent=2, default=str).encode()
        self._send(status, body, "application/json")

    def _query(self) -> dict:
        return {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}

    def _host_allowed(self) -> bool:
        allowed = self.allowed_hosts
        if allowed is None:
            return True
        values = self.headers.get_all("Host") or []
        if len(values) != 1:
            return False
        host = _split_host_header(values[0])
        return host is not None and host in allowed

    def _reject_host(self) -> None:
        self._send_json(403, {"error": "host header not allowed"})

    def _origin_allowed(self) -> bool:
        allowed = self.allowed_hosts
        if allowed is None:
            return True
        values = self.headers.get_all("Origin") or []
        if not values:
            return True
        if len(values) != 1:
            return False
        origin = values[0].strip()
        if not origin or origin.lower() == "null":
            return False
        parsed = urlparse(origin)
        if parsed.scheme not in ("http", "https"):
            return False
        if parsed.username is not None or parsed.password is not None:
            return False
        if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
            return False
        host = parsed.hostname
        return host is not None and _normalise_host(host) in allowed

    def _authorized(self) -> bool:
        expected = self.auth_token
        if not expected:
            return True
        supplied = ""
        header = self.headers.get("Authorization", "")
        if header.lower().startswith("bearer "):
            supplied = header[7:].strip()
        if not supplied:
            supplied = self._query().get("token", "")
        return hmac.compare_digest(supplied.encode(), expected.encode())

    def _body(self) -> Optional[dict]:
        """Return the parsed JSON body, {} when empty, or None on error."""
        raw_length = self.headers.get("Content-Length", "0") or "0"
        try:
            length = int(raw_length)
        except ValueError:
            self._send_json(400, {"error": "invalid Content-Length"})
            return None
        if length < 0:
            self._send_json(400, {"error": "invalid Content-Length"})
            return None
        if length > MAX_BODY_BYTES:
            self._send_json(413, {"error": "request body too large"})
            return None
        if not length:
            return {}
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return {}
        if not isinstance(data, dict):
            return {}
        return data

    def _request_id(self) -> str:
        parts = urlparse(self.path).path.strip("/").split("/")
        return parts[1] if len(parts) >= 2 else ""

    def _confirm(self, decision: str) -> None:
        """GET on approve/deny: show a confirmation form, never change state."""
        request_id = self._request_id()
        if not request_id:
            self._send_json(400, {"error": "missing request_id in path"})
            return
        request = self.queue.get_request(request_id)
        if request is None:
            self._send_json(404, {"error": f"request {request_id!r} not found"})
            return
        q = self._query()
        keep = {k: q[k] for k in ("approver", "notes", "token") if k in q}
        action = urlparse(self.path).path
        if keep:
            action += "?" + urlencode(keep)
        label = "Approve" if decision == "approved" else "Deny"
        page = _CONFIRM_PAGE.format(
            decision_label=label,
            tool=html.escape(str(request.tool_name)),
            rule=html.escape(str(request.rule_desc)),
            request_id=html.escape(request_id),
            status=html.escape(str(request.status)),
            action=html.escape(action, quote=True),
        )
        self._send(200, page.encode(), "text/html; charset=utf-8")

    def _resolve(self, decision: str) -> None:
        request_id = self._request_id()
        if not request_id:
            self._send_json(400, {"error": "missing request_id in path"})
            return

        b = self._body()
        if b is None:
            return
        q = self._query()
        resolver = b.get("approver") or q.get("approver") or "api"
        notes = b.get("notes") or q.get("notes")
        channel = b.get("channel") or "api"

        try:
            request = self.queue.resolve(
                request_id, decision,
                resolver=resolver, channel=channel, notes=notes,
            )
            self._send_json(200, {"status": "ok", "decision": decision,
                                   "request": request.to_dict()})
        except KeyError as e:
            self._send_json(404, {"error": str(e)})
        except ValueError as e:
            self._send_json(409, {"error": str(e)})

    # -- routing -------------------------------------------------------------

    def do_GET(self) -> None:
        if not self._host_allowed():
            self._reject_host()
            return
        if not self._authorized():
            self._send_json(401, {"error": "missing or invalid approval token"})
            return
        path = urlparse(self.path).path.rstrip("/")

        if path == "/pending":
            pending = self.queue.get_pending()
            self._send_json(200, {"pending": [r.to_dict() for r in pending]})

        elif path.startswith("/approve/"):
            self._confirm("approved")

        elif path.startswith("/deny/"):
            self._confirm("denied")

        elif path.startswith("/status/"):
            rid = self._request_id()
            if not rid:
                self._send_json(400, {"error": "missing request_id"})
                return
            r = self.queue.get_request(rid)
            if r is None:
                self._send_json(404, {"error": f"request {rid!r} not found"})
            else:
                self._send_json(200, r.to_dict())

        else:
            self._send_json(404, {"error": "not found"})

    def do_POST(self) -> None:
        if not self._host_allowed():
            self._reject_host()
            return
        if not self._origin_allowed():
            self._send_json(403, {"error": "origin not allowed"})
            return
        if not self._authorized():
            self._send_json(401, {"error": "missing or invalid approval token"})
            return
        path = urlparse(self.path).path.rstrip("/")

        if path.startswith("/approve/"):
            self._resolve("approved")
        elif path.startswith("/deny/"):
            self._resolve("denied")
        else:
            self._send_json(404, {"error": "not found"})


class ApprovalServer:
    """
    Lightweight HTTP approval server.  Runs in a daemon background thread.

    Usage::

        queue = ApprovalQueue()
        with ApprovalServer(queue, port=8080) as server:
            print(f"Approve at: {server.approve_url('req_xxx')}")
            # ... your agent runs here ...

    Parameters
    ----------
    auth_token:
        When set, every request must present this token.  Defaults to the
        GATEKEEP_APPROVAL_TOKEN environment variable when not given.
        Starting the server on a non-loopback host without a token emits a
        UserWarning.
    allowed_hosts:
        Extra host names accepted in the Host header, for example the public
        host name of a tunnel or reverse proxy.  Requests with any other Host
        header are rejected with 403 to block DNS rebinding.
    """

    def __init__(
        self,
        queue: "ApprovalQueue",
        host: str = "localhost",
        port: int = 8080,
        auth_token: Optional[str] = None,
        allowed_hosts: Optional[Iterable[str]] = None,
    ):
        self.queue = queue
        self.host = host
        self.port = port
        self.auth_token = auth_token or os.environ.get("GATEKEEP_APPROVAL_TOKEN") or None
        self.allowed_hosts = build_allowed_hosts(host, allowed_hosts)
        self._server: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    def start(self) -> "ApprovalServer":
        if self._server is not None:
            return self

        if not _is_loopback(self.host) and not self.auth_token:
            warnings.warn(
                f"ApprovalServer is bound to {self.host!r} without an auth token. "
                "Anyone who can reach this address can approve or deny tool calls. "
                "Set auth_token or the GATEKEEP_APPROVAL_TOKEN environment variable.",
                UserWarning,
                stacklevel=2,
            )

        queue = self.queue
        token = self.auth_token
        allowed_hosts = set(self.allowed_hosts)

        class _BoundHandler(_Handler):
            pass

        _BoundHandler.queue = queue
        _BoundHandler.auth_token = token
        _BoundHandler.allowed_hosts = allowed_hosts

        self._server = ThreadingHTTPServer((self.host, self.port), _BoundHandler)
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            daemon=True,
            name="gatekeep-approval-server",
        )
        self._thread.start()
        return self

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
            self._thread = None

    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def approve_url(self, request_id: str) -> str:
        return f"{self.base_url()}/approve/{request_id}"

    def deny_url(self, request_id: str) -> str:
        return f"{self.base_url()}/deny/{request_id}"

    def __enter__(self) -> "ApprovalServer":
        return self.start()

    def __exit__(self, *_: object) -> None:
        self.stop()
