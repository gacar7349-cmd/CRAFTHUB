"""Realtime event bus with local delivery and optional Redis fan-out."""

from __future__ import annotations

import asyncio
import contextlib
import json
import uuid
from typing import Any

from fastapi import WebSocket
from fastapi.encoders import jsonable_encoder

try:
    from redis.asyncio import Redis
except ImportError:  # pragma: no cover - optional dependency fallback
    Redis = None  # type: ignore[assignment,misc]


class RealtimeEventBus:
    """Deliver events to authenticated subscribers grouped by channel.

    Authentication and channel membership are enforced by the caller before
    ``connect``. The bus still tracks subscriber IDs so a publisher can avoid
    echoing events to a specific user and cannot accidentally broadcast to a
    different channel.
    """

    def __init__(self, redis_url: str | None = None) -> None:
        self.connections: dict[str, dict[WebSocket, int | None]] = {}
        self.redis_url = redis_url
        self._origin = uuid.uuid4().hex
        self._redis: Any = None
        self._redis_pubsubs: dict[str, Any] = {}
        self._redis_tasks: dict[str, asyncio.Task] = {}

    @staticmethod
    def _channel(channel: int | str) -> str:
        return str(channel)

    async def connect(self, channel: int | str, websocket: WebSocket, subscriber_id: int | None = None) -> None:
        await websocket.accept()
        channel_key = self._channel(channel)
        self.connections.setdefault(channel_key, {})[websocket] = subscriber_id
        await self._ensure_redis_channel(channel_key)

    def disconnect(self, channel: int | str, websocket: WebSocket) -> None:
        subscribers = self.connections.get(self._channel(channel))
        if not subscribers:
            return
        subscribers.pop(websocket, None)
        if not subscribers:
            self.connections.pop(self._channel(channel), None)

    async def _ensure_redis_connection(self) -> bool:
        if not self.redis_url or Redis is None:
            return False
        if self._redis is not None:
            return True
        try:
            self._redis = Redis.from_url(self.redis_url, decode_responses=True)
            await self._redis.ping()
            return True
        except Exception:
            await self._disable_redis()
            return False

    async def _ensure_redis_channel(self, channel: str) -> None:
        if channel in self._redis_tasks or not await self._ensure_redis_connection():
            return
        try:
            pubsub = self._redis.pubsub()
            await pubsub.subscribe(f"crafthub:realtime:{channel}")
            self._redis_pubsubs[channel] = pubsub
            self._redis_tasks[channel] = asyncio.create_task(self._listen_redis(channel, pubsub))
        except Exception:
            await self._disable_redis()

    async def _listen_redis(self, channel: str, pubsub: Any) -> None:
        try:
            async for message in pubsub.listen():
                if message.get("type") != "message":
                    continue
                event = json.loads(message["data"])
                if event.get("origin") == self._origin:
                    continue
                await self._deliver_local(channel, event.get("payload", {}), event.get("exclude_subscriber_id"))
        except asyncio.CancelledError:
            raise
        except Exception:
            self._redis_tasks.pop(channel, None)
            self._redis_pubsubs.pop(channel, None)
            with contextlib.suppress(Exception):
                await pubsub.close()

    async def _disable_redis(self) -> None:
        current_task = asyncio.current_task()
        tasks = list(self._redis_tasks.values())
        for task in tasks:
            if task is not current_task:
                task.cancel()
        for task in tasks:
            if task is current_task:
                continue
            with contextlib.suppress(asyncio.CancelledError):
                await task
        for pubsub in self._redis_pubsubs.values():
            with contextlib.suppress(Exception):
                await pubsub.close()
        if self._redis is not None:
            with contextlib.suppress(Exception):
                await self._redis.close()
        self._redis_tasks.clear()
        self._redis_pubsubs.clear()
        self._redis = None

    async def shutdown(self) -> None:
        """Close active WebSockets and Redis listeners during app shutdown."""

        sockets = [websocket for subscribers in self.connections.values() for websocket in subscribers]
        for websocket in sockets:
            with contextlib.suppress(Exception):
                await websocket.close(code=1012, reason="CraftHub wird neu gestartet.")
        self.connections.clear()
        await self._disable_redis()

    async def _deliver_local(self, channel: str, payload: dict[str, Any], exclude_subscriber_id: int | None = None) -> None:
        subscribers = self.connections.get(channel, {})
        encoded = jsonable_encoder(payload)
        dead: list[WebSocket] = []
        for websocket, subscriber_id in list(subscribers.items()):
            if exclude_subscriber_id is not None and subscriber_id == exclude_subscriber_id:
                continue
            try:
                await websocket.send_json(encoded)
            except Exception:
                dead.append(websocket)
        for websocket in dead:
            self.disconnect(channel, websocket)

    async def publish(
        self,
        channel: int | str,
        payload: dict[str, Any],
        *,
        exclude_subscriber_id: int | None = None,
    ) -> None:
        channel_key = self._channel(channel)
        await self._deliver_local(channel_key, payload, exclude_subscriber_id)
        if not await self._ensure_redis_connection():
            return
        try:
            await self._redis.publish(
                f"crafthub:realtime:{channel_key}",
                json.dumps({"origin": self._origin, "payload": jsonable_encoder(payload), "exclude_subscriber_id": exclude_subscriber_id}),
            )
        except Exception:
            await self._disable_redis()

    async def broadcast(self, channel: int | str, payload: dict[str, Any]) -> None:
        await self.publish(channel, payload)
