"""Embedded workers: several gRPC workers in one process, with crash and automatic restart."""

import asyncio

import pytest

from app.cluster.coordinator import Coordinator
from app.cluster.embedded import EmbeddedCluster


@pytest.mark.asyncio
async def test_embedded_workers_answer_heartbeats_crash_and_come_back(monkeypatch):
    cluster = EmbeddedCluster(3, base_port=56051, capacity=1, restart_seconds=1)
    await cluster.start()
    coordinator = Coordinator(cluster.addresses)
    recovered: list[str] = []

    async def fake_recover(dead_worker):  # the real one re-queues runs in Postgres
        recovered.append(dead_worker.name)

    monkeypatch.setattr(coordinator, "_recover", fake_recover)
    try:
        await coordinator.ping_all()
        assert [w.name for w in coordinator.workers if w.alive] == ["worker1", "worker2", "worker3"]

        assert await coordinator.crash_worker("worker2")
        await asyncio.sleep(0.5)          # the crash happens shortly after the RPC answers
        for _ in range(3):                # two missed heartbeats -> declared dead
            await coordinator.ping_all()
        assert [w.name for w in coordinator.workers if not w.alive] == ["worker2"]
        assert recovered == ["worker2"]
        assert all(w.alive for w in coordinator.workers if w.name != "worker2")  # the process survived

        await asyncio.sleep(1.5)          # automatic restart
        await coordinator.ping_all()
        assert all(w.alive for w in coordinator.workers)
    finally:
        await cluster.stop()
