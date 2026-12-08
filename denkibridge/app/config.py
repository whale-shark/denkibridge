"""Configuration loader supporting env vars, HA /data/options.json, and Supervisor API."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

HA_OPTIONS_PATH = Path("/data/options.json")
SUPERVISOR_MQTT_URL = "http://supervisor/services/mqtt"


class AppConfig(BaseModel):
    """Unified runtime configuration for DenkiBridge."""

    # Wi-SUN settings
    wisun_port: str = "/dev/ttyUSB0"
    wisun_baudrate: int = 115200
    wisun_bid: str = ""
    wisun_pwd: str = ""
    wisun_mock: bool = False

    # Polling settings (ARIB STD-T108 920MHz 10% duty-cycle friendly defaults)
    poll_interval_seconds: int = Field(default=60, ge=5, le=3600)
    history_poll_enabled: bool = True
    max_consecutive_errors: int = Field(default=3, ge=1, le=20)

    # MQTT settings
    mqtt_enabled: bool = False
    mqtt_host: str = ""
    mqtt_port: int = 1883
    mqtt_username: str = ""
    mqtt_password: str = ""
    mqtt_base_topic: str = "denkibridge"
    mqtt_discovery_prefix: str = "homeassistant"

    # Web server
    web_host: str = "0.0.0.0"
    web_port: int = 8099
    log_level: str = "INFO"


def _parse_bool(val: Any, default: bool = False) -> bool:
    if isinstance(val, bool):
        return val
    if val is None:
        return default
    return str(val).strip().lower() in ("1", "true", "yes", "on")


def _fetch_supervisor_mqtt() -> dict[str, Any] | None:
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token:
        return None
    try:
        resp = httpx.get(
            SUPERVISOR_MQTT_URL,
            headers={"Authorization": f"Bearer {token}"},
            timeout=5.0,
        )
        if resp.status_code == 200:
            payload = resp.json()
            if payload.get("result") == "ok" and isinstance(payload.get("data"), dict):
                logger.info("Discovered MQTT broker configuration via Home Assistant Supervisor API")
                return payload["data"]
    except Exception as exc:
        logger.warning("Could not query Supervisor MQTT service: %s", exc)
    return None


def load_config(options_path: Path = HA_OPTIONS_PATH) -> AppConfig:
    """Load configuration from HA add-on options.json, env vars, and Supervisor API."""
    opts: dict[str, Any] = {}
    if options_path.is_file():
        try:
            opts = json.loads(options_path.read_text(encoding="utf-8"))
            logger.info("Loaded Home Assistant add-on options from %s", options_path)
        except Exception as exc:
            logger.error("Failed to parse %s: %s", options_path, exc)

    def get_val(opt_key: str, env_key: str, default: Any) -> Any:
        if env_key in os.environ and os.environ[env_key] != "":
            return os.environ[env_key]
        if opt_key in opts and opts[opt_key] not in (None, ""):
            return opts[opt_key]
        return default

    wisun_mock = _parse_bool(get_val("wisun_mock", "WISUN_MOCK", False))
    raw_interval = int(get_val("poll_interval_seconds", "POLL_INTERVAL_SECONDS", 60))
    # Enforce >=30s in real hardware mode to respect 920MHz 10% duty-cycle rules
    if not wisun_mock and raw_interval < 30:
        logger.warning(
            "poll_interval_seconds=%d is below 30s safe minimum for 920MHz Route-B; clamping to 30s",
            raw_interval,
        )
        raw_interval = 30

    mqtt_host = str(get_val("mqtt_host", "MQTT_HOST", "")).strip()
    mqtt_port = int(get_val("mqtt_port", "MQTT_PORT", 1883))
    mqtt_username = str(get_val("mqtt_username", "MQTT_USERNAME", "")).strip()
    mqtt_password = str(get_val("mqtt_password", "MQTT_PASSWORD", "")).strip()
    mqtt_enabled = _parse_bool(
        get_val("mqtt_enabled", "MQTT_ENABLED", bool(mqtt_host or os.environ.get("SUPERVISOR_TOKEN")))
    )

    # Auto-discover Mosquitto from Home Assistant Supervisor if running as add-on
    if mqtt_enabled and not mqtt_host:
        sup_mqtt = _fetch_supervisor_mqtt()
        if sup_mqtt:
            mqtt_host = str(sup_mqtt.get("host", "")).strip()
            mqtt_port = int(sup_mqtt.get("port", 1883))
            mqtt_username = str(sup_mqtt.get("username", "") or "")
            mqtt_password = str(sup_mqtt.get("password", "") or "")

    if mqtt_enabled and not mqtt_host:
        logger.info("MQTT host not configured; running in standalone Web UI mode without MQTT")
        mqtt_enabled = False

    return AppConfig(
        wisun_port=str(get_val("wisun_port", "WISUN_PORT", "/dev/ttyUSB0")).strip(),
        wisun_baudrate=int(get_val("wisun_baudrate", "WISUN_BAUDRATE", 115200)),
        wisun_bid=str(get_val("wisun_bid", "WISUN_BID", "")).strip(),
        wisun_pwd=str(get_val("wisun_pwd", "WISUN_PWD", "")).strip(),
        wisun_mock=wisun_mock,
        poll_interval_seconds=raw_interval,
        history_poll_enabled=_parse_bool(
            get_val("history_poll_enabled", "HISTORY_POLL_ENABLED", True), default=True
        ),
        max_consecutive_errors=int(
            get_val("max_consecutive_errors", "MAX_CONSECUTIVE_ERRORS", 3)
        ),
        mqtt_enabled=mqtt_enabled,
        mqtt_host=mqtt_host,
        mqtt_port=mqtt_port,
        mqtt_username=mqtt_username,
        mqtt_password=mqtt_password,
        mqtt_base_topic=str(get_val("mqtt_base_topic", "MQTT_BASE_TOPIC", "denkibridge")).strip("/"),
        mqtt_discovery_prefix=str(
            get_val("mqtt_discovery_prefix", "MQTT_DISCOVERY_PREFIX", "homeassistant")
        ).strip("/"),
        web_host=str(get_val("web_host", "WEB_HOST", "0.0.0.0")).strip(),
        web_port=int(get_val("web_port", "WEB_PORT", 8099)),
        log_level=str(get_val("log_level", "LOG_LEVEL", "INFO")).strip().upper(),
    )
