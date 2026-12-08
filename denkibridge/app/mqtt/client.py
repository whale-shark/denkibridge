"""MQTT publisher with LWT, native auto-reconnect, and Home Assistant Discovery."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any

from paho.mqtt import client as mqtt_client
from paho.mqtt.enums import CallbackAPIVersion

from app.config import AppConfig
from app.models import MeterDeviceInfo, MqttStatus, SmartMeterReading, WiSunStatus
from app.mqtt.discovery import build_discovery_configs

logger = logging.getLogger(__name__)


class MqttPublisher:
    """Manages MQTT connection, LWT availability, HA Discovery, and state publishing."""

    def __init__(self, config: AppConfig) -> None:
        self._config = config
        self._base_topic = config.mqtt_base_topic
        self._discovery_prefix = config.mqtt_discovery_prefix
        self._status_topic = f"{self._base_topic}/status"
        self._state_topic = f"{self._base_topic}/state"
        self._device_info: MeterDeviceInfo | None = None

        self.status = MqttStatus(
            enabled=config.mqtt_enabled,
            connected=False,
            broker=f"{config.mqtt_host}:{config.mqtt_port}" if config.mqtt_enabled else None,
            base_topic=self._base_topic,
        )
        self._client: mqtt_client.Client | None = None

    def start(self) -> None:
        if not self._config.mqtt_enabled:
            logger.info("MQTT is disabled; skipping broker connection")
            return

        client = mqtt_client.Client(
            callback_api_version=CallbackAPIVersion.VERSION2,
            client_id="denkibridge",
            protocol=mqtt_client.MQTTv311,
        )
        if self._config.mqtt_username:
            client.username_pw_set(self._config.mqtt_username, self._config.mqtt_password)

        # Configure LWT so Home Assistant marks all entities unavailable on unexpected drop
        client.will_set(self._status_topic, payload="offline", qos=1, retain=True)
        client.reconnect_delay_set(min_delay=2, max_delay=60)

        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_message = self._on_message

        self._client = client
        try:
            client.connect_async(self._config.mqtt_host, self._config.mqtt_port, keepalive=60)
            client.loop_start()
            logger.info(
                "MQTT client started (broker=%s:%d)",
                self._config.mqtt_host,
                self._config.mqtt_port,
            )
        except Exception as exc:
            self.status.last_error = str(exc)
            logger.error("Failed to start MQTT client: %s", exc)

    def stop(self) -> None:
        if self._client is None:
            return
        try:
            if self.status.connected:
                info = self._client.publish(self._status_topic, "offline", qos=1, retain=True)
                info.wait_for_publish(timeout=3.0)
            self._client.disconnect()
        except Exception as exc:
            logger.debug("Error during MQTT disconnect: %s", exc)
        finally:
            self._client.loop_stop()
            self.status.connected = False
            self._client = None
            logger.info("MQTT client stopped")

    def _on_connect(
        self,
        client: mqtt_client.Client,
        userdata: Any,
        flags: Any,
        reason_code: Any,
        properties: Any = None,
    ) -> None:
        if getattr(reason_code, "is_failure", False) or reason_code != 0:
            self.status.connected = False
            self.status.last_error = f"Connect failed: {reason_code}"
            logger.error("MQTT broker connection failed: %s", reason_code)
            return

        self.status.connected = True
        self.status.last_error = None
        logger.info("Connected to MQTT broker")

        # Mark bridge online (retained) and subscribe to HA birth topic
        client.publish(self._status_topic, "online", qos=1, retain=True)
        client.subscribe(f"{self._discovery_prefix}/status", qos=1)
        self.publish_discovery(self._device_info)

    def _on_disconnect(
        self,
        client: mqtt_client.Client,
        userdata: Any,
        disconnect_flags: Any,
        reason_code: Any,
        properties: Any = None,
    ) -> None:
        self.status.connected = False
        if reason_code != 0:
            self.status.last_error = f"Disconnected: {reason_code}"
            logger.warning("MQTT broker disconnected (%s); auto-reconnect active", reason_code)
        else:
            logger.info("MQTT broker disconnected cleanly")

    def _on_message(
        self, client: mqtt_client.Client, userdata: Any, msg: mqtt_client.MQTTMessage
    ) -> None:
        # Re-publish discovery payloads whenever Home Assistant restarts (birth message)
        if msg.topic == f"{self._discovery_prefix}/status":
            payload = msg.payload.decode("utf-8", errors="ignore").strip().lower()
            if payload == "online":
                logger.info("Home Assistant birth detected; re-publishing MQTT Discovery")
                self.publish_discovery(self._device_info)

    def publish_discovery(self, device_info: MeterDeviceInfo | None = None) -> None:
        if device_info is not None:
            self._device_info = device_info
        if not self._client or not self.status.connected:
            return

        configs = build_discovery_configs(
            base_topic=self._base_topic,
            discovery_prefix=self._discovery_prefix,
            device_info=self._device_info,
        )
        for topic, payload in configs:
            self._client.publish(topic, json.dumps(payload, ensure_ascii=False), qos=1, retain=True)
        self.status.discovery_published = True
        logger.info("Published %d Home Assistant MQTT Discovery configs", len(configs))

    def publish_state(self, reading: SmartMeterReading, wisun: WiSunStatus) -> None:
        """Publish consolidated state JSON (filtering out None values where appropriate)."""
        if not self._client or not self.status.connected:
            return

        payload: dict[str, Any] = {
            "timestamp": reading.timestamp.isoformat() if reading.timestamp else None,
            "wisun_state": wisun.state.value,
            "wisun_channel": wisun.channel or "unknown",
            "total_errors": wisun.total_errors,
        }
        if reading.instantaneous_power_w is not None:
            payload["instantaneous_power_w"] = reading.instantaneous_power_w
        if reading.instantaneous_current_r_a is not None:
            payload["instantaneous_current_r_a"] = reading.instantaneous_current_r_a
        if reading.instantaneous_current_t_a is not None:
            payload["instantaneous_current_t_a"] = reading.instantaneous_current_t_a
        if reading.cumulative_normal_kwh is not None:
            payload["cumulative_normal_kwh"] = reading.cumulative_normal_kwh
        if reading.cumulative_reverse_kwh is not None:
            payload["cumulative_reverse_kwh"] = reading.cumulative_reverse_kwh
        if reading.fixed_time_normal and reading.fixed_time_normal.kwh is not None:
            payload["fixed_time_normal_kwh"] = reading.fixed_time_normal.kwh
            payload["fixed_time_normal_at"] = reading.fixed_time_normal.timestamp
        if reading.fixed_time_reverse and reading.fixed_time_reverse.kwh is not None:
            payload["fixed_time_reverse_kwh"] = reading.fixed_time_reverse.kwh
            payload["fixed_time_reverse_at"] = reading.fixed_time_reverse.timestamp

        res = self._client.publish(
            self._state_topic, json.dumps(payload, ensure_ascii=False), qos=1, retain=True
        )
        if res.rc == mqtt_client.MQTT_ERR_SUCCESS:
            self.status.last_publish_at = datetime.now(timezone.utc)
        else:
            self.status.last_error = f"Publish failed (rc={res.rc})"
            logger.warning("MQTT publish failed with rc=%s", res.rc)
