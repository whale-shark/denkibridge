"""Tests for RL7023 Wi-SUN client using a fake in-memory LineTransport."""

from __future__ import annotations

import asyncio

import pytest

from app.echonet.frame import (
    EOJ_CONTROLLER,
    EOJ_SMART_METER,
    ESV_GET_RES,
    EchonetFrame,
    EchonetProperty,
)
from app.echonet.smart_meter import (
    EPC_COEFFICIENT,
    EPC_CUMULATIVE_NORMAL,
    EPC_CUMULATIVE_UNIT,
    EPC_INSTANTANEOUS_POWER,
)
from app.models import ConnectionState
from app.wisun.rl7023 import RL7023Client
from app.wisun.transport import LineTransport

# RFC 3849 / documentation-only dummy IPv6 and MAC addresses
DUMMY_IPV6 = "FE80:0000:0000:0000:021D:1290:0000:0001"
DUMMY_SELF_IPV6 = "FE80:0000:0000:0000:021D:1290:0000:0002"
DUMMY_ADDR = "001D129000000001"


class FakeRL7023Transport(LineTransport):
    """Simulates RL7023 Stick-D/IPS responses (including ROPT ER04 and ERXUDP)."""

    def __init__(self) -> None:
        self._open = False
        self._rx: asyncio.Queue[bytes] = asyncio.Queue()
        self.sent_commands: list[bytes] = []
        self.property_values: dict[int, bytes] = {
            EPC_COEFFICIENT: (1).to_bytes(4, "big"),
            EPC_CUMULATIVE_UNIT: b"\x01",
            EPC_CUMULATIVE_NORMAL: (2500).to_bytes(4, "big"),
            EPC_INSTANTANEOUS_POWER: (840).to_bytes(4, "big", signed=True),
        }

    @property
    def is_open(self) -> bool:
        return self._open

    async def open(self) -> None:
        self._open = True

    async def close(self) -> None:
        self._open = False

    def inject_line(self, line: str) -> None:
        self._rx.put_nowait(line.encode("ascii"))

    async def write(self, data: bytes) -> None:
        self.sent_commands.append(data)
        if data.startswith(b"SKTERM"):
            self.inject_line("FAIL ER10")
        elif data.startswith(b"SKVER"):
            self.inject_line("EVER 1.2.10")
            self.inject_line("OK")
        elif data.startswith(b"SKSREG"):
            self.inject_line("OK")
        elif data.startswith(b"ROPT"):
            # RL7023 Stick-D/IPS returns ER04 because ASCII hex mode is fixed
            self.inject_line("FAIL ER04")
        elif data.startswith(b"SKSETPWD") or data.startswith(b"SKSETRBID"):
            self.inject_line("OK")
        elif data.startswith(b"SKSCAN"):
            self.inject_line("OK")
            self.inject_line("EPANDESC")
            self.inject_line("  Channel:21")
            self.inject_line("  Channel Page:09")
            self.inject_line("  Pan ID:1234")
            self.inject_line(f"  Addr:{DUMMY_ADDR}")
            self.inject_line("EVENT 22 FE80:0000:0000:0000:021D:1290:0000:0002")
        elif data.startswith(b"SKLL64"):
            self.inject_line(DUMMY_IPV6)
        elif data.startswith(b"SKJOIN"):
            self.inject_line("OK")
            self.inject_line(f"EVENT 25 {DUMMY_IPV6}")
        elif data.startswith(b"SKSENDTO"):
            self.inject_line("OK")
            self.inject_line(f"EVENT 21 {DUMMY_IPV6} 00")
            # Extract binary ECHONET Lite payload after 6th space
            parts = data[:-2].split(b" ", 6)
            req = EchonetFrame.from_bytes(parts[6])
            epc = req.properties[0].epc
            edt = self.property_values.get(epc, b"")
            resp = EchonetFrame(
                tid=req.tid,
                seoj=EOJ_SMART_METER,
                deoj=EOJ_CONTROLLER,
                esv=ESV_GET_RES,
                properties=[EchonetProperty(epc=epc, edt=edt)],
            )
            hex_body = resp.to_bytes().hex().upper()
            self.inject_line(
                f"ERXUDP {DUMMY_IPV6} {DUMMY_SELF_IPV6} 0E1A 0E1A {DUMMY_ADDR} 1 {len(resp.to_bytes()):04X} {hex_body}"
            )

    async def readline(self, timeout: float | None = None) -> bytes:
        return await asyncio.wait_for(self._rx.get(), timeout=timeout)


@pytest.mark.asyncio
async def test_rl7023_connect_poll_and_disconnect_events() -> None:
    transport = FakeRL7023Transport()
    client = RL7023Client(
        bid="00000000000000000000000000000000",
        pwd="DUMMYPASS123",
        transport=transport,
        response_timeout=3.0,
    )

    await client.connect()
    assert client.is_connected
    assert client.status.firmware_version == "1.2.10"
    assert client.status.channel == "21"

    await client.load_device_info()
    assert client.device_info.coefficient == 1
    assert client.device_info.unit_kwh == 0.1

    reading = await client.poll_realtime()
    assert reading.instantaneous_power_w == 840
    assert reading.cumulative_normal_kwh == 250.0

    # Simulate 920MHz duty-cycle rate limit (EVENT 32 -> EVENT 33)
    transport.inject_line(f"EVENT 32 {DUMMY_IPV6}")
    await asyncio.sleep(0.05)
    assert client.status.rate_limited is True
    assert client.status.state == ConnectionState.RATE_LIMITED

    transport.inject_line(f"EVENT 33 {DUMMY_IPV6}")
    await asyncio.sleep(0.05)
    assert client.status.rate_limited is False
    assert client.status.state == ConnectionState.CONNECTED

    # Simulate PANA session expiration (EVENT 27)
    transport.inject_line(f"EVENT 27 {DUMMY_IPV6}")
    await asyncio.sleep(0.05)
    assert client.is_connected is False
    assert client.status.state == ConnectionState.DISCONNECTED

    await client.disconnect()


@pytest.mark.asyncio
async def test_rl7023_ignores_stale_event27_during_connect() -> None:
    """Stale EVENT 27 emitted during SKTERM/SKJOIN must not break the newly established session."""

    class StaleEvent27Transport(FakeRL7023Transport):
        async def write(self, data: bytes) -> None:
            if data.startswith(b"SKTERM"):
                self.sent_commands.append(data)
                self.inject_line(f"EVENT 27 {DUMMY_IPV6}")
                self.inject_line("OK")
                return
            if data.startswith(b"SKJOIN"):
                self.sent_commands.append(data)
                self.inject_line("OK")
                self.inject_line(f"EVENT 27 {DUMMY_IPV6}")
                self.inject_line(f"EVENT 25 {DUMMY_IPV6}")
                return
            await super().write(data)

    transport = StaleEvent27Transport()
    client = RL7023Client(
        bid="00000000000000000000000000000000",
        pwd="DUMMYPASS123",
        transport=transport,
        response_timeout=3.0,
    )

    await client.connect()
    assert client.is_connected is True
    assert client.status.state == ConnectionState.CONNECTED

    await client.load_device_info()
    reading = await client.poll_realtime()
    assert reading.instantaneous_power_w == 840

    await client.disconnect()
