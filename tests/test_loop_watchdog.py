"""The watchdog must restart a stuck server and never a healthy one."""
from __future__ import annotations

import asyncio
import threading
import time

import loop_watchdog


def _run(stall_seconds: float, body) -> threading.Event:
    exited = threading.Event()

    async def scenario():
        dog = loop_watchdog.EventLoopWatchdog(stall_seconds, heartbeat_seconds=0.1, exit_fn=exited.set)
        dog.start()
        try:
            await body()
        finally:
            dog.stop()

    asyncio.run(scenario())
    return exited


def test_exits_when_the_event_loop_is_blocked():
    async def block_the_loop():
        time.sleep(1.5)  # synchronous: the loop can't run the heartbeat

    exited = _run(0.5, block_the_loop)

    assert exited.wait(2), "watchdog did not fire on a blocked event loop"


def test_leaves_a_responsive_loop_alone():
    async def stay_responsive():
        await asyncio.sleep(1.5)

    exited = _run(0.5, stay_responsive)

    assert not exited.wait(0.5), "watchdog fired on a healthy event loop"


def test_disabled_when_threshold_is_zero(monkeypatch):
    import main

    monkeypatch.setattr(loop_watchdog, "STALL_SECONDS", 0)
    started = []
    monkeypatch.setattr(loop_watchdog.EventLoopWatchdog, "start", lambda self: started.append(self))

    async def scenario():
        async with main._lifespan(main.app):
            pass

    asyncio.run(scenario())

    assert started == []
