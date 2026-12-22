"""Best-effort, throttled telemetry. Never use this for scientific output files."""
from __future__ import annotations

import json
import sys
import time
import uuid
from pathlib import Path


class ProgressWriter:
    def __init__(self, path: Path, *, min_interval: float = 0.25) -> None:
        self.path = Path(path)
        self.min_interval = min_interval
        self._last_marker = None
        self._last_time = float('-inf')
        self._warned = False

    def publish(self, payload: dict) -> bool:
        now = time.monotonic()
        marker = (payload.get('execution_id'), payload.get('stage'), payload.get('status'))
        terminal = payload.get('stage') == 'complete' or payload.get('status') in {'complete', 'failed', 'blocked'}
        if not terminal and marker == self._last_marker and now - self._last_time < self.min_interval:
            return True  # Skip redundant telemetry, not scientific work.
        self._last_marker, self._last_time = marker, now
        temporary = self.path.with_name(self.path.name + '.' + uuid.uuid4().hex + '.tmp')
        try:
            temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
            for attempt in range(4):
                try:
                    temporary.replace(self.path)
                    return True
                except PermissionError:
                    if attempt == 3:
                        raise
                    time.sleep(0.02 * (attempt + 1))
        except OSError as exc:
            if not self._warned:
                self._warned = True
                try:
                    print(json.dumps({'warning': 'progress_file_unavailable_analysis_continues',
                        'file': self.path.name, 'error': type(exc).__name__,
                        'winerror': getattr(exc, 'winerror', None)}), file=sys.stderr, flush=True)
                except OSError:
                    pass
            return False
        finally:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass  # Do not turn telemetry cleanup into an analysis failure.
