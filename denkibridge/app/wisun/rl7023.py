"""RL7023 Stick-D/IPS Wi-SUN Route-B client with self-healing reconnection."""

from __future__ import annotations

import asyncio
import binascii
import contextlib
import logging
from datetime import datetime, timezone
from typing import Any

from app.echonet.frame import (
    EOJ_SMART_METER_PREFIX,
    ESV_GET_RES,
    ESV_GET_SNA,
    ESV_SET_RES,
    ESV_SETC_SNA,
    EchonetFrame,
    build_get_frame,
    build_setc_frame,
)
from app.echonet.smart_meter import (
    EPC_ANNOUNCE_PROPERTY_MAP,
    EPC_BUSINESS_FACILITY_CODE,
    EPC_COEFFICIENT,
    EPC_CUMULATIVE_NORMAL,
    EPC_CUMULATIVE_REVERSE,
    EPC_CUMULATIVE_UNIT,
    EPC_EFFECTIVE_DIGITS,
    EPC_FAULT_STATUS,
    EPC_FIXED_TIME_NORMAL,
    EPC_FIXED_TIME_REVERSE,
    EPC_GET_PROPERTY_MAP,
    EPC_HISTORY1_DAY,
    EPC_HISTORY1_NORMAL,
    EPC_HISTORY1_REVERSE,
    EPC_HISTORY2,
    EPC_HISTORY2_DAY,
    EPC_INSTALLATION_LOCATION,
    EPC_INSTANTANEOUS_CURRENT,
    EPC_INSTANTANEOUS_POWER,
    EPC_MANUFACTURER_CODE,
    EPC_OPERATING_STATUS,
    EPC_PRODUCT_CODE,
    EPC_SET_PROPERTY_MAP,
    EPC_STANDARD_VERSION,
    decode_ascii_field,
    decode_coefficient,
    decode_cumulative_energy,
    decode_cumulative_unit,
    decode_effective_digits,
    decode_fault_status,
    decode_fixed_time_energy,
    decode_history1,
    decode_history2,
    decode_instantaneous_current,
    decode_instantaneous_power,
    decode_operating_status,
    decode_standard_version,
    encode_history1_day,
    encode_history2_day,
    format_epc,
    parse_property_map,
    summarize_raw_property,
)
from app.models import (
    ConnectionState,
    History2Record,
    HistoryDayRecord,
    MeterDeviceInfo,
    SmartMeterReading,
    WiSunStatus,
)
from app.wisun.transport import LineTransport, SerialLineTransport, TransportError

logger = logging.getLogger(__name__)

# SKSTACK-IP EVENT codes
EVENT_UDP_SEND_DONE = "21"
EVENT_SCAN_DONE = "22"
EVENT_PANA_FAIL = "24"
EVENT_PANA_CONNECTED = "25"
EVENT_PANA_TERMINATED = "26"
EVENT_PANA_SESSION_EXPIRED = "27"
EVENT_PANA_TIMEOUT = "28"
EVENT_PANA_REAUTH_FAIL = "29"
EVENT_TX_LIMIT_START = "32"
EVENT_TX_LIMIT_END = "33"

DISCONNECT_EVENTS = {
    EVENT_PANA_TERMINATED,
    EVENT_PANA_SESSION_EXPIRED,
    EVENT_PANA_TIMEOUT,
    EVENT_PANA_REAUTH_FAIL,
}


class WiSunError(Exception):
    """Base error for Wi-SUN operations."""


