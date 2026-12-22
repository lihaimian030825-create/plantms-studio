from __future__ import annotations

from typing import Any, Protocol


class SampleRequestLike(Protocol):
    """Minimal request contract required by the persisted RunRecord."""

    __dict__: dict[str, Any]

