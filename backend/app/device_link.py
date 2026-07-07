from __future__ import annotations

import json
import ipaddress
import os
import socket
import struct
import threading
import time
from typing import Any, Callable

from . import config, device_status, storage
from .radar_service import radar_manager


RADAR_FRAME_MAGIC = 0x534C5044
RADAR_HEADER_STRUCT = struct.Struct("<IHHHHQIIII")
RADAR_SENSOR_ID_EXTERNAL = 4

DEVICE_CONFIGS = {
    "node_audio_e84": {
        "device_type": "audio",
        "name": "PSoC Edge E84 音频板",
        "default_setup_url": "http://192.168.4.1",
        "runtime_protocol": "http",
    },
    "node_radar_001": {
        "device_type": "radar",
        "name": "PSoC 6 雷达板",
        "default_setup_url": "http://192.168.4.1",
        "runtime_protocol": "udp",
    },
}


def normalize_node_id(node_id: str) -> str:
    safe_node_id = storage.safe_name(node_id, "")
    if safe_node_id not in DEVICE_CONFIGS:
        raise ValueError(f"unknown device node_id: {node_id}")
    return safe_node_id


def device_config(node_id: str) -> dict[str, Any]:
    return DEVICE_CONFIGS[normalize_node_id(node_id)]


def _device_status(node_id: str) -> dict[str, Any]:
    payload = device_status.all_status()
    for record in payload.get("devices") or []:
        if record.get("node_id") == node_id:
            return record
    return {}


def _activity_ms(record: dict[str, Any]) -> int:
    return max(int(record.get("last_seen_unix_ms") or 0), int(record.get("last_data_unix_ms") or 0))


def wait_for_device_activity(node_id: str, previous_activity_ms: int, timeout_seconds: float) -> dict[str, Any]:
    """等待指定设备产生新的心跳或数据活动。"""
    deadline = time.monotonic() + max(0.1, timeout_seconds)
    latest = _device_status(node_id)
    while time.monotonic() < deadline:
        latest = _device_status(node_id)
        if _activity_ms(latest) > previous_activity_ms:
            return {"ok": True, "device": latest}
        time.sleep(0.2)
    return {"ok": False, "device": latest}


def _is_radar_frame(packet: bytes) -> bool:
    if len(packet) < RADAR_HEADER_STRUCT.size:
        return False
    try:
        magic, header_len, _version, sensor_id, _flags, *_rest = RADAR_HEADER_STRUCT.unpack_from(packet)
    except struct.error:
        return False
    return magic == RADAR_FRAME_MAGIC and header_len >= RADAR_HEADER_STRUCT.size and sensor_id == RADAR_SENSOR_ID_EXTERNAL


