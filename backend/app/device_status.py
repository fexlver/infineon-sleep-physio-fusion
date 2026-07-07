from __future__ import annotations

import ipaddress
import socket
import threading
from typing import Any

from . import config, storage

STALE_AFTER_SECONDS = 120

_lock = threading.Lock()

DEVICE_DEFAULTS = {
    "node_audio_e84": {"device_type": "audio", "name": "PSoC Edge E84 音频板"},
    "node_radar_001": {"device_type": "radar", "name": "PSoC 6 雷达板"},
}


def _empty_state() -> dict[str, Any]:
    return {"devices": {}}


def _status_file():
    return config.RUNTIME_DIR / "device_status.json"


def _read_state() -> dict[str, Any]:
    state = storage.read_json(_status_file(), _empty_state())
    if not isinstance(state, dict):
        return _empty_state()
    devices = state.setdefault("devices", {})
    if not isinstance(devices, dict):
        state["devices"] = {}
    return state


def _write_state(state: dict[str, Any]) -> None:
    storage.write_json(_status_file(), state)


def _device_record(state: dict[str, Any], node_id: str, device_type: str = "") -> dict[str, Any]:
    devices = state.setdefault("devices", {})
    defaults = DEVICE_DEFAULTS.get(node_id, {})
    record = devices.setdefault(
        node_id,
        {
            "node_id": node_id,
            "device_type": device_type or defaults.get("device_type", ""),
            "name": defaults.get("name", node_id),
            "heartbeat_count": 0,
            "data_count": 0,
            "audio_event_count": 0,
            "radar_frame_count": 0,
        },
    )
    record["node_id"] = node_id
    record["device_type"] = device_type or record.get("device_type") or defaults.get("device_type", "")
    record["name"] = record.get("name") or defaults.get("name", node_id)
    return record


def _now_fields() -> tuple[str, int]:
    return storage.now_iso(), storage.now_unix_ms()


def record_heartbeat(payload: dict[str, Any], source_ip: str | None = None, source_port: int | None = None) -> dict[str, Any]:
    node_id = storage.safe_name(str(payload.get("node_id") or ""), "unknown_device")
    device_type = str(payload.get("device_type") or payload.get("sensor_id") or "")
    if device_type == "radar_external":
        device_type = "radar"
    now_iso, now_ms = _now_fields()

    with _lock:
        state = _read_state()
        record = _device_record(state, node_id, device_type)
        record.update(
            {
                "last_seen_at": now_iso,
                "last_seen_unix_ms": now_ms,
                "last_source_ip": source_ip,
                "last_source_port": source_port,
                "firmware_version": payload.get("firmware_version", record.get("firmware_version", "")),
                "uptime_ms": payload.get("uptime_ms", payload.get("device_timestamp_us", record.get("uptime_ms"))),
                "wifi_rssi": payload.get("wifi_rssi", record.get("wifi_rssi")),
                "target_host": payload.get("target_host", record.get("target_host", "")),
                "target_port": payload.get("target_port", record.get("target_port")),
                "last_error": payload.get("last_error", record.get("last_error")),
                "heartbeat_count": int(record.get("heartbeat_count") or 0) + 1,
            }
        )
        if payload.get("sequence_id") is not None:
            record["last_sequence_id"] = payload.get("sequence_id")
        _write_state(state)
        return _classified(record, now_ms)


def record_data(
    node_id: str,
    device_type: str,
    data_kind: str,
    source_ip: str | None = None,
    source_port: int | None = None,
    byte_count: int | None = None,
    error: str | None = None,
) -> dict[str, Any]:
    safe_node_id = storage.safe_name(node_id, "unknown_device")
    now_iso, now_ms = _now_fields()
    with _lock:
        state = _read_state()
        record = _device_record(state, safe_node_id, device_type)
        record.update(
            {
                "last_seen_at": now_iso,
                "last_seen_unix_ms": now_ms,
                "last_data_at": now_iso,
                "last_data_unix_ms": now_ms,
                "last_data_kind": data_kind,
                "last_source_ip": source_ip,
                "last_source_port": source_port,
                "last_error": error if error is not None else record.get("last_error"),
                "data_count": int(record.get("data_count") or 0) + 1,
            }
        )
        if byte_count is not None:
            record["last_byte_count"] = byte_count
            record["total_bytes"] = int(record.get("total_bytes") or 0) + int(byte_count)
        if device_type == "audio":
            record["audio_event_count"] = int(record.get("audio_event_count") or 0) + 1
        if device_type == "radar":
            record["radar_frame_count"] = int(record.get("radar_frame_count") or 0) + 1
        _write_state(state)
        return _classified(record, now_ms)


