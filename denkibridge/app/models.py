"""Pydantic data models for DenkiBridge."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class ConnectionState(str, Enum):
    DISCONNECTED = "disconnected"
    INITIALIZING = "initializing"
    SCANNING = "scanning"
    JOINING = "joining"
    CONNECTED = "connected"
    RATE_LIMITED = "rate_limited"
    RECONNECTING = "reconnecting"
    ERROR = "error"


class FixedTimeEnergy(BaseModel):
    """定時積算電力量 (EPC 0xEA / 0xEB)."""

    timestamp: str | None = Field(default=None, description="ISO8601計測日時")
    raw_value: int | None = None
    kwh: float | None = None


class HistoryDayRecord(BaseModel):
    """積算電力量計測値履歴1 (EPC 0xE2 / 0xE4): 1日分48コマ (30分刻み)."""

    day_offset: int = Field(description="0=当日, 1=前日, ..., 99=99日前")
    slots_kwh: list[float | None] = Field(
        default_factory=list, description="00:00〜23:30の48コマ積算電力量[kWh]"
    )
    updated_at: datetime | None = None


class History2Slot(BaseModel):
    """積算電力量計測値履歴2 (EPC 0xEC) の1コマ分."""

    normal_kwh: float | None = None
    reverse_kwh: float | None = None


class History2Record(BaseModel):
    """積算電力量計測値履歴2 (EPC 0xEC)."""

    start_timestamp: str | None = None
    count: int = 0
    slots: list[History2Slot] = Field(default_factory=list)
    updated_at: datetime | None = None


class MeterDeviceInfo(BaseModel):
    """スマートメータの静的・機器情報プロパティ."""

    operating_status: str | None = None  # 0x80
    installation_location: str | None = None  # 0x81
    standard_version: str | None = None  # 0x82
    fault_status: str | None = None  # 0x88
    manufacturer_code: str | None = None  # 0x8A
    business_facility_code: str | None = None  # 0x8B
    product_code: str | None = None  # 0x8C
    coefficient: int = 1  # 0xD3 (未実装時は規格通り1)
    effective_digits: int | None = None  # 0xD7
    unit_code: int | None = None  # 0xE1 raw
    unit_kwh: float | None = None  # 0xE1 換算係数 [kWh]
    get_property_map: list[str] = Field(default_factory=list)  # 0x9F ("0xE0"形式)
    set_property_map: list[str] = Field(default_factory=list)  # 0x9E
    announce_property_map: list[str] = Field(default_factory=list)  # 0x9D


class SmartMeterReading(BaseModel):
    """リアルタイムおよび定時計測値のスナップショット."""

    timestamp: datetime | None = None
    instantaneous_power_w: int | None = None  # 0xE7 [W]
    instantaneous_current_r_a: float | None = None  # 0xE8 R相 [A]
    instantaneous_current_t_a: float | None = None  # 0xE8 T相 [A]
    cumulative_normal_kwh: float | None = None  # 0xE0 正方向積算 [kWh]
    cumulative_reverse_kwh: float | None = None  # 0xE3 逆方向積算 [kWh]
    fixed_time_normal: FixedTimeEnergy | None = None  # 0xEA
    fixed_time_reverse: FixedTimeEnergy | None = None  # 0xEB
    raw_properties: dict[str, Any] = Field(
        default_factory=dict, description="取得した全EPCのデコード済み情報"
    )


class WiSunStatus(BaseModel):
    """Wi-SUN 接続・診断ステータス."""

    state: ConnectionState = ConnectionState.DISCONNECTED
    mock_mode: bool = False
    firmware_version: str | None = None
    channel: str | None = None
    connected_since: datetime | None = None
    last_poll_at: datetime | None = None
    last_error: str | None = None
    consecutive_errors: int = 0
    total_polls: int = 0
    total_errors: int = 0
    reconnect_count: int = 0
    rate_limited: bool = False


class MqttStatus(BaseModel):
    """MQTT 接続ステータス."""

    enabled: bool = False
    connected: bool = False
    broker: str | None = None
    base_topic: str = "denkibridge"
    discovery_published: bool = False
    last_publish_at: datetime | None = None
    last_error: str | None = None


class LogEntry(BaseModel):
    """Web UI 表示用の直近ログエントリ."""

    timestamp: datetime
    level: str
    logger: str
    message: str


class AppSnapshot(BaseModel):
    """Web API / SSE で配信するアプリ全体の現在状態."""

    app_name: str = "DenkiBridge"
    version: str = "1.0.0"
    wisun: WiSunStatus = Field(default_factory=WiSunStatus)
    mqtt: MqttStatus = Field(default_factory=MqttStatus)
    device_info: MeterDeviceInfo = Field(default_factory=MeterDeviceInfo)
    reading: SmartMeterReading = Field(default_factory=SmartMeterReading)
    history_normal: HistoryDayRecord | None = None
    history_reverse: HistoryDayRecord | None = None
    history2: History2Record | None = None
