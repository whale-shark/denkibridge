"""Simulator / mock Wi-SUN client for standalone testing without physical dongle."""

from __future__ import annotations

import logging
import math
import random
from datetime import datetime, timezone

from app.echonet.smart_meter import (
    EPC_CUMULATIVE_NORMAL,
    EPC_CUMULATIVE_REVERSE,
    EPC_FIXED_TIME_NORMAL,
    EPC_FIXED_TIME_REVERSE,
    EPC_INSTANTANEOUS_CURRENT,
    EPC_INSTANTANEOUS_POWER,
    format_epc,
    summarize_raw_property,
)
from app.models import (
    ConnectionState,
    FixedTimeEnergy,
    History2Record,
    History2Slot,
    HistoryDayRecord,
    MeterDeviceInfo,
    SmartMeterReading,
    WiSunStatus,
)

logger = logging.getLogger(__name__)


class MockSmartMeterClient:
    """Realistic in-memory smart meter simulator (uses strictly dummy data)."""

    def __init__(self) -> None:
        self.status = WiSunStatus(state=ConnectionState.DISCONNECTED, mock_mode=True)
        self.device_info = MeterDeviceInfo()
        self._cumulative_normal_kwh = 1234.5
        self._cumulative_reverse_kwh = 56.2
        self._tick = 0

    @property
    def is_connected(self) -> bool:
        return self.status.state == ConnectionState.CONNECTED

    async def connect(self, *, force_scan: bool = False) -> None:
        logger.info("Connecting to simulated smart meter (mock mode)")
        self.status.state = ConnectionState.CONNECTED
        self.status.firmware_version = "SIM-1.0.0"
        self.status.channel = "21"
        self.status.connected_since = datetime.now(timezone.utc)
        self.status.consecutive_errors = 0
        self.status.last_error = None

    async def disconnect(self) -> None:
        self.status.state = ConnectionState.DISCONNECTED

    async def load_device_info(self) -> MeterDeviceInfo:
        self.device_info = MeterDeviceInfo(
            operating_status="ON",
            installation_location="0x00",
            standard_version="Release R (rev 0)",
            fault_status="normal",
            manufacturer_code="000000",
            business_facility_code="000000",
            product_code="SIM-METER-01",
            coefficient=1,
            effective_digits=6,
            unit_code=0x01,
            unit_kwh=0.1,
            get_property_map=[
                "0x80",
                "0x81",
                "0x82",
                "0x88",
                "0x8A",
                "0x8B",
                "0x8C",
                "0x9D",
                "0x9E",
                "0x9F",
                "0xD3",
                "0xD7",
                "0xE0",
                "0xE1",
                "0xE2",
                "0xE3",
                "0xE4",
                "0xE5",
                "0xE7",
                "0xE8",
                "0xEA",
                "0xEB",
                "0xEC",
                "0xED",
            ],
            set_property_map=["0xE5", "0xED"],
            announce_property_map=["0x80", "0x88"],
        )
        return self.device_info

    async def poll_realtime(self, previous: SmartMeterReading | None = None) -> SmartMeterReading:
        self._tick += 1
        now = datetime.now(timezone.utc)
        # Smooth realistic household load curve (350W .. 1450W)
        base_w = 780 + 420 * math.sin(self._tick * 0.4) + random.randint(-45, 45)
        power_w = int(round(base_w))
        r_a = round(max(0.2, (power_w / 200.0) * 0.55 + random.uniform(-0.2, 0.2)), 1)
        t_a = round(max(0.2, (power_w / 200.0) * 0.45 + random.uniform(-0.2, 0.2)), 1)

        self._cumulative_normal_kwh = round(self._cumulative_normal_kwh + max(0.01, power_w / 60000.0), 2)
        self._cumulative_reverse_kwh = round(self._cumulative_reverse_kwh + 0.0, 2)

        raw_props = dict(previous.raw_properties) if previous else {}
        raw_props[format_epc(EPC_INSTANTANEOUS_POWER)] = summarize_raw_property(
            EPC_INSTANTANEOUS_POWER, power_w.to_bytes(4, "big", signed=True), power_w
        )
        r_raw = int(round(r_a * 10)).to_bytes(2, "big", signed=True)
        t_raw = int(round(t_a * 10)).to_bytes(2, "big", signed=True)
        raw_props[format_epc(EPC_INSTANTANEOUS_CURRENT)] = summarize_raw_property(
            EPC_INSTANTANEOUS_CURRENT, r_raw + t_raw, {"r_phase_a": r_a, "t_phase_a": t_a}
        )
        raw_props[format_epc(EPC_CUMULATIVE_NORMAL)] = summarize_raw_property(
            EPC_CUMULATIVE_NORMAL,
            int(round(self._cumulative_normal_kwh * 10)).to_bytes(4, "big"),
            self._cumulative_normal_kwh,
        )
        raw_props[format_epc(EPC_CUMULATIVE_REVERSE)] = summarize_raw_property(
            EPC_CUMULATIVE_REVERSE,
            int(round(self._cumulative_reverse_kwh * 10)).to_bytes(4, "big"),
            self._cumulative_reverse_kwh,
        )

        reading = SmartMeterReading(
            timestamp=now,
            instantaneous_power_w=power_w,
            instantaneous_current_r_a=r_a,
            instantaneous_current_t_a=t_a,
            cumulative_normal_kwh=self._cumulative_normal_kwh,
            cumulative_reverse_kwh=self._cumulative_reverse_kwh,
            fixed_time_normal=previous.fixed_time_normal if previous else None,
            fixed_time_reverse=previous.fixed_time_reverse if previous else None,
            raw_properties=raw_props,
        )
        self.status.last_poll_at = now
        self.status.total_polls += 1
        return reading

    async def poll_fixed_time(self, reading: SmartMeterReading) -> SmartMeterReading:
        now = datetime.now(timezone.utc)
        minute = 30 if now.minute >= 30 else 0
        slot_ts = now.replace(minute=minute, second=0, microsecond=0).strftime("%Y-%m-%dT%H:%M:%S")
        reading.fixed_time_normal = FixedTimeEnergy(
            timestamp=slot_ts,
            raw_value=int(round(self._cumulative_normal_kwh * 10)),
            kwh=self._cumulative_normal_kwh,
        )
        reading.fixed_time_reverse = FixedTimeEnergy(
            timestamp=slot_ts,
            raw_value=int(round(self._cumulative_reverse_kwh * 10)),
            kwh=self._cumulative_reverse_kwh,
        )
        reading.raw_properties[format_epc(EPC_FIXED_TIME_NORMAL)] = summarize_raw_property(
            EPC_FIXED_TIME_NORMAL, b"\x00" * 11, reading.fixed_time_normal.model_dump()
        )
        reading.raw_properties[format_epc(EPC_FIXED_TIME_REVERSE)] = summarize_raw_property(
            EPC_FIXED_TIME_REVERSE, b"\x00" * 11, reading.fixed_time_reverse.model_dump()
        )
        return reading

    async def poll_history1(
        self, day_offset: int = 0
    ) -> tuple[HistoryDayRecord | None, HistoryDayRecord | None]:
        now = datetime.now(timezone.utc)
        base_norm = max(0.0, self._cumulative_normal_kwh - (day_offset + 1) * 14.0)
        base_rev = max(0.0, self._cumulative_reverse_kwh - (day_offset + 1) * 0.5)
        slots_norm: list[float | None] = []
        slots_rev: list[float | None] = []
        current_slot = now.hour * 2 + (1 if now.minute >= 30 else 0)

        acc_n = base_norm
        acc_r = base_rev
        for i in range(48):
            if day_offset == 0 and i > current_slot:
                slots_norm.append(None)
                slots_rev.append(None)
                continue
            delta_n = round(0.18 + 0.25 * max(0.0, math.sin((i - 14) / 7.0)), 2)
            acc_n = round(acc_n + delta_n, 2)
            acc_r = round(acc_r + (0.04 if 20 <= i <= 30 else 0.0), 2)
            slots_norm.append(acc_n)
            slots_rev.append(acc_r)

        return (
            HistoryDayRecord(day_offset=day_offset, slots_kwh=slots_norm, updated_at=now),
            HistoryDayRecord(day_offset=day_offset, slots_kwh=slots_rev, updated_at=now),
        )

    async def poll_history2(
        self, start_dt: datetime, count: int = 12
    ) -> History2Record | None:
        now = datetime.now(timezone.utc)
        slots = [
            History2Slot(
                normal_kwh=round(self._cumulative_normal_kwh - (count - i) * 0.3, 2),
                reverse_kwh=self._cumulative_reverse_kwh,
            )
            for i in range(count)
        ]
        return History2Record(
            start_timestamp=start_dt.strftime("%Y-%m-%dT%H:%M:00"),
            count=len(slots),
            slots=slots,
            updated_at=now,
        )
