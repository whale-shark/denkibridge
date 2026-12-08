"""Core orchestration service with self-healing polling loop, log ring buffer, and SSE fan-out."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections import deque
from datetime import datetime, timezone
from typing import Any, Protocol

from app import __version__
from app.config import AppConfig
from app.models import (
    AppSnapshot,
    ConnectionState,
    History2Record,
    HistoryDayRecord,
    LogEntry,
    MeterDeviceInfo,
    SmartMeterReading,
    WiSunStatus,
)
from app.mqtt.client import MqttPublisher
from app.wisun.mock_client import MockSmartMeterClient
from app.wisun.rl7023 import RL7023Client

logger = logging.getLogger(__name__)


class SmartMeterClientProtocol(Protocol):
    status: WiSunStatus
    device_info: MeterDeviceInfo

    @property
    def is_connected(self) -> bool: ...

    async def connect(self, *, force_scan: bool = False) -> None: ...
    async def disconnect(self) -> None: ...
    async def load_device_info(self) -> MeterDeviceInfo: ...
    async def poll_realtime(
        self, previous: SmartMeterReading | None = None
    ) -> SmartMeterReading: ...
    async def poll_fixed_time(self, reading: SmartMeterReading) -> SmartMeterReading: ...
    async def poll_history1(
        self, day_offset: int = 0
    ) -> tuple[HistoryDayRecord | None, HistoryDayRecord | None]: ...
    async def poll_history2(
        self, start_dt: datetime, count: int = 12
    ) -> History2Record | None: ...


class MemoryLogHandler(logging.Handler):
    """Stores recent log entries in memory for the Web UI log viewer."""

    def __init__(self, maxlen: int = 200) -> None:
        super().__init__()
        self.entries: deque[LogEntry] = deque(maxlen=maxlen)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.entries.append(
                LogEntry(
                    timestamp=datetime.fromtimestamp(record.created, tz=timezone.utc),
                    level=record.levelname,
                    logger=record.name,
                    message=self.format(record),
                )
            )
        except Exception:
            pass


class DenkiBridgeService:
    """Coordinates Wi-SUN polling, auto-reconnection, MQTT publishing, and Web UI updates."""

    def __init__(
        self,
        config: AppConfig,
        client: SmartMeterClientProtocol | None = None,
        mqtt: MqttPublisher | None = None,
    ) -> None:
        self.config = config
        if client is not None:
            self.client = client
        elif config.wisun_mock:
            self.client = MockSmartMeterClient()
        else:
            self.client = RL7023Client(
                bid=config.wisun_bid,
                pwd=config.wisun_pwd,
                port=config.wisun_port,
                baudrate=config.wisun_baudrate,
            )

        self.mqtt = mqtt or MqttPublisher(config)
        self.reading = SmartMeterReading()
        self.history_normal: HistoryDayRecord | None = None
        self.history_reverse: HistoryDayRecord | None = None
        self.history2: History2Record | None = None

        self._poll_lock = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self._wake_event = asyncio.Event()
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._last_30min_slot: tuple[int, int, int, int] | None = None

        self.log_handler = MemoryLogHandler(maxlen=200)
        self.log_handler.setFormatter(logging.Formatter("%(message)s"))

    def snapshot(self) -> AppSnapshot:
        return AppSnapshot(
            app_name="DenkiBridge",
            version=__version__,
            wisun=self.client.status,
            mqtt=self.mqtt.status,
            device_info=self.client.device_info,
            reading=self.reading,
            history_normal=self.history_normal,
            history_reverse=self.history_reverse,
            history2=self.history2,
        )

    def recent_logs(self, limit: int = 100) -> list[LogEntry]:
        items = list(self.log_handler.entries)
        return items[-limit:]

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=16)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[dict[str, Any]]) -> None:
        self._subscribers.discard(q)

    def _notify_subscribers(self) -> None:
        if not self._subscribers:
            return
        payload = self.snapshot().model_dump(mode="json")
        for q in list(self._subscribers):
            if q.full():
                with contextlib.suppress(asyncio.QueueEmpty):
                    q.get_nowait()
            with contextlib.suppress(asyncio.QueueFull):
                q.put_nowait(payload)

    async def start(self) -> None:
        self._stop_event.clear()
        self.mqtt.start()
        self._task = asyncio.create_task(self._run_loop(), name="denkibridge-main-loop")
        logger.info(
            "DenkiBridge service started (mock=%s, interval=%ds, mqtt=%s)",
            self.config.wisun_mock,
            self.config.poll_interval_seconds,
            self.config.mqtt_enabled,
        )

    async def stop(self) -> None:
        self._stop_event.set()
        self._wake_event.set()
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        with contextlib.suppress(Exception):
            await self.client.disconnect()
        self.mqtt.stop()
        logger.info("DenkiBridge service stopped")

    async def _connect_and_init(self, *, force_scan: bool = False) -> None:
        await self.client.connect(force_scan=force_scan)
        info = await self.client.load_device_info()
        self.mqtt.publish_discovery(info)
        self.reading = await self.client.poll_realtime(self.reading)
        self.reading = await self.client.poll_fixed_time(self.reading)
        if self.config.history_poll_enabled:
            norm, rev = await self.client.poll_history1(day_offset=0)
            if norm:
                self.history_normal = norm
            if rev:
                self.history_reverse = rev
        self.mqtt.publish_state(self.reading, self.client.status)
        self._notify_subscribers()

    def _should_poll_30min(self, now: datetime) -> bool:
        slot = (now.year, now.month, now.day, now.hour * 2 + (1 if now.minute >= 30 else 0))
        if self._last_30min_slot is None:
            self._last_30min_slot = slot
            return False
        if slot != self._last_30min_slot and (now.minute % 30) >= 1:
            self._last_30min_slot = slot
            return True
        return False

    async def _run_loop(self) -> None:
        backoff = 5.0
        while not self._stop_event.is_set():
            try:
                if not self.client.is_connected:
                    if not self.config.wisun_mock and (
                        not self.config.wisun_bid or not self.config.wisun_pwd
                    ):
                        self.client.status.state = ConnectionState.ERROR
                        self.client.status.last_error = (
                            "WISUN_BID / WISUN_PWD が未設定です（モックモードは WISUN_MOCK=true）"
                        )
                        self._notify_subscribers()
                        await self._sleep_interruptible(30.0)
                        continue

                    async with self._poll_lock:
                        await self._connect_and_init()
                    backoff = 5.0
                else:
                    async with self._poll_lock:
                        self.reading = await self.client.poll_realtime(self.reading)
                        now = datetime.now(timezone.utc)
                        if self._should_poll_30min(now):
                            self.reading = await self.client.poll_fixed_time(self.reading)
                            if self.config.history_poll_enabled:
                                norm, rev = await self.client.poll_history1(day_offset=0)
                                if norm:
                                    self.history_normal = norm
                                if rev:
                                    self.history_reverse = rev
                        self.mqtt.publish_state(self.reading, self.client.status)
                        self._notify_subscribers()

                await self._sleep_interruptible(float(self.config.poll_interval_seconds))

            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.client.status.consecutive_errors += 1
                self.client.status.total_errors += 1
                self.client.status.last_error = str(exc)
                logger.warning(
                    "Polling/connection error (%d/%d): %s",
                    self.client.status.consecutive_errors,
                    self.config.max_consecutive_errors,
                    exc,
                )
                if self.client.status.consecutive_errors >= self.config.max_consecutive_errors:
                    logger.warning("Max consecutive errors reached; scheduling full reconnect")
                    self.client.status.state = ConnectionState.RECONNECTING
                    self.client.status.reconnect_count += 1
                    with contextlib.suppress(Exception):
                        await self.client.disconnect()

                self.mqtt.publish_state(self.reading, self.client.status)
                self._notify_subscribers()

                wait_s = min(backoff, 60.0)
                backoff = min(backoff * 2.0, 60.0)
                await self._sleep_interruptible(wait_s)

    async def _sleep_interruptible(self, seconds: float) -> None:
        self._wake_event.clear()
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(self._wake_event.wait(), timeout=seconds)

    async def poll_now(self) -> AppSnapshot:
        """Trigger an immediate poll cycle from the Web UI / API."""
        async with self._poll_lock:
            if not self.client.is_connected:
                await self._connect_and_init()
            else:
                self.reading = await self.client.poll_realtime(self.reading)
                self.reading = await self.client.poll_fixed_time(self.reading)
                self.mqtt.publish_state(self.reading, self.client.status)
                self._notify_subscribers()
        return self.snapshot()

    async def reconnect(self, *, force_scan: bool = False) -> AppSnapshot:
        """Force disconnect and reconnect from the Web UI / API."""
        async with self._poll_lock:
            self.client.status.state = ConnectionState.RECONNECTING
            self.client.status.reconnect_count += 1
            self._notify_subscribers()
            with contextlib.suppress(Exception):
                await self.client.disconnect()
            await self._connect_and_init(force_scan=force_scan)
        return self.snapshot()

    async def fetch_history1(self, day_offset: int) -> AppSnapshot:
        """Fetch 30-min history1 for a specific day_offset (0..99)."""
        async with self._poll_lock:
            if not self.client.is_connected:
                await self._connect_and_init()
            norm, rev = await self.client.poll_history1(day_offset=day_offset)
            if norm:
                self.history_normal = norm
            if rev:
                self.history_reverse = rev
            self._notify_subscribers()
        return self.snapshot()
