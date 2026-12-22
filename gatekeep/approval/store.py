"""
LocalApprovalStore: persists ApprovalRequest records as JSON Lines.

One file per gatekeep installation; records are rewritten on every status
change using an atomic rename.  Suitable for single-process use.

The store is optional — ApprovalQueue works fine without it (in-memory only).
Attach a store when you want an on-disk audit trail that survives requests
from external systems (e.g. the ApprovalServer) or process restarts.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import List, Union

from gatekeep.approval.queue import ApprovalRequest
from gatekeep.storage import _restrict


class LocalApprovalStore:
    """Persist approval requests as JSON Lines, one record per request_id."""

    def __init__(self, path: Union[str, Path] = None):
        if path is None:
            path = Path.home() / ".gatekeep" / "approvals.jsonl"
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        _restrict(self.path.parent, 0o700)

    def save(self, request: ApprovalRequest) -> None:
        """Upsert a request record (identified by request_id)."""
        records: dict = {r.request_id: r for r in self._load_all()}
        records[request.request_id] = request
        tmp = self.path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            for r in records.values():
                f.write(json.dumps(r.to_dict()) + "\n")
        # Approval records can contain tool arguments, so keep them owner-only.
        _restrict(tmp, 0o600)
        tmp.replace(self.path)

    def load_pending(self) -> List[ApprovalRequest]:
        return [r for r in self._load_all() if r.status == "pending"]

    def load_all(self) -> List[ApprovalRequest]:
        return self._load_all()

    def _load_all(self) -> List[ApprovalRequest]:
        if not self.path.exists():
            return []
        result = []
        with open(self.path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        result.append(ApprovalRequest.from_dict(json.loads(line)))
                    except (json.JSONDecodeError, TypeError, KeyError):
                        pass
        return result
