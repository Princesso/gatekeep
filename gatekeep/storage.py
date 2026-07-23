"""
Storage backend abstraction.

v1 ships only LocalFileBackend. The ABC here is the seam a hosted backend
would implement later — see README "planned for later" section.
"""
from __future__ import annotations

import json
import os
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, List, Optional, Union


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

    def append_event(self, event: dict) -> None:
        line = json.dumps(event, default=str) + "\n"
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(line)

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
