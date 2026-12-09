"""Exit the process when the event loop stops responding.

Railway only checks /health at deploy time and its ON_FAILURE restart policy
only reacts to the process exiting, so a server that is alive but stuck (the
9 Dec outage) was never restarted by the platform. This turns "stuck" into
"exited with an error", which Railway does restart.
"""
from __future__ import annotations

import asyncio
import os
import sys
import threading
import time
from collections.abc import Callable

# 0 disables. Generous on purpose: conversions run off the loop and are capped
# at 55s, so a healthy loop never stalls anywhere near this long.
STALL_SECONDS = float(os.environ.get("EVENT_LOOP_WATCHDOG_SECONDS", "120"))
HEARTBEAT_SECONDS = 5.0


def _exit_for_restart() -> None:
    os._exit(1)


class EventLoopWatchdog:
    def __init__(
        self,
        stall_seconds: float,
        *,
        heartbeat_seconds: float = HEARTBEAT_SECONDS,
        exit_fn: Callable[[], None] = _exit_for_restart,
    ) -> None:
        self.stall_seconds = stall_seconds
        self.heartbeat_seconds = heartbeat_seconds
        self._exit_fn = exit_fn
        self._last_beat = time.monotonic()
        self._stop = threading.Event()
        self._task: asyncio.Task | None = None

    async def _beat(self) -> None:
        while True:
            self._last_beat = time.monotonic()
            await asyncio.sleep(self.heartbeat_seconds)

    def _watch(self) -> None:
        interval = min(self.heartbeat_seconds, self.stall_seconds / 4)
        while not self._stop.wait(interval):
            stalled_for = time.monotonic() - self._last_beat
            if stalled_for > self.stall_seconds:
                print(
                    f"[watchdog] event loop unresponsive for {stalled_for:.0f}s; "
                    "exiting so the platform restarts the server",
                    file=sys.stderr,
                    flush=True,
                )
                self._exit_fn()
                return

    def start(self) -> None:
        self._last_beat = time.monotonic()
        self._task = asyncio.get_running_loop().create_task(self._beat())
        threading.Thread(target=self._watch, name="event-loop-watchdog", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        if self._task is not None:
            self._task.cancel()
