"""ECHONET Lite Low-Voltage Smart Electric Energy Meter (Class 0x0288) specification parser."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.models import FixedTimeEnergy, History2Record, History2Slot, HistoryDayRecord

# Superclass common EPCs
EPC_OPERATING_STATUS = 0x80
EPC_INSTALLATION_LOCATION = 0x81
EPC_STANDARD_VERSION = 0x82
EPC_FAULT_STATUS = 0x88
EPC_MANUFACTURER_CODE = 0x8A
EPC_BUSINESS_FACILITY_CODE = 0x8B
EPC_PRODUCT_CODE = 0x8C
EPC_ANNOUNCE_PROPERTY_MAP = 0x9D
EPC_SET_PROPERTY_MAP = 0x9E
EPC_GET_PROPERTY_MAP = 0x9F

# Low-voltage smart electric energy meter (0x0288) EPCs
EPC_COEFFICIENT = 0xD3
EPC_EFFECTIVE_DIGITS = 0xD7
EPC_CUMULATIVE_NORMAL = 0xE0
EPC_CUMULATIVE_UNIT = 0xE1
EPC_HISTORY1_NORMAL = 0xE2
EPC_CUMULATIVE_REVERSE = 0xE3
EPC_HISTORY1_REVERSE = 0xE4
EPC_HISTORY1_DAY = 0xE5
EPC_INSTANTANEOUS_POWER = 0xE7
EPC_INSTANTANEOUS_CURRENT = 0xE8
EPC_FIXED_TIME_NORMAL = 0xEA
EPC_FIXED_TIME_REVERSE = 0xEB
EPC_HISTORY2 = 0xEC
EPC_HISTORY2_DAY = 0xED

# ECHONET Lite Appendix invalid/missing sentinel values
INVALID_CUMULATIVE = 0xFFFFFFFE
INVALID_INSTANTANEOUS_POWER = 0x7FFFFFFE
INVALID_INSTANTANEOUS_CURRENT = 0x7FFE

# 0xE1 積算電力量単位マッピング [kWh]
UNIT_KWH_MAP: dict[int, float] = {
    0x00: 1.0,
    0x01: 0.1,
    0x02: 0.01,
    0x03: 0.001,
    0x04: 0.0001,
    0x0A: 10.0,
    0x0B: 100.0,
    0x0C: 1000.0,
    0x0D: 10000.0,
}

EPC_NAMES_JA: dict[int, str] = {
    EPC_OPERATING_STATUS: "動作状態",
    EPC_INSTALLATION_LOCATION: "設置場所",
    EPC_STANDARD_VERSION: "規格Version情報",
    EPC_FAULT_STATUS: "異常発生状態",
    EPC_MANUFACTURER_CODE: "メーカコード",
    EPC_BUSINESS_FACILITY_CODE: "事業場コード",
    EPC_PRODUCT_CODE: "商品コード",
    EPC_ANNOUNCE_PROPERTY_MAP: "状変アナウンスプロパティマップ",
    EPC_SET_PROPERTY_MAP: "Setプロパティマップ",
    EPC_GET_PROPERTY_MAP: "Getプロパティマップ",
    EPC_COEFFICIENT: "係数",
    EPC_EFFECTIVE_DIGITS: "積算電力量有効桁数",
    EPC_CUMULATIVE_NORMAL: "積算電力量計測値（正方向）",
    EPC_CUMULATIVE_UNIT: "積算電力量単位",
    EPC_HISTORY1_NORMAL: "積算電力量計測値履歴1（正方向）",
    EPC_CUMULATIVE_REVERSE: "積算電力量計測値（逆方向）",
    EPC_HISTORY1_REVERSE: "積算電力量計測値履歴1（逆方向）",
    EPC_HISTORY1_DAY: "積算履歴収集日1",
    EPC_INSTANTANEOUS_POWER: "瞬時電力計測値",
    EPC_INSTANTANEOUS_CURRENT: "瞬時電流計測値",
    EPC_FIXED_TIME_NORMAL: "定時積算電力量（正方向）",
    EPC_FIXED_TIME_REVERSE: "定時積算電力量（逆方向）",
    EPC_HISTORY2: "積算電力量計測値履歴2（正・逆方向）",
    EPC_HISTORY2_DAY: "積算履歴収集日2",
}


def parse_property_map(edt: bytes) -> list[int]:
    """Decode ECHONET Lite property map (0x9D / 0x9E / 0x9F).

    - count < 16: edt[1:1+count] are literal EPC bytes.
    - count >= 16: edt[1:17] is a 16-byte bitmap where byte index i (0..15)
      is the low nibble and bit b (0..7) corresponds to high nibble (b + 8).
    """
    if not edt:
        return []
    count = edt[0]
    if count < 16:
        return sorted(edt[1 : 1 + count])

    if len(edt) < 17:
        return []
    epcs: list[int] = []
    bitmap = edt[1:17]
    for low_nibble, byte_val in enumerate(bitmap):
        for bit in range(8):
            if byte_val & (1 << bit):
                high_nibble = bit + 8
                epcs.append((high_nibble << 4) | low_nibble)
    return sorted(epcs)


def decode_operating_status(edt: bytes) -> str | None:
    if len(edt) != 1:
        return None
    if edt[0] == 0x30:
        return "ON"
    if edt[0] == 0x31:
        return "OFF"
    return f"0x{edt[0]:02X}"


def decode_fault_status(edt: bytes) -> str | None:
    if len(edt) != 1:
        return None
    if edt[0] == 0x41:
        return "fault"
    if edt[0] == 0x42:
        return "normal"
    return f"0x{edt[0]:02X}"


def decode_standard_version(edt: bytes) -> str | None:
    if len(edt) != 4:
        return None
    release = chr(edt[2]) if 0x20 <= edt[2] <= 0x7E else f"0x{edt[2]:02X}"
    return f"Release {release} (rev {edt[3]})"


def decode_ascii_field(edt: bytes) -> str | None:
    if not edt:
        return None
    text = edt.rstrip(b"\x00").decode("ascii", errors="replace").strip()
    return text or None


def decode_coefficient(edt: bytes) -> int:
    """Decode EPC 0xD3 (coefficient). Returns 1 if empty/unsupported per spec."""
    if not edt:
        return 1
    val = int.from_bytes(edt, "big")
    return val if val >= 1 else 1


def decode_effective_digits(edt: bytes) -> int | None:
    if len(edt) != 1:
        return None
    return edt[0]


def decode_cumulative_unit(edt: bytes) -> tuple[int, float] | None:
    """Decode EPC 0xE1 -> (raw_code, kwh_multiplier)."""
    if len(edt) != 1:
        return None
    code = edt[0]
    multiplier = UNIT_KWH_MAP.get(code)
    if multiplier is None:
        return None
    return code, multiplier


def decode_cumulative_energy(
    edt: bytes, coefficient: int, unit_kwh: float
) -> tuple[int | None, float | None]:
    """Decode EPC 0xE0 / 0xE3 (4-byte unsigned cumulative energy).

    Returns (raw_value, kwh). Returns (None, None) on sentinel 0xFFFFFFFE.
    """
    if len(edt) != 4:
        return None, None
    raw = int.from_bytes(edt, "big", signed=False)
    if raw == INVALID_CUMULATIVE:
        return None, None
    kwh = round(raw * coefficient * unit_kwh, 6)
    return raw, kwh


def decode_instantaneous_power(edt: bytes) -> int | None:
    """Decode EPC 0xE7 (4-byte signed W). Returns None on sentinel 0x7FFFFFFE."""
    if len(edt) != 4:
        return None
    val = int.from_bytes(edt, "big", signed=True)
    if val == INVALID_INSTANTANEOUS_POWER:
        return None
    return val


def decode_instantaneous_current(edt: bytes) -> tuple[float | None, float | None]:
    """Decode EPC 0xE8 (R-phase 2B signed, T-phase 2B signed, unit 0.1A).

    Returns (r_phase_a, t_phase_a). Sentinel 0x7FFE becomes None.
    """
    if len(edt) != 4:
        return None, None
    r_raw = int.from_bytes(edt[0:2], "big", signed=True)
    t_raw = int.from_bytes(edt[2:4], "big", signed=True)
    r_val = None if r_raw == INVALID_INSTANTANEOUS_CURRENT else round(r_raw * 0.1, 2)
    t_val = None if t_raw == INVALID_INSTANTANEOUS_CURRENT else round(t_raw * 0.1, 2)
    return r_val, t_val


def decode_fixed_time_energy(
    edt: bytes, coefficient: int, unit_kwh: float
) -> FixedTimeEnergy | None:
    """Decode EPC 0xEA / 0xEB (11 bytes: YYYY MM DD hh mm ss + 4B energy)."""
    if len(edt) != 11:
        return None
    year = int.from_bytes(edt[0:2], "big")
    month, day, hour, minute, second = edt[2], edt[3], edt[4], edt[5], edt[6]
    timestamp: str | None = None
    if year != 0xFFFF and 1 <= month <= 12 and 1 <= day <= 31:
        timestamp = f"{year:04d}-{month:02d}-{day:02d}T{hour:02d}:{minute:02d}:{second:02d}"

    raw, kwh = decode_cumulative_energy(edt[7:11], coefficient, unit_kwh)
    return FixedTimeEnergy(timestamp=timestamp, raw_value=raw, kwh=kwh)


def decode_history1(
    edt: bytes, coefficient: int, unit_kwh: float
) -> HistoryDayRecord | None:
    """Decode EPC 0xE2 / 0xE4 (2B day offset + 48 x 4B cumulative values)."""
    if len(edt) < 6:
        return None
    day_offset = int.from_bytes(edt[0:2], "big")
    slots: list[float | None] = []
    payload = edt[2:]
    num_slots = len(payload) // 4
    for i in range(num_slots):
        _, kwh = decode_cumulative_energy(
            payload[i * 4 : (i + 1) * 4], coefficient, unit_kwh
        )
        slots.append(kwh)
    return HistoryDayRecord(
        day_offset=day_offset,
        slots_kwh=slots,
        updated_at=datetime.now(timezone.utc),
    )


def decode_history2(
    edt: bytes, coefficient: int, unit_kwh: float
) -> History2Record | None:
    """Decode EPC 0xEC (7B header: YYYY MM DD hh mm count + count x 8B)."""
    if len(edt) < 7:
        return None
    year = int.from_bytes(edt[0:2], "big")
    month, day, hour, minute, count = edt[2], edt[3], edt[4], edt[5], edt[6]
    start_ts: str | None = None
    if year != 0xFFFF and 1 <= month <= 12 and 1 <= day <= 31:
        start_ts = f"{year:04d}-{month:02d}-{day:02d}T{hour:02d}:{minute:02d}:00"

    slots: list[History2Slot] = []
    idx = 7
    for _ in range(count):
        if idx + 8 > len(edt):
            break
        _, norm_kwh = decode_cumulative_energy(edt[idx : idx + 4], coefficient, unit_kwh)
        _, rev_kwh = decode_cumulative_energy(
            edt[idx + 4 : idx + 8], coefficient, unit_kwh
        )
        slots.append(History2Slot(normal_kwh=norm_kwh, reverse_kwh=rev_kwh))
        idx += 8

    return History2Record(
        start_timestamp=start_ts,
        count=len(slots),
        slots=slots,
        updated_at=datetime.now(timezone.utc),
    )


def encode_history1_day(day_offset: int) -> bytes:
    """Encode EPC 0xE5 (0..99 days ago)."""
    if not 0 <= day_offset <= 99:
        raise ValueError("day_offset must be between 0 and 99")
    return bytes([day_offset])


def encode_history2_day(dt: datetime, count: int = 12) -> bytes:
    """Encode EPC 0xED (YYYY MM DD hh mm count)."""
    if not 1 <= count <= 12:
        raise ValueError("count must be between 1 and 12")
    return (
        dt.year.to_bytes(2, "big")
        + bytes([dt.month, dt.day, dt.hour, dt.minute, count])
    )


def format_epc(epc: int) -> str:
    return f"0x{epc:02X}"


def summarize_raw_property(epc: int, edt: bytes, decoded: Any) -> dict[str, Any]:
    return {
        "epc": format_epc(epc),
        "name": EPC_NAMES_JA.get(epc, f"Unknown (0x{epc:02X})"),
        "hex": edt.hex().upper(),
        "value": decoded,
    }
