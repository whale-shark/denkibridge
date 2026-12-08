"""Unit tests for ECHONET Lite frame and 0x0288 smart meter parser."""

from __future__ import annotations

from datetime import datetime

import pytest

from app.echonet.frame import (
    EOJ_CONTROLLER,
    EOJ_SMART_METER,
    ESV_GET,
    ESV_GET_RES,
    EchonetFrame,
    EchonetProperty,
    build_get_frame,
)
from app.echonet.smart_meter import (
    EPC_CUMULATIVE_NORMAL,
    EPC_INSTANTANEOUS_POWER,
    decode_coefficient,
    decode_cumulative_energy,
    decode_cumulative_unit,
    decode_fixed_time_energy,
    decode_history1,
    decode_history2,
    decode_instantaneous_current,
    decode_instantaneous_power,
    encode_history1_day,
    encode_history2_day,
    parse_property_map,
)


def test_frame_roundtrip() -> None:
    req = build_get_frame(tid=0x1234, epcs=[EPC_INSTANTANEOUS_POWER])
    raw = req.to_bytes()
    assert len(raw) == 14
    parsed = EchonetFrame.from_bytes(raw)
    assert parsed.tid == 0x1234
    assert parsed.seoj == EOJ_CONTROLLER
    assert parsed.deoj == EOJ_SMART_METER
    assert parsed.esv == ESV_GET
    assert len(parsed.properties) == 1
    assert parsed.properties[0].epc == EPC_INSTANTANEOUS_POWER


def test_property_map_under_16() -> None:
    edt = bytes([4, 0x80, 0xD3, 0xE0, 0xE7])
    assert parse_property_map(edt) == [0x80, 0xD3, 0xE0, 0xE7]


def test_property_map_bitmap_16_or_more() -> None:
    # Set 16 EPCs using bitmap format:
    # low nibble 0: 0x80 (bit0), 0xE0 (bit6) -> 0b01000001 = 0x41
    # low nibble 1: 0x81 (bit0), 0xE1 (bit6) -> 0x41
    # low nibble 7: 0xD7 (bit5), 0xE7 (bit6) -> 0b01100000 = 0x60
    bitmap = bytearray(16)
    bitmap[0x0] = 0x41  # 0x80, 0xE0
    bitmap[0x1] = 0x41  # 0x81, 0xE1
    bitmap[0x3] = 0x60  # 0xD3, 0xE3
    bitmap[0x7] = 0x60  # 0xD7, 0xE7
    bitmap[0x8] = 0x41  # 0x88, 0xE8
    bitmap[0xA] = 0x41  # 0x8A, 0xEA
    bitmap[0xB] = 0x41  # 0x8B, 0xEB
    bitmap[0xF] = 0x02  # 0x9F
    bitmap[0xE] = 0x02  # 0x9E
    edt = bytes([16]) + bytes(bitmap)
    epcs = parse_property_map(edt)
    for expected in (0x80, 0x81, 0x88, 0x8A, 0x8B, 0x9E, 0x9F, 0xD3, 0xD7, 0xE0, 0xE1, 0xE3, 0xE7, 0xE8, 0xEA, 0xEB):
        assert expected in epcs


def test_invalid_sentinel_values_become_none() -> None:
    assert decode_instantaneous_power(bytes.fromhex("7FFFFFFE")) is None
    assert decode_instantaneous_power((650).to_bytes(4, "big", signed=True)) == 650
    assert decode_instantaneous_power((-120).to_bytes(4, "big", signed=True)) == -120

    # R-phase = 5.2A (52), T-phase = invalid (0x7FFE, single-phase 2-wire)
    edt_curr = (52).to_bytes(2, "big", signed=True) + bytes.fromhex("7FFE")
    assert decode_instantaneous_current(edt_curr) == (5.2, None)

    assert decode_cumulative_energy(bytes.fromhex("FFFFFFFE"), 1, 0.1) == (None, None)
    assert decode_cumulative_energy((12345).to_bytes(4, "big"), 1, 0.1) == (12345, 1234.5)


def test_coefficient_and_unit() -> None:
    assert decode_coefficient(b"") == 1
    assert decode_coefficient((2).to_bytes(4, "big")) == 2
    assert decode_cumulative_unit(b"\x01") == (1, 0.1)
    assert decode_cumulative_unit(b"\x03") == (3, 0.001)
    assert decode_cumulative_unit(b"\x0A") == (10, 10.0)


def test_fixed_time_and_history_decoders() -> None:
    # 2026-12-07 15:30:00, value=1000 (100.0 kWh)
    edt_ea = (
        (2026).to_bytes(2, "big")
        + bytes([12, 7, 15, 30, 0])
        + (1000).to_bytes(4, "big")
    )
    ft = decode_fixed_time_energy(edt_ea, 1, 0.1)
    assert ft is not None
    assert ft.timestamp == "2026-12-07T15:30:00"
    assert ft.kwh == 100.0

    # History 1: day_offset=1, 2 valid slots + 1 invalid slot
    edt_e2 = (
        (1).to_bytes(2, "big")
        + (100).to_bytes(4, "big")
        + (105).to_bytes(4, "big")
        + bytes.fromhex("FFFFFFFE")
    )
    h1 = decode_history1(edt_e2, 1, 0.1)
    assert h1 is not None
    assert h1.day_offset == 1
    assert h1.slots_kwh == [10.0, 10.5, None]

    # History 2: 2 slots
    edt_ec = (
        (2026).to_bytes(2, "big")
        + bytes([12, 7, 14, 0, 2])
        + (500).to_bytes(4, "big")
        + (10).to_bytes(4, "big")
        + (505).to_bytes(4, "big")
        + (12).to_bytes(4, "big")
    )
    h2 = decode_history2(edt_ec, 1, 0.1)
    assert h2 is not None
    assert h2.count == 2
    assert h2.slots[0].normal_kwh == 50.0
    assert h2.slots[1].reverse_kwh == 1.2

    assert encode_history1_day(0) == b"\x00"
    with pytest.raises(ValueError):
        encode_history1_day(100)
    assert len(encode_history2_day(datetime(2026, 12, 7, 12, 0), 12)) == 7


def test_frame_get_property() -> None:
    frame = EchonetFrame(
        tid=1,
        seoj=EOJ_SMART_METER,
        deoj=EOJ_CONTROLLER,
        esv=ESV_GET_RES,
        properties=[EchonetProperty(epc=EPC_CUMULATIVE_NORMAL, edt=b"\x00\x00\x00\x10")],
    )
    assert frame.get_property(EPC_CUMULATIVE_NORMAL) is not None
    assert frame.get_property(EPC_INSTANTANEOUS_POWER) is None