class RL7023Client:
    """Async Wi-SUN Route-B client tailored for Tessera RL7023 Stick-D/IPS."""

    def __init__(
        self,
        bid: str,
        pwd: str,
        port: str = "/dev/ttyUSB0",
        baudrate: int = 115200,
        transport: LineTransport | None = None,
        response_timeout: float = 12.0,
    ) -> None:
        self._bid = bid.strip()
        self._pwd = pwd.strip()
        self._transport: LineTransport = transport or SerialLineTransport(
            port=port, baudrate=baudrate
        )
        self._response_timeout = response_timeout

        self._cmd_lock = asyncio.Lock()
        self._line_queue: asyncio.Queue[bytes | Exception] = asyncio.Queue(maxsize=256)
        self._pending_echonet: dict[int, asyncio.Future[EchonetFrame]] = {}
        self._dispatcher_task: asyncio.Task[None] | None = None
        self._rate_limit_clear = asyncio.Event()
        self._rate_limit_clear.set()
        self._disconnected_event = asyncio.Event()

        self._tid_counter = 0
        self._cached_channel: str | None = None
        self._cached_pan_id: str | None = None
        self._cached_ipv6: str | None = None

        self.status = WiSunStatus(state=ConnectionState.DISCONNECTED, mock_mode=False)
        self.device_info = MeterDeviceInfo()
        self._supported_get_epcs: set[int] = set()
        self._supported_set_epcs: set[int] = set()

    @property
    def is_connected(self) -> bool:
        return (
            self.status.state in (ConnectionState.CONNECTED, ConnectionState.RATE_LIMITED)
            and self._transport.is_open
            and not self._disconnected_event.is_set()
        )

    def _next_tid(self) -> int:
        self._tid_counter = (self._tid_counter % 0xFFFF) + 1
        return self._tid_counter

    async def _start_dispatcher(self) -> None:
        if self._dispatcher_task and not self._dispatcher_task.done():
            return
        self._dispatcher_task = asyncio.create_task(
            self._dispatch_loop(), name="wisun-dispatcher"
        )

    async def _stop_dispatcher(self) -> None:
        if self._dispatcher_task:
            self._dispatcher_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._dispatcher_task
            self._dispatcher_task = None

    def _clear_line_queue(self) -> None:
        while not self._line_queue.empty():
            try:
                self._line_queue.get_nowait()
            except asyncio.QueueEmpty:
                break

    async def _dispatch_loop(self) -> None:
        """Continuously read lines from transport and route events/ERXUDP/responses."""
        try:
            while True:
                line = await self._transport.readline()
                text = line.decode("ascii", errors="replace").strip()
                if not text:
                    continue

                if text.startswith("ERXUDP "):
                    self._handle_erxudp(text)
                    continue

                if text.startswith("EVENT "):
                    parts = text.split()
                    code = parts[1] if len(parts) > 1 else ""
                    if code == EVENT_TX_LIMIT_START:
                        logger.warning("Wi-SUN 920MHz duty-cycle limit active (EVENT 32)")
                        self.status.rate_limited = True
                        if self.status.state == ConnectionState.CONNECTED:
                            self.status.state = ConnectionState.RATE_LIMITED
                        self._rate_limit_clear.clear()
                        continue
                    if code == EVENT_TX_LIMIT_END:
                        logger.info("Wi-SUN 920MHz duty-cycle limit cleared (EVENT 33)")
                        self.status.rate_limited = False
                        if self.status.state == ConnectionState.RATE_LIMITED:
                            self.status.state = ConnectionState.CONNECTED
                        self._rate_limit_clear.set()
                        continue
                    if code in DISCONNECT_EVENTS:
                        if self.status.state not in (
                            ConnectionState.CONNECTED,
                            ConnectionState.RATE_LIMITED,
                        ):
                            logger.debug(
                                "Ignoring stale PANA disconnect EVENT %s while in state %s",
                                code,
                                self.status.state.value,
                            )
                            continue
                        logger.warning("Wi-SUN PANA session lost (EVENT %s)", code)
                        self._disconnected_event.set()
                        self.status.state = ConnectionState.DISCONNECTED
                        self.status.last_error = f"PANA session lost (EVENT {code})"
                        self._fail_all_pending(WiSunError(f"PANA session lost (EVENT {code})"))
                        continue

                # Forward all other lines (OK, FAIL, EVER, EPANDESC, EVENT 22/24/25, IPv6, etc.)
                if self._line_queue.full():
                    with contextlib.suppress(asyncio.QueueEmpty):
                        self._line_queue.get_nowait()
                await self._line_queue.put(line)

        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.error("Wi-SUN dispatcher stopped due to error: %s", exc)
            self._disconnected_event.set()
            self.status.state = ConnectionState.ERROR
            self.status.last_error = str(exc)
            self._fail_all_pending(exc)
            with contextlib.suppress(asyncio.QueueFull):
                self._line_queue.put_nowait(exc)

    def _fail_all_pending(self, exc: Exception) -> None:
        for fut in list(self._pending_echonet.values()):
            if not fut.done():
                fut.set_exception(exc)
        self._pending_echonet.clear()

    def _handle_erxudp(self, line: str) -> None:
        """Parse ERXUDP line and resolve matching pending ECHONET Lite request by TID."""
        cols = line.split()
        # Format: ERXUDP <src> <dst> <rport> <lport> <lladdr> <sec> <len> <data>
        if len(cols) < 9:
            logger.debug("Ignoring malformed ERXUDP line (cols=%d)", len(cols))
            return
        hex_payload = cols[8]
        try:
            raw_bytes = binascii.a2b_hex(hex_payload)
            frame = EchonetFrame.from_bytes(raw_bytes)
        except (binascii.Error, ValueError) as exc:
            logger.debug("Failed to parse ERXUDP ECHONET payload: %s", exc)
            return

        if not frame.seoj.startswith(EOJ_SMART_METER_PREFIX):
            return

        fut = self._pending_echonet.get(frame.tid)
        if fut and not fut.done() and frame.esv in (
            ESV_GET_RES,
            ESV_GET_SNA,
            ESV_SET_RES,
            ESV_SETC_SNA,
        ):
            fut.set_result(frame)
        else:
            logger.debug(
                "Received unsolicited/unmatched ECHONET frame: TID=0x%04X ESV=0x%02X",
                frame.tid,
                frame.esv,
            )

    async def _next_line(self, timeout: float = 10.0) -> str:
        try:
            item = await asyncio.wait_for(self._line_queue.get(), timeout=timeout)
        except asyncio.TimeoutError as exc:
            raise TimeoutError("Timed out waiting for Wi-SUN response") from exc
        if isinstance(item, Exception):
            raise item
        return item.decode("ascii", errors="replace").strip()

    async def _send_command(
        self,
        cmd: bytes,
        *,
        expect_ok: bool = True,
        timeout: float = 10.0,
        log_label: str | None = None,
    ) -> list[str]:
        """Send an SKSTACK-IP command and collect response lines until OK/FAIL."""
        self._clear_line_queue()
        if log_label:
            logger.debug("TX: %s", log_label)
        await self._transport.write(cmd)

        if not expect_ok:
            return []

        lines: list[str] = []
        deadline = asyncio.get_running_loop().time() + timeout
        while True:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                raise TimeoutError(f"Command timed out waiting for OK ({log_label or 'cmd'})")
            line = await self._next_line(timeout=remaining)
            lines.append(line)
            if line == "OK":
                return lines
            if line.startswith("FAIL"):
                raise WiSunError(f"Command failed ({log_label or 'cmd'}): {line}")

    async def connect(self, *, force_scan: bool = False) -> None:
        """Connect to the smart meter via RL7023 Stick-D/IPS."""
        async with self._cmd_lock:
            self.status.state = ConnectionState.INITIALIZING
            self._disconnected_event.clear()
            self._rate_limit_clear.set()
            self.status.rate_limited = False

            await self._stop_dispatcher()
            if self._transport.is_open:
                await self._transport.close()

            await self._transport.open()
            await self._start_dispatcher()

            # 1. Clean up any leftover PANA session (ignore FAIL if not connected)
            with contextlib.suppress(WiSunError, TimeoutError):
                await self._send_command(b"SKTERM\r\n", timeout=5.0, log_label="SKTERM")

            # 2. Query firmware version
            with contextlib.suppress(WiSunError, TimeoutError):
                lines = await self._send_command(b"SKVER\r\n", timeout=5.0, log_label="SKVER")
                for line in lines:
                    if line.startswith("EVER "):
                        self.status.firmware_version = line.split(" ", 1)[1].strip()

            # 3. Disable command echo-back to avoid parser desynchronization
            with contextlib.suppress(WiSunError, TimeoutError):
                await self._send_command(
                    b"SKSREG SFE 0\r\n", timeout=5.0, log_label="SKSREG SFE 0"
                )

            # 4. Ensure ASCII hex output mode for ERXUDP (RL7023 Stick-D/IPS is often fixed ASCII)
            await self._ensure_ascii_mode()

            # 5. Configure B-route credentials (NEVER log secret values)
            await self._send_command(
                f"SKSETPWD C {self._pwd}\r\n".encode("ascii"),
                timeout=5.0,
                log_label="SKSETPWD C ***",
            )
            await self._send_command(
                f"SKSETRBID {self._bid}\r\n".encode("ascii"),
                timeout=5.0,
                log_label="SKSETRBID ***",
            )

            # 6. Fast reconnect using cached scan info if available
            joined = False
            if (
                not force_scan
                and self._cached_channel
                and self._cached_pan_id
                and self._cached_ipv6
            ):
                logger.info("Attempting fast reconnect using cached Wi-SUN channel")
                try:
                    await self._join_meter(
                        self._cached_channel, self._cached_pan_id, self._cached_ipv6
                    )
                    joined = True
                except Exception as exc:
                    logger.warning("Fast reconnect failed (%s); falling back to full scan", exc)
                    self._cached_channel = None
                    self._cached_pan_id = None
                    self._cached_ipv6 = None

            if not joined:
                channel, pan_id, addr = await self._scan_meter()
                ipv6 = await self._resolve_ipv6(addr)
                await self._join_meter(channel, pan_id, ipv6)
                self._cached_channel = channel
                self._cached_pan_id = pan_id
                self._cached_ipv6 = ipv6

            self._disconnected_event.clear()
            self.status.state = ConnectionState.CONNECTED
            self.status.channel = self._cached_channel
            self.status.connected_since = datetime.now(timezone.utc)
            self.status.consecutive_errors = 0
            self.status.last_error = None
            logger.info("Wi-SUN Route-B PANA session established (channel=%s)", self.status.channel)

    async def _ensure_ascii_mode(self) -> None:
        try:
            lines = await self._send_command(b"ROPT\r\n", timeout=5.0, log_label="ROPT")
            for line in lines:
                if line.startswith("OK ") and line.strip().endswith("00"):
                    logger.info("Switching Wi-SUN ERXUDP output mode to ASCII hex (WOPT 01)")
                    await self._send_command(b"WOPT 01\r\n", timeout=5.0, log_label="WOPT 01")
                    return
        except (WiSunError, TimeoutError):
            # RL7023 Stick-D/IPS returns FAIL ER04 because ASCII hex mode is fixed
            logger.debug("ROPT/WOPT not supported by dongle; assuming ASCII hex mode")

    async def _scan_meter(self) -> tuple[str, str, str]:
        """Run SKSCAN with increasing duration (6..14) until EPANDESC is received."""
        self.status.state = ConnectionState.SCANNING
        for duration in range(6, 15):
            logger.info("Scanning for smart meter (duration=%d)", duration)
            await self._send_command(
                f"SKSCAN 2 FFFFFFFF {duration}\r\n".encode("ascii"),
                timeout=10.0,
                log_label=f"SKSCAN 2 FFFFFFFF {duration}",
            )

            channel: str | None = None
            pan_id: str | None = None
            addr: str | None = None
            in_epandesc = False

            deadline = asyncio.get_running_loop().time() + 120.0
            while True:
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    raise TimeoutError(f"SKSCAN duration={duration} timed out")
                line = await self._next_line(timeout=remaining)
                if line.startswith(f"EVENT {EVENT_SCAN_DONE}"):
                    break
                if line.startswith("EPANDESC"):
                    in_epandesc = True
                    continue
                if in_epandesc and ":" in line:
                    key, val = [p.strip() for p in line.split(":", 1)]
                    if key == "Channel":
                        channel = val
                    elif key == "Pan ID":
                        pan_id = val
                    elif key == "Addr":
                        addr = val
                    continue

            if channel and pan_id and addr:
                logger.info("Smart meter discovered on channel %s", channel)
                return channel, pan_id, addr

        raise WiSunError("Smart meter not found after full SKSCAN (duration 6..14)")

    async def _resolve_ipv6(self, addr: str) -> str:
        self._clear_line_queue()
        await self._transport.write(f"SKLL64 {addr}\r\n".encode("ascii"))
        deadline = asyncio.get_running_loop().time() + 5.0
        while True:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                raise TimeoutError("SKLL64 timed out")
            line = await self._next_line(timeout=remaining)
            if line.upper().startswith("FE80:"):
                return line

    async def _join_meter(self, channel: str, pan_id: str, ipv6: str) -> None:
        self.status.state = ConnectionState.JOINING
        await self._send_command(
            f"SKSREG S2 {channel}\r\n".encode("ascii"),
            timeout=5.0,
            log_label=f"SKSREG S2 {channel}",
        )
        await self._send_command(
            f"SKSREG S3 {pan_id}\r\n".encode("ascii"),
            timeout=5.0,
            log_label="SKSREG S3 ***",
        )
        await self._send_command(
            f"SKJOIN {ipv6}\r\n".encode("ascii"),
            timeout=10.0,
            log_label="SKJOIN ***",
        )

        deadline = asyncio.get_running_loop().time() + 45.0
        while True:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                raise TimeoutError("Timed out waiting for PANA connection (EVENT 25)")
            line = await self._next_line(timeout=remaining)
            if line.startswith(f"EVENT {EVENT_PANA_CONNECTED}"):
                return
            if line.startswith(f"EVENT {EVENT_PANA_FAIL}"):
                raise WiSunError("PANA authentication failed (EVENT 24)")

    async def disconnect(self) -> None:
        """Gracefully terminate PANA session and close serial port."""
        async with self._cmd_lock:
            if self._transport.is_open and self.status.state in (
                ConnectionState.CONNECTED,
                ConnectionState.RATE_LIMITED,
            ):
                with contextlib.suppress(Exception):
                    await self._send_command(b"SKTERM\r\n", timeout=5.0, log_label="SKTERM")
            await self._stop_dispatcher()
            await self._transport.close()
            self.status.state = ConnectionState.DISCONNECTED
            self._disconnected_event.set()

    async def _send_echonet(self, frame: EchonetFrame) -> EchonetFrame:
        """Send a single ECHONET Lite frame via SKSENDTO and await matching TID response."""
        if not self.is_connected or not self._cached_ipv6:
            raise WiSunError("Not connected to smart meter")

        # Wait if 920MHz duty-cycle limit (EVENT 32) is currently active
        if not self._rate_limit_clear.is_set():
            logger.info("Waiting for 920MHz duty-cycle limit to clear...")
            try:
                await asyncio.wait_for(self._rate_limit_clear.wait(), timeout=60.0)
            except asyncio.TimeoutError as exc:
                raise WiSunError("Timed out waiting for EVENT 33 rate-limit clear") from exc

        payload = frame.to_bytes()
        header = f"SKSENDTO 1 {self._cached_ipv6} 0E1A 1 {len(payload):04X} ".encode("ascii")
        cmd = header + payload + b"\r\n"

        loop = asyncio.get_running_loop()
        fut: asyncio.Future[EchonetFrame] = loop.create_future()
        self._pending_echonet[frame.tid] = fut

        try:
            async with self._cmd_lock:
                await self._send_command(
                    cmd,
                    expect_ok=True,
                    timeout=10.0,
                    log_label=f"SKSENDTO TID=0x{frame.tid:04X} len={len(payload)}",
                )
            return await asyncio.wait_for(fut, timeout=self._response_timeout)
        except asyncio.TimeoutError as exc:
            raise TimeoutError(
                f"ECHONET Lite response timeout (TID=0x{frame.tid:04X})"
            ) from exc
        finally:
            self._pending_echonet.pop(frame.tid, None)

    async def get_property(self, epc: int) -> bytes | None:
        """Request a single EPC via ECHONET Lite Get (0x62).

        Returns EDT bytes, or None if the meter responded with Get_SNA (0x52) or empty EDT.
        """
        frame = build_get_frame(self._next_tid(), [epc])
        resp = await self._send_echonet(frame)
        if resp.esv == ESV_GET_SNA:
            logger.debug("Meter returned Get_SNA (0x52) for EPC 0x%02X", epc)
            return None
        prop = resp.get_property(epc)
        if prop is None or prop.pdc == 0:
            return None
        return prop.edt

    async def set_property(self, epc: int, edt: bytes) -> bool:
        """Write a single EPC via ECHONET Lite SetC (0x61)."""
        frame = build_setc_frame(self._next_tid(), epc, edt)
        resp = await self._send_echonet(frame)
        return resp.esv == ESV_SET_RES

    def supports_get(self, epc: int) -> bool:
        return not self._supported_get_epcs or epc in self._supported_get_epcs

    def supports_set(self, epc: int) -> bool:
        return not self._supported_set_epcs or epc in self._supported_set_epcs

    async def load_device_info(self) -> MeterDeviceInfo:
        """Read property maps (0x9F/0x9E/0x9D) and cache static meter properties."""
        info = MeterDeviceInfo()

        # 1. Read Get/Set/Announce property maps first
        for map_epc, attr in (
            (EPC_GET_PROPERTY_MAP, "get"),
            (EPC_SET_PROPERTY_MAP, "set"),
            (EPC_ANNOUNCE_PROPERTY_MAP, "announce"),
        ):
            with contextlib.suppress(TimeoutError, WiSunError):
                edt = await self.get_property(map_epc)
                if edt:
                    epcs = parse_property_map(edt)
                    formatted = [format_epc(e) for e in epcs]
                    if attr == "get":
                        info.get_property_map = formatted
                        self._supported_get_epcs = set(epcs)
                    elif attr == "set":
                        info.set_property_map = formatted
                        self._supported_set_epcs = set(epcs)
                    else:
                        info.announce_property_map = formatted

        # 2. Read static/metadata properties supported by the meter
        static_epcs = [
            EPC_OPERATING_STATUS,
            EPC_INSTALLATION_LOCATION,
            EPC_STANDARD_VERSION,
            EPC_FAULT_STATUS,
            EPC_MANUFACTURER_CODE,
            EPC_BUSINESS_FACILITY_CODE,
            EPC_PRODUCT_CODE,
            EPC_COEFFICIENT,
            EPC_EFFECTIVE_DIGITS,
            EPC_CUMULATIVE_UNIT,
        ]
        for epc in static_epcs:
            if not self.supports_get(epc):
                continue
            try:
                edt = await self.get_property(epc)
            except TimeoutError:
                logger.warning("Timed out reading static EPC 0x%02X", epc)
                continue
            if edt is None:
                continue

            if epc == EPC_OPERATING_STATUS:
                info.operating_status = decode_operating_status(edt)
            elif epc == EPC_INSTALLATION_LOCATION:
                info.installation_location = f"0x{edt.hex().upper()}"
            elif epc == EPC_STANDARD_VERSION:
                info.standard_version = decode_standard_version(edt)
            elif epc == EPC_FAULT_STATUS:
                info.fault_status = decode_fault_status(edt)
            elif epc == EPC_MANUFACTURER_CODE:
                info.manufacturer_code = edt.hex().upper()
            elif epc == EPC_BUSINESS_FACILITY_CODE:
                info.business_facility_code = edt.hex().upper()
            elif epc == EPC_PRODUCT_CODE:
                info.product_code = decode_ascii_field(edt)
            elif epc == EPC_COEFFICIENT:
                info.coefficient = decode_coefficient(edt)
            elif epc == EPC_EFFECTIVE_DIGITS:
                info.effective_digits = decode_effective_digits(edt)
            elif epc == EPC_CUMULATIVE_UNIT:
                unit = decode_cumulative_unit(edt)
                if unit:
                    info.unit_code, info.unit_kwh = unit

        # Ensure unit_kwh is available for cumulative calculations
        if info.unit_kwh is None:
            edt = await self.get_property(EPC_CUMULATIVE_UNIT)
            if edt:
                unit = decode_cumulative_unit(edt)
                if unit:
                    info.unit_code, info.unit_kwh = unit

        self.device_info = info
        logger.info(
            "Loaded meter info: coeff=%d, unit=%s kWh, supported_get=%d EPCs",
            info.coefficient,
            info.unit_kwh,
            len(info.get_property_map),
        )
        return info

    async def poll_realtime(self, previous: SmartMeterReading | None = None) -> SmartMeterReading:
        """Poll real-time properties (0xE7, 0xE8, 0xE0, 0xE3)."""
        coeff = self.device_info.coefficient
        unit = self.device_info.unit_kwh or 0.1
        raw_props: dict[str, Any] = dict(previous.raw_properties) if previous else {}

        reading = SmartMeterReading(
            timestamp=datetime.now(timezone.utc),
            fixed_time_normal=previous.fixed_time_normal if previous else None,
            fixed_time_reverse=previous.fixed_time_reverse if previous else None,
            raw_properties=raw_props,
        )

        success_count = 0

        if self.supports_get(EPC_INSTANTANEOUS_POWER):
            edt = await self.get_property(EPC_INSTANTANEOUS_POWER)
            if edt is not None:
                val = decode_instantaneous_power(edt)
                reading.instantaneous_power_w = val
                raw_props[format_epc(EPC_INSTANTANEOUS_POWER)] = summarize_raw_property(
                    EPC_INSTANTANEOUS_POWER, edt, val
                )
                success_count += 1

        if self.supports_get(EPC_INSTANTANEOUS_CURRENT):
            edt = await self.get_property(EPC_INSTANTANEOUS_CURRENT)
            if edt is not None:
                r_a, t_a = decode_instantaneous_current(edt)
                reading.instantaneous_current_r_a = r_a
                reading.instantaneous_current_t_a = t_a
                raw_props[format_epc(EPC_INSTANTANEOUS_CURRENT)] = summarize_raw_property(
                    EPC_INSTANTANEOUS_CURRENT, edt, {"r_phase_a": r_a, "t_phase_a": t_a}
                )
                success_count += 1

        if self.supports_get(EPC_CUMULATIVE_NORMAL):
            edt = await self.get_property(EPC_CUMULATIVE_NORMAL)
            if edt is not None:
                _, kwh = decode_cumulative_energy(edt, coeff, unit)
                reading.cumulative_normal_kwh = kwh
                raw_props[format_epc(EPC_CUMULATIVE_NORMAL)] = summarize_raw_property(
                    EPC_CUMULATIVE_NORMAL, edt, kwh
                )
                success_count += 1

        if self.supports_get(EPC_CUMULATIVE_REVERSE):
            edt = await self.get_property(EPC_CUMULATIVE_REVERSE)
            if edt is not None:
                _, kwh = decode_cumulative_energy(edt, coeff, unit)
                reading.cumulative_reverse_kwh = kwh
                raw_props[format_epc(EPC_CUMULATIVE_REVERSE)] = summarize_raw_property(
                    EPC_CUMULATIVE_REVERSE, edt, kwh
                )
                success_count += 1

        if success_count == 0:
            raise WiSunError("Failed to read any real-time property from smart meter")

        self.status.last_poll_at = reading.timestamp
        self.status.total_polls += 1
        self.status.consecutive_errors = 0
        return reading

    async def poll_fixed_time(self, reading: SmartMeterReading) -> SmartMeterReading:
        """Poll fixed-time 30-min cumulative energy (0xEA, 0xEB)."""
        coeff = self.device_info.coefficient
        unit = self.device_info.unit_kwh or 0.1

        if self.supports_get(EPC_FIXED_TIME_NORMAL):
            with contextlib.suppress(TimeoutError):
                edt = await self.get_property(EPC_FIXED_TIME_NORMAL)
                if edt is not None:
                    val = decode_fixed_time_energy(edt, coeff, unit)
                    reading.fixed_time_normal = val
                    reading.raw_properties[format_epc(EPC_FIXED_TIME_NORMAL)] = (
                        summarize_raw_property(
                            EPC_FIXED_TIME_NORMAL, edt, val.model_dump() if val else None
                        )
                    )

        if self.supports_get(EPC_FIXED_TIME_REVERSE):
            with contextlib.suppress(TimeoutError):
                edt = await self.get_property(EPC_FIXED_TIME_REVERSE)
                if edt is not None:
                    val = decode_fixed_time_energy(edt, coeff, unit)
                    reading.fixed_time_reverse = val
                    reading.raw_properties[format_epc(EPC_FIXED_TIME_REVERSE)] = (
                        summarize_raw_property(
                            EPC_FIXED_TIME_REVERSE, edt, val.model_dump() if val else None
                        )
                    )

        return reading

    async def poll_history1(
        self, day_offset: int = 0
    ) -> tuple[HistoryDayRecord | None, HistoryDayRecord | None]:
        """Set 0xE5 (day_offset) and read 0xE2 (normal) and 0xE4 (reverse)."""
        if not self.supports_set(EPC_HISTORY1_DAY):
            return None, None
        coeff = self.device_info.coefficient
        unit = self.device_info.unit_kwh or 0.1

        ok = await self.set_property(EPC_HISTORY1_DAY, encode_history1_day(day_offset))
        if not ok:
            logger.warning("Meter rejected SetC for EPC 0xE5 (day_offset=%d)", day_offset)
            return None, None

        normal_rec: HistoryDayRecord | None = None
        reverse_rec: HistoryDayRecord | None = None

        if self.supports_get(EPC_HISTORY1_NORMAL):
            with contextlib.suppress(TimeoutError):
                edt = await self.get_property(EPC_HISTORY1_NORMAL)
                if edt:
                    normal_rec = decode_history1(edt, coeff, unit)

        if self.supports_get(EPC_HISTORY1_REVERSE):
            with contextlib.suppress(TimeoutError):
                edt = await self.get_property(EPC_HISTORY1_REVERSE)
                if edt:
                    reverse_rec = decode_history1(edt, coeff, unit)

        return normal_rec, reverse_rec

    async def poll_history2(
        self, start_dt: datetime, count: int = 12
    ) -> History2Record | None:
        """Set 0xED and read 0xEC if supported by the smart meter."""
        if not (self.supports_set(EPC_HISTORY2_DAY) and self.supports_get(EPC_HISTORY2)):
            return None
        coeff = self.device_info.coefficient
        unit = self.device_info.unit_kwh or 0.1

        ok = await self.set_property(EPC_HISTORY2_DAY, encode_history2_day(start_dt, count))
        if not ok:
            return None

        edt = await self.get_property(EPC_HISTORY2)
        if not edt:
            return None
        return decode_history2(edt, coeff, unit)
