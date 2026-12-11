import pytest

from backend.app.realtime.events import RealtimeEventBus


class _Socket:
    def __init__(self, *, fail: bool = False) -> None:
        self.accepted = False
        self.messages: list[dict] = []
        self.fail = fail

    async def accept(self) -> None:
        self.accepted = True

    async def send_json(self, payload: dict) -> None:
        if self.fail:
            raise RuntimeError("closed")
        self.messages.append(payload)


@pytest.mark.anyio
async def test_realtime_bus_isolates_channels_and_excluded_subscribers() -> None:
    bus = RealtimeEventBus()
    first = _Socket()
    second = _Socket()
    other_channel = _Socket()
    await bus.connect(7, first, subscriber_id=11)
    await bus.connect(7, second, subscriber_id=12)
    await bus.connect(8, other_channel, subscriber_id=13)

    await bus.publish(7, {"type": "message", "body": "hello"}, exclude_subscriber_id=11)

    assert first.messages == []
    assert second.messages == [{"type": "message", "body": "hello"}]
    assert other_channel.messages == []


@pytest.mark.anyio
async def test_realtime_bus_removes_dead_connections() -> None:
    bus = RealtimeEventBus()
    dead = _Socket(fail=True)
    await bus.connect("notifications:11", dead, subscriber_id=11)

    await bus.publish("notifications:11", {"type": "notification"})

    assert "notifications:11" not in bus.connections


@pytest.mark.anyio
async def test_realtime_bus_falls_back_when_redis_is_unavailable() -> None:
    bus = RealtimeEventBus(redis_url="redis://127.0.0.1:1/0")
    socket = _Socket()
    await bus.connect("fallback", socket, subscriber_id=5)
    await bus.publish("fallback", {"type": "local"})

    assert socket.messages == [{"type": "local"}]


@pytest.mark.anyio
async def test_realtime_bus_shutdown_cleans_sockets_and_redis_state() -> None:
    bus = RealtimeEventBus()
    socket = _Socket()
    await bus.connect("shutdown", socket, subscriber_id=7)

    await bus.shutdown()

    assert bus.connections == {}