def record_error(
    node_id: str,
    device_type: str,
    error: str,
    source_ip: str | None = None,
    source_port: int | None = None,
) -> dict[str, Any]:
    safe_node_id = storage.safe_name(node_id, "unknown_device")
    now_iso, now_ms = _now_fields()
    with _lock:
        state = _read_state()
        record = _device_record(state, safe_node_id, device_type)
        record.update(
            {
                "last_seen_at": now_iso,
                "last_seen_unix_ms": now_ms,
                "last_source_ip": source_ip,
                "last_source_port": source_port,
                "last_error": error,
            }
        )
        _write_state(state)
        return _classified(record, now_ms)


def _classified(record: dict[str, Any], now_ms: int | None = None) -> dict[str, Any]:
    now = now_ms if now_ms is not None else storage.now_unix_ms()
    last_seen = int(record.get("last_seen_unix_ms") or 0)
    last_data = int(record.get("last_data_unix_ms") or 0)
    last_activity = max(last_seen, last_data)
    stale_after_ms = STALE_AFTER_SECONDS * 1000
    payload = dict(record)
    payload["stale_after_seconds"] = STALE_AFTER_SECONDS
    if not last_activity:
        payload["online"] = False
        payload["state"] = "not_seen"
        payload["state_label"] = "未配置/未上线"
    elif now - last_activity <= stale_after_ms:
        payload["online"] = True
        payload["state"] = "online" if last_data else "waiting_data"
        payload["state_label"] = "在线" if last_data else "在线，等待数据"
    else:
        payload["online"] = False
        payload["state"] = "timeout"
        payload["state_label"] = "心跳超时"
    payload["age_seconds"] = None if not last_activity else max(0, (now - last_activity) // 1000)
    return payload


def all_status(now_ms: int | None = None) -> dict[str, Any]:
    now = now_ms if now_ms is not None else storage.now_unix_ms()
    with _lock:
        state = _read_state()
    devices = dict(state.get("devices") or {})
    for node_id, defaults in DEVICE_DEFAULTS.items():
        devices.setdefault(
            node_id,
            {
                "node_id": node_id,
                "device_type": defaults["device_type"],
                "name": defaults["name"],
                "heartbeat_count": 0,
                "data_count": 0,
                "audio_event_count": 0,
                "radar_frame_count": 0,
            },
        )
    classified = [_classified(record, now) for record in devices.values()]
    audio = next((item for item in classified if item["node_id"] == "node_audio_e84"), None)
    radar = next((item for item in classified if item["node_id"] == "node_radar_001"), None)
    return {
        "stale_after_seconds": STALE_AFTER_SECONDS,
        "audio": audio,
        "radar": radar,
        "devices": sorted(classified, key=lambda item: item.get("node_id", "")),
    }


def _is_lan_ipv4(ip: str) -> bool:
    """只推荐常见局域网地址，避免把 VPN、代理或测试网段误选给板端。"""
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return False
    private_networks = (
        ipaddress.ip_network("10.0.0.0/8"),
        ipaddress.ip_network("172.16.0.0/12"),
        ipaddress.ip_network("192.168.0.0/16"),
    )
    return any(address in network for network in private_networks)


def list_network_interfaces() -> list[dict[str, Any]]:
    """列出可供网页选择的本机 IPv4 地址；不自动决定板端应使用哪一个。"""
    addresses: dict[str, dict[str, Any]] = {}

    def add_address(ip: str, source: str) -> None:
        if ip.startswith("127."):
            return
        recommended = _is_lan_ipv4(ip)
        record = addresses.setdefault(
            ip,
            {"ip": ip, "source": source, "recommended": recommended},
        )
        if source not in str(record.get("source", "")).split(","):
            record["source"] = f"{record.get('source')},{source}" if record.get("source") else source
        record["recommended"] = bool(record.get("recommended")) or recommended

    try:
        host_name = socket.gethostname()
        for info in socket.getaddrinfo(host_name, None, socket.AF_INET, socket.SOCK_DGRAM):
            add_address(info[4][0], "hostname")
    except OSError:
        pass

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            add_address(sock.getsockname()[0], "default_route")
    except OSError:
        pass

    return sorted(addresses.values(), key=lambda item: (not item["recommended"], item["ip"]))
