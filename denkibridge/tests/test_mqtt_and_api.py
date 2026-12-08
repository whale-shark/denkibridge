"""Tests for config loading, MQTT Discovery payloads, and FastAPI Web UI / API."""

from __future__ import annotations

import os
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.config import AppConfig, load_config
from app.main import create_app
from app.models import MeterDeviceInfo
from app.mqtt.discovery import build_discovery_configs


def test_config_clamps_poll_interval_in_real_mode() -> None:
    env = {
        "WISUN_MOCK": "false",
        "POLL_INTERVAL_SECONDS": "10",
        "MQTT_ENABLED": "false",
    }
    with patch.dict(os.environ, env, clear=True):
        cfg = load_config()
    assert cfg.poll_interval_seconds == 30
    assert cfg.mqtt_enabled is False


def test_mqtt_discovery_includes_energy_dashboard_and_lwt() -> None:
    info = MeterDeviceInfo(product_code="SIM-METER-01")
    configs = dict(
        build_discovery_configs(
            base_topic="denkibridge",
            discovery_prefix="homeassistant",
            device_info=info,
        )
    )
    normal_topic = "homeassistant/sensor/denkibridge_smart_meter/cumulative_normal_kwh/config"
    assert normal_topic in configs
    normal_cfg = configs[normal_topic]
    assert normal_cfg["device_class"] == "energy"
    assert normal_cfg["state_class"] == "total_increasing"
    assert normal_cfg["unit_of_measurement"] == "kWh"
    assert normal_cfg["availability_topic"] == "denkibridge/status"
    assert normal_cfg["payload_available"] == "online"
    assert normal_cfg["payload_not_available"] == "offline"


def test_standalone_web_app_mock_mode() -> None:
    cfg = AppConfig(wisun_mock=True, mqtt_enabled=False, poll_interval_seconds=60)
    app = create_app(config=cfg)

    with TestClient(app) as client:
        # Index page loads and uses relative asset paths (HA Ingress safe)
        resp_html = client.get("/")
        assert resp_html.status_code == 200
        assert "DenkiBridge" in resp_html.text
        assert 'id="app-version"' in resp_html.text
        assert 'href="static/app.css"' in resp_html.text
        assert 'src="static/app.js"' in resp_html.text

        # Trigger immediate poll and verify snapshot
        resp_poll = client.post("/api/actions/poll")
        assert resp_poll.status_code == 200
        snap = resp_poll.json()
        assert snap["version"]
        assert snap["wisun"]["state"] == "connected"
        assert snap["wisun"]["mock_mode"] is True
        assert snap["reading"]["instantaneous_power_w"] is not None
        assert snap["reading"]["cumulative_normal_kwh"] is not None
        assert len(snap["device_info"]["get_property_map"]) >= 16

        # Fetch 30-min history
        resp_hist = client.post("/api/actions/history/1")
        assert resp_hist.status_code == 200
        hist = resp_hist.json()["history_normal"]
        assert hist["day_offset"] == 1
        assert len(hist["slots_kwh"]) == 48

        # Health & logs
        resp_health = client.get("/api/health")
        assert resp_health.status_code == 200
        assert resp_health.json()["status"] == "ok"

        resp_logs = client.get("/api/logs")
        assert resp_logs.status_code == 200
        assert isinstance(resp_logs.json(), list)
