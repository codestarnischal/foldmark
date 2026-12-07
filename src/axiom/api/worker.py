"""Background engine for ``axiom serve``: a single thread that ticks ``FoldmarkService.worker_tick``.

Each tick, under the service lock: re-check integrity on a timer (halting all writes on failure),
catch up calendar jobs that a crash or restart left undone, and advance the demo clock for users
who turned autoplay on. It never talks to a broker; the service has no broker adapter.
"""

from __future__ import annotations

import logging
import threading
from datetime import UTC, datetime

from axiom.api.service import FoldmarkService

log = logging.getLogger("foldmark.worker")


class EngineWorker:
    def __init__(self, svc: FoldmarkService, tick_seconds: float) -> None:
        self.svc = svc
        self.tick_seconds = tick_seconds
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="foldmark-engine", daemon=True)

    def start(self) -> None:
        info = self.svc.worker_info
        info.update(running=True, started_at=datetime.now(UTC).isoformat(), tick_seconds=self.tick_seconds)
        self._thread.start()

    def stop(self, timeout: float = 10.0) -> None:
        self._stop.set()
        self._thread.join(timeout)
        self.svc.worker_info["running"] = False

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                with self.svc.lock:
                    out = self.svc.worker_tick()
                if out.get("errors"):
                    log.warning("engine tick errors: %s", out["errors"])
            except Exception as e:  # keep the loop alive; the error is shown in /v1/system/status
                self.svc.worker_info["last_error"] = f"{type(e).__name__}: {e}"
                log.exception("engine tick failed")
            self._stop.wait(self.tick_seconds)
        self.svc.worker_info["running"] = False
