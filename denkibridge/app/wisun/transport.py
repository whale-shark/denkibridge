"""Async line-oriented serial transport for RL7023 Stick-D/IPS."""

from __future__ import annotations

import asyncio
import logging
import threading
from abc import ABC, abstractmethod

import serial

logger = logging.getLogger(__name__)


class TransportError(Exception):
    """Raised when the underlying serial transport fails."""


class LineTransport(ABC):
    """Abstract line-based transport for SKSTACK-IP commands."""

    @abstractmethod
    async def open(self) -> None: ...

    @abstractmethod
    async def close(self) -> None: ...

    @abstractmethod
    async def write(self, data: bytes) -> None: ...

    @abstractmethod
    async def readline(self, timeout: float | None = None) -> bytes: ...

    @property
    @abstractmethod
    def is_open(self) -> bool: ...


class SerialLineTransport(LineTransport):
    """pyserial-backed line transport with dedicated reader thread.

    Accumulates bytes until CR/LF so serial read timeouts never split a line
    in half, and propagates SerialException immediately to awaiting coroutines.
    """

    def __init__(self, port: str, baudrate: int = 115200) -> None:
        self._port = port
        self._baudrate = baudrate
        self._serial: serial.Serial | None = None
        self._write_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._reader_thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._queue: asyncio.Queue[bytes | Exception] | None = None

    @property
    def is_open(self) -> bool:
        return bool(self._serial and self._serial.is_open and not self._stop_event.is_set())

    async def open(self) -> None:
        if self.is_open:
            return
        self._loop = asyncio.get_running_loop()
        self._queue = asyncio.Queue(maxsize=512)
        self._stop_event.clear()

        def _open_sync() -> serial.Serial:
            return serial.Serial(
                port=self._port,
                baudrate=self._baudrate,
                bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
                timeout=0.5,
                write_timeout=5.0,
                xonxoff=False,
                rtscts=False,
                dsrdtr=False,
            )

        try:
            self._serial = await asyncio.to_thread(_open_sync)
            self._serial.reset_input_buffer()
            self._serial.reset_output_buffer()
        except serial.SerialException as exc:
            raise TransportError(f"Failed to open serial port {self._port}: {exc}") from exc

        self._reader_thread = threading.Thread(
            target=self._reader_loop, name="wisun-serial-reader", daemon=True
        )
        self._reader_thread.start()
        logger.info("Serial port opened: %s (%d bps)", self._port, self._baudrate)

    def _enqueue_threadsafe(self, item: bytes | Exception) -> None:
        if self._loop is None or self._queue is None or self._loop.is_closed():
            return

        def _put() -> None:
            assert self._queue is not None
            if self._queue.full():
                try:
                    self._queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                self._queue.put_nowait(item)
            except asyncio.QueueFull:
                pass

        self._loop.call_soon_threadsafe(_put)

    def _reader_loop(self) -> None:
        buf = bytearray()
        while not self._stop_event.is_set():
            ser = self._serial
            if ser is None or not ser.is_open:
                break
            try:
                chunk = ser.read(ser.in_waiting or 1)
                if not chunk:
                    continue
                for b in chunk:
                    if b == 0x0A:  # LF
                        if buf:
                            self._enqueue_threadsafe(bytes(buf))
                            buf.clear()
                    elif b == 0x0D:  # CR
                        if buf:
                            self._enqueue_threadsafe(bytes(buf))
                            buf.clear()
                    else:
                        buf.append(b)
            except (serial.SerialException, OSError, TypeError, AttributeError) as exc:
                if not self._stop_event.is_set():
                    logger.error("Serial reader error: %s", exc)
                    self._enqueue_threadsafe(TransportError(f"Serial read failed: {exc}"))
                break

    async def write(self, data: bytes) -> None:
        ser = self._serial
        if ser is None or not ser.is_open:
            raise TransportError("Serial port is not open")

        def _write_sync() -> None:
            with self._write_lock:
                ser.write(data)
                ser.flush()

        try:
            await asyncio.to_thread(_write_sync)
        except (serial.SerialException, OSError) as exc:
            raise TransportError(f"Serial write failed: {exc}") from exc

    async def readline(self, timeout: float | None = None) -> bytes:
        if self._queue is None:
            raise TransportError("Transport not opened")
        try:
            item = await asyncio.wait_for(self._queue.get(), timeout=timeout)
        except asyncio.TimeoutError as exc:
            raise TimeoutError("Timed out waiting for serial line") from exc
        if isinstance(item, Exception):
            raise item
        return item

    async def close(self) -> None:
        self._stop_event.set()
        if self._reader_thread and self._reader_thread.is_alive():
            await asyncio.to_thread(self._reader_thread.join, 2.0)
        self._reader_thread = None
        ser = self._serial
        self._serial = None
        if ser is not None:
            try:
                await asyncio.to_thread(ser.close)
            except Exception as exc:
                logger.debug("Ignoring error while closing serial port: %s", exc)
        logger.info("Serial port closed: %s", self._port)
