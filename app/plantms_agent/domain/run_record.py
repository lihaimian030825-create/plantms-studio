from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from ..agent_core_types import SampleRequestLike


@dataclass
class RunRecord:
    """Persisted workflow state shared by UI, application services, and workers."""

    run_id: str
    request: SampleRequestLike
    status: str = "created"
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    message: str = ""
    commands: list[list[str]] = field(default_factory=list)
    artifacts: dict[str, str] = field(default_factory=dict)
    blockers: list[str] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    app_version: str = ''
    engine_fingerprint: str = ''

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "status": self.status,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "message": self.message,
            "request": self.request.__dict__,
            "commands": self.commands,
            "artifacts": self.artifacts,
            "blockers": self.blockers,
            "events": self.events,
            "app_version": self.app_version,
            "engine_fingerprint": self.engine_fingerprint,
        }

