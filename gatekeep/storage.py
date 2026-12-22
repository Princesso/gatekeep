"""
Storage backend abstraction.

v1 ships only LocalFileBackend. The ABC here is the seam a hosted backend
would implement later — see README "planned for later" section.
"""
from __future__ import annotations

import json
import os
from abc import ABC, abstractmethod
from pathlib import Path
from typing import List, Union


def _restrict(path: Path, mode: int) -> None:
    """Best-effort chmod; ignored on platforms without POSIX permissions."""
    try:
        os.chmod(path, mode)
    except OSError:
        pass


class StorageBackend(ABC):
    """Interface for persisting contract events."""

    @abstractmethod
    def append_event(self, event: dict) -> None:
        """Append a structured event record."""

    @abstractmethod
    def read_events(self) -> List[dict]:
        """Return all stored events in insertion order."""


class LocalFileBackend(StorageBackend):
    """
    Appends events as JSON Lines to a local file.
    Thread-safe for single-process use (file open/close per write).
    """

    def __init__(self, log_path: Union[str, Path] = None):
        if log_path is None:
            log_path = Path.home() / ".gatekeep" / "events.jsonl"
        self.log_path = Path(log_path)
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        _restrict(self.log_path.parent, 0o700)

    def append_event(self, event: dict) -> None:
        line = json.dumps(event, default=str) + "\n"
        existed = self.log_path.exists()
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(line)
        if not existed:
            # Logs can contain tool arguments, so keep new files owner-only.
            _restrict(self.log_path, 0o600)

    def read_events(self) -> List[dict]:
        if not self.log_path.exists():
            return []
        events = []
        with open(self.log_path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        events.append(json.loads(line))
                    except json.JSONDecodeError:
                        pass
        return events
