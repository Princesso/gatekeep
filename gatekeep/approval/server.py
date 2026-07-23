"""
ApprovalServer — minimal stdlib HTTP server for approval decisions.

Runs in a daemon thread.  Can be exposed via ngrok/cloudflare tunnel
for remote (Slack-click) approval.

Endpoints
---------
GET  /pending                    → JSON list of pending requests
GET  /status/{request_id}        → JSON status of one request
GET  /approve/{request_id}       → approve (GET so Slack URL buttons work)
POST /approve/{request_id}       → approve with JSON body {"approver":"...","notes":"..."}
GET  /deny/{request_id}          → deny
POST /deny/{request_id}          → deny with JSON body
Query params ?approver=alice&notes=lgtm work on both GET and POST.

All responses are JSON.  Access logs are silenced by default.
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Optional, TYPE_CHECKING
from urllib.parse import parse_qs, urlparse

if TYPE_CHECKING:
    from gatekeep.approval.queue import ApprovalQueue


class _Handler(BaseHTTPRequestHandler):
    # Subclass sets this before starting the server
    queue: "ApprovalQueue"

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        pass  # silence default access log

    # ── helpers ──────────────────────────────────────────────────────────────

    def _send_json(self, status: int, data: dict) -> None:
        body = json.dumps(data, indent=2, default=str).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _query(self) -> dict:
        return {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length", 0))
        if length:
            try:
                return json.loads(self.rfile.read(length))
            except json.JSONDecodeError:
                return {}
        return {}

    def _resolve(self, decision: str) -> None:
        parts = urlparse(self.path).path.strip("/").split("/")
        if len(parts) < 2 or not parts[1]:
            self._send_json(400, {"error": "missing request_id in path"})
            return
        request_id = parts[1]

        q = self._query()
        b = self._body()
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

    # ── routing ──────────────────────────────────────────────────────────────

    def _handle(self) -> None:
        path = urlparse(self.path).path.rstrip("/")

        if path == "/pending":
            pending = self.queue.get_pending()
            self._send_json(200, {"pending": [r.to_dict() for r in pending]})

        elif path.startswith("/approve/"):
            self._resolve("approved")

        elif path.startswith("/deny/"):
            self._resolve("denied")

        elif path.startswith("/status/"):
            parts = path.strip("/").split("/")
            rid = parts[1] if len(parts) >= 2 else ""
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

    do_GET = _handle
    do_POST = _handle


class ApprovalServer:
    """
    Lightweight HTTP approval server.  Runs in a daemon background thread.

    Usage::

        queue = ApprovalQueue()
        with ApprovalServer(queue, port=8080) as server:
            print(f"Approve at: {server.approve_url('req_xxx')}")
            # ... your agent runs here ...
    """

    def __init__(
        self,
        queue: "ApprovalQueue",
        host: str = "localhost",
        port: int = 8080,
    ):
        self.queue = queue
        self.host = host
        self.port = port
        self._server: Optional[HTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    def start(self) -> "ApprovalServer":
        if self._server is not None:
            return self

        queue = self.queue

        class _BoundHandler(_Handler):
            pass

        _BoundHandler.queue = queue

        self._server = HTTPServer((self.host, self.port), _BoundHandler)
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
