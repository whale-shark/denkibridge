# Changelog

## 1.0.0

- Initial release of DenkiBridge.
- Support for Tessera RL7023 Stick-D/IPS (Wi-SUN Route-B / SKSTACK-IP) and ECHONET Lite Low-Voltage Smart Electric Energy Meter (`0x0288`).
- Home Assistant Add-on (MQTT Discovery + LWT + Supervisor MQTT auto-detection + Ingress Web UI) and standalone Docker mode.
- Self-healing reconnection for PANA session drops (`EVENT 26/27/28/29`) and 920MHz duty-cycle rate limits (`EVENT 32/33`).
- Built-in mock mode (`WISUN_MOCK=true`) for testing without physical hardware.