def listen_for_radar_diagnostic_packet(timeout_seconds: float, host: str | None = None, port: int | None = None) -> dict[str, Any]:
    """临时监听雷达 UDP 包，不创建采集批次，也不写事件文件。"""
    listen_host = host if host is not None else config.RADAR_HOST
    listen_port = int(port if port is not None else config.RADAR_PORT)
    deadline = time.monotonic() + max(0.1, timeout_seconds)

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        try:
            sock.bind((listen_host, listen_port))
        except OSError as exc:
            return {
                "ok": False,
                "reason": "udp_bind_failed",
                "host": listen_host,
                "port": listen_port,
                "error": str(exc),
            }
        sock.settimeout(0.2)
        while time.monotonic() < deadline:
            try:
                packet, source = sock.recvfrom(4096)
            except socket.timeout:
                continue

            source_ip, source_port = source
            if packet.startswith(b"{"):
                try:
                    payload = json.loads(packet.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    return {
                        "ok": False,
                        "reason": "invalid_json_packet",
                        "source": f"{source_ip}:{source_port}",
                        "error": str(exc),
                    }
                if payload.get("type") == "heartbeat":
                    device = device_status.record_heartbeat(payload, source_ip=source_ip, source_port=source_port)
                    return {
                        "ok": True,
                        "packet_type": "heartbeat",
                        "source": f"{source_ip}:{source_port}",
                        "device": device,
                    }
                return {
                    "ok": False,
                    "reason": "unexpected_json_packet",
                    "source": f"{source_ip}:{source_port}",
                    "payload": payload,
                }

            if _is_radar_frame(packet):
                device = device_status.record_data(
                    "node_radar_001",
                    "radar",
                    "radar_frame",
                    source_ip=source_ip,
                    source_port=source_port,
                    byte_count=len(packet),
                )
                return {
                    "ok": True,
                    "packet_type": "radar_frame",
                    "source": f"{source_ip}:{source_port}",
                    "bytes": len(packet),
                    "device": device,
                }

            return {
                "ok": False,
                "reason": "unknown_udp_packet",
                "source": f"{source_ip}:{source_port}",
                "bytes": len(packet),
            }

    return {"ok": False, "reason": "timeout", "host": listen_host, "port": listen_port}


def run_audio_link_test(
    node_id: str,
    timeout_seconds: float,
    trigger: Callable[[], dict[str, Any]],
) -> dict[str, Any]:
    node_id = normalize_node_id(node_id)
    before = _device_status(node_id)
    previous_activity = _activity_ms(before)
    steps: list[dict[str, Any]] = []

    try:
        trigger_payload = trigger()
        steps.append({"name": "trigger_test_heartbeat", "ok": True, "result": trigger_payload})
    except Exception as exc:  # noqa: BLE001 - 需要把板端错误透传给页面
        latest = _device_status(node_id)
        if latest.get("online"):
            steps.append({"name": "trigger_test_heartbeat", "ok": False, "optional": True, "error": str(exc)})
            steps.append({"name": "use_recent_backend_heartbeat", "ok": True})
            return {
                "ok": True,
                "node_id": node_id,
                "mode": "runtime_heartbeat",
                "warning": "setup_endpoint_unreachable",
                "steps": steps,
                "device": latest,
            }
        return {
            "ok": False,
            "node_id": node_id,
            "steps": [{"name": "trigger_test_heartbeat", "ok": False, "error": str(exc)}],
            "device": latest,
        }

    observed = wait_for_device_activity(node_id, previous_activity, timeout_seconds)
    steps.append({"name": "wait_backend_heartbeat", "ok": observed["ok"]})
    if not observed["ok"] and observed["device"].get("online"):
        steps.append({"name": "use_recent_backend_heartbeat", "ok": True})
        return {
            "ok": True,
            "node_id": node_id,
            "mode": "runtime_heartbeat",
            "warning": "no_new_heartbeat_observed",
            "steps": steps,
            "device": observed["device"],
        }
    return {
        "ok": bool(observed["ok"]),
        "node_id": node_id,
        "steps": steps,
        "device": observed["device"],
    }


def run_radar_link_test(
    timeout_seconds: float,
    trigger: Callable[[], dict[str, Any]],
) -> dict[str, Any]:
    node_id = "node_radar_001"
    before = _device_status(node_id)
    previous_activity = _activity_ms(before)
    steps: list[dict[str, Any]] = []

    if radar_manager.is_running:
        try:
            trigger_payload = trigger()
            steps.append({"name": "trigger_test_heartbeat", "ok": True, "result": trigger_payload})
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "node_id": node_id,
                "mode": "reuse_capture_receiver",
                "steps": [{"name": "trigger_test_heartbeat", "ok": False, "error": str(exc)}],
                "device": _device_status(node_id),
            }
        observed = wait_for_device_activity(node_id, previous_activity, timeout_seconds)
        steps.append({"name": "wait_existing_receiver", "ok": observed["ok"]})
        return {
            "ok": bool(observed["ok"]),
            "node_id": node_id,
            "mode": "reuse_capture_receiver",
            "steps": steps,
            "device": observed["device"],
        }

    listener_result: dict[str, Any] = {}

    def run_listener() -> None:
        listener_result.update(listen_for_radar_diagnostic_packet(timeout_seconds))

    listener = threading.Thread(target=run_listener, name="radar-link-test", daemon=True)
    listener.start()
    time.sleep(0.1)

    try:
        trigger_payload = trigger()
        steps.append({"name": "trigger_test_heartbeat", "ok": True, "result": trigger_payload})
    except Exception as exc:  # noqa: BLE001
        steps.append({"name": "trigger_test_heartbeat", "ok": False, "error": str(exc)})

    listener.join(timeout=max(0.1, timeout_seconds + 0.5))
    if not listener_result:
        listener_result.update({"ok": False, "reason": "timeout"})

    steps.append(
        {
            "name": "wait_udp_diagnostic_packet",
            "ok": bool(listener_result.get("ok")),
            "result": listener_result,
        }
    )
    return {
        "ok": bool(listener_result.get("ok")),
        "node_id": node_id,
        "mode": "diagnostic_udp_listener",
        "steps": steps,
        "device": listener_result.get("device") or _device_status(node_id),
        "diagnostic": listener_result,
    }


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except ValueError:
        return default


def _is_development_host(host: str) -> bool:
    value = host.strip().lower()
    if value in {"", "localhost", "testserver"}:
        return True
    try:
        return ipaddress.ip_address(value).is_loopback
    except ValueError:
        return False


def build_network_profile(request_host: str | None = None, request_port: int | None = None) -> dict[str, Any]:
    interfaces = device_status.list_network_interfaces()
    public_host = os.environ.get("SLEEP_MONITOR_PUBLIC_HOST", "").strip()
    request_host = (request_host or "").strip()
    if public_host:
        public_backend_port = _env_int("SLEEP_MONITOR_PUBLIC_BACKEND_PORT", 80)
    elif request_host and not _is_development_host(request_host):
        public_backend_port = int(request_port or 80)
    else:
        public_backend_port = int(request_port or 8080)
    recommended_local = next((item["ip"] for item in interfaces if item.get("recommended")), "")
    recommended_backend_host = public_host or request_host or recommended_local
    return {
        "backend": {
            "recommended_host": recommended_backend_host,
            "public_host": public_host,
            "request_host": request_host,
            "request_port": request_port,
            "backend_port": public_backend_port,
            "audio_service_port": config.AUDIO_SERVICE_PORT,
            "radar_udp_port": config.RADAR_PORT,
        },
        "interfaces": interfaces,
        "devices": [
            {"node_id": node_id, **payload}
            for node_id, payload in DEVICE_CONFIGS.items()
        ],
        "runtime": {
            "radar_receiver_running": radar_manager.is_running,
            "radar_receiver": radar_manager.status(),
            "device_status": device_status.all_status(),
        },
    }
