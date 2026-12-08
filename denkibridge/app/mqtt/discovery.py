"""Home Assistant MQTT Discovery payload builders for DenkiBridge."""

from __future__ import annotations

from typing import Any

from app import __version__
from app.models import MeterDeviceInfo

DEVICE_ID = "denkibridge_smart_meter"


def build_device_block(device_info: MeterDeviceInfo | None = None) -> dict[str, Any]:
    model = "Low-Voltage Smart Electric Energy Meter (0x0288)"
    if device_info and device_info.product_code:
        model = f"{device_info.product_code} (0x0288)"
    return {
        "identifiers": [DEVICE_ID],
        "name": "DenkiBridge Smart Meter",
        "manufacturer": "Wi-SUN Route-B",
        "model": model,
        "sw_version": __version__,
    }


def build_discovery_configs(
    *,
    base_topic: str,
    discovery_prefix: str = "homeassistant",
    device_info: MeterDeviceInfo | None = None,
) -> list[tuple[str, dict[str, Any]]]:
    """Generate (topic, payload_dict) pairs for Home Assistant MQTT Discovery."""
    state_topic = f"{base_topic}/state"
    status_topic = f"{base_topic}/status"
    device = build_device_block(device_info)

    availability = {
        "availability_topic": status_topic,
        "payload_available": "online",
        "payload_not_available": "offline",
    }

    sensors: list[dict[str, Any]] = [
        {
            "key": "instantaneous_power_w",
            "name": "瞬時電力",
            "device_class": "power",
            "state_class": "measurement",
            "unit_of_measurement": "W",
            "icon": "mdi:flash",
        },
        {
            "key": "instantaneous_current_r_a",
            "name": "瞬時電流 (R相)",
            "device_class": "current",
            "state_class": "measurement",
            "unit_of_measurement": "A",
            "icon": "mdi:current-ac",
        },
        {
            "key": "instantaneous_current_t_a",
            "name": "瞬時電流 (T相)",
            "device_class": "current",
            "state_class": "measurement",
            "unit_of_measurement": "A",
            "icon": "mdi:current-ac",
        },
        {
            "key": "cumulative_normal_kwh",
            "name": "積算電力量 (買電・正方向)",
            "device_class": "energy",
            "state_class": "total_increasing",
            "unit_of_measurement": "kWh",
            "icon": "mdi:transmission-tower-import",
        },
        {
            "key": "cumulative_reverse_kwh",
            "name": "積算電力量 (売電・逆方向)",
            "device_class": "energy",
            "state_class": "total_increasing",
            "unit_of_measurement": "kWh",
            "icon": "mdi:transmission-tower-export",
        },
        {
            "key": "fixed_time_normal_kwh",
            "name": "定時積算電力量 (正方向)",
            "device_class": "energy",
            "state_class": "total_increasing",
            "unit_of_measurement": "kWh",
            "icon": "mdi:counter",
        },
        {
            "key": "fixed_time_reverse_kwh",
            "name": "定時積算電力量 (逆方向)",
            "device_class": "energy",
            "state_class": "total_increasing",
            "unit_of_measurement": "kWh",
            "icon": "mdi:counter",
        },
        {
            "key": "wisun_state",
            "name": "Wi-SUN 接続状態",
            "entity_category": "diagnostic",
            "icon": "mdi:radio-tower",
        },
        {
            "key": "wisun_channel",
            "name": "Wi-SUN チャンネル",
            "entity_category": "diagnostic",
            "icon": "mdi:sine-wave",
        },
        {
            "key": "total_errors",
            "name": "累計通信エラー回数",
            "entity_category": "diagnostic",
            "state_class": "total_increasing",
            "icon": "mdi:alert-circle-outline",
        },
    ]

    configs: list[tuple[str, dict[str, Any]]] = []
    for s in sensors:
        key = s["key"]
        topic = f"{discovery_prefix}/sensor/{DEVICE_ID}/{key}/config"
        payload: dict[str, Any] = {
            "name": s["name"],
            "unique_id": f"{DEVICE_ID}_{key}",
            "object_id": f"denkibridge_{key}",
            "state_topic": state_topic,
            "value_template": f"{{{{ value_json.{key} }}}}",
            "device": device,
            **availability,
        }
        for opt in ("device_class", "state_class", "unit_of_measurement", "entity_category", "icon"):
            if opt in s:
                payload[opt] = s[opt]
        configs.append((topic, payload))

    return configs
