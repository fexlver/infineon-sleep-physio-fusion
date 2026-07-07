from __future__ import annotations

import json
import socket
import sys
import threading
from typing import Any

from . import config, device_status, storage

RADAR_COLLECTOR_DIR = config.PROJECT_ROOT / "radar_demo" / "Wi-Fi_UDP_Client_1"
if str(RADAR_COLLECTOR_DIR) not in sys.path:
    sys.path.insert(0, str(RADAR_COLLECTOR_DIR))

from cloud_radar_collector import (  # noqa: E402
    RadarRingBuffer,
    flush_ready_events,
    handle_text_packet,
    parse_radar_frame,
)


class RadarCollectorManager:
    """复用现有雷达解析逻辑，用后台线程管理 UDP 采集服务。"""

    def __init__(self) -> None:
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._startup_event: threading.Event | None = None
        self._lock = threading.Lock()
        self._session_id: str | None = None
        self._last_error: str | None = None
        self._frames = 0
        self._parse_errors = 0
        self._crc_errors = 0
        self._last_heartbeat_at: str | None = None
        self._last_frame_at: str | None = None
        self._last_source: tuple[str, int] | None = None

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, session_id: str | None = None) -> dict[str, Any]:
        with self._lock:
            if self.is_running:
                if session_id and self._session_id != session_id:
                    raise RuntimeError(f"radar collector already running for session: {self._session_id}")
                return self.status()
            self._session_id = session_id or storage.require_active_session_id()
            self._stop_event.clear()
            self._startup_event = threading.Event()
            self._last_error = None
            self._frames = 0
            self._parse_errors = 0
            self._crc_errors = 0
            self._last_heartbeat_at = None
            self._last_frame_at = None
            self._last_source = None
            self._thread = threading.Thread(target=self._run, name="radar-collector", daemon=True)
            self._thread.start()
            startup_event = self._startup_event
        if startup_event is not None:
            startup_event.wait(timeout=0.5)
        return self.status()

    def stop(self) -> dict[str, Any]:
        with self._lock:
            self._stop_event.set()
            thread = self._thread
        if thread and thread.is_alive():
            thread.join(timeout=2.0)
        with self._lock:
            if self._thread and not self._thread.is_alive():
                self._thread = None
            return self.status()

    def status(self) -> dict[str, Any]:
        return {
            "running": self.is_running,
            "host": config.RADAR_HOST,
            "port": config.RADAR_PORT,
            "session_id": self._session_id,
            "frames": self._frames,
            "parse_errors": self._parse_errors,
            "crc_errors": self._crc_errors,
            "last_heartbeat_at": self._last_heartbeat_at,
            "last_frame_at": self._last_frame_at,
            "last_source": f"{self._last_source[0]}:{self._last_source[1]}" if self._last_source else None,
            "last_error": self._last_error,
        }

    def _run(self) -> None:
        assert self._session_id is not None
        dataset_dir = storage.session_raw_dir(self._session_id)
        dataset_dir.mkdir(parents=True, exist_ok=True)
        ring = RadarRingBuffer(30)
        pending_events = []
        radar_time_offset_us = None
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.bind((config.RADAR_HOST, config.RADAR_PORT))
            sock.settimeout(0.5)
            if self._startup_event is not None:
                self._startup_event.set()
            while not self._stop_event.is_set():
                try:
                    packet, source = sock.recvfrom(4096)
                except socket.timeout:
                    flush_ready_events(dataset_dir, ring, pending_events)
                    continue

                if packet.startswith(b"{"):
                    try:
                        payload = json.loads(packet.decode("utf-8"))
                        if payload.get("type") == "heartbeat":
                            self._last_heartbeat_at = storage.now_iso()
                            self._last_source = source
                            device_status.record_heartbeat(payload, source_ip=source[0], source_port=source[1])
                        event, radar_time_offset_us = handle_text_packet(packet, dataset_dir, radar_time_offset_us)
                        if event is not None:
                            pending_events.append(event)
                    except (json.JSONDecodeError, KeyError, ValueError) as exc:
                        self._parse_errors += 1
                        self._last_error = str(exc)
                    flush_ready_events(dataset_dir, ring, pending_events)
                    continue

                try:
                    frame = parse_radar_frame(packet, source)
                    ring.append(frame)
                    radar_time_offset_us = frame.cloud_receive_timestamp_us - frame.timestamp_us
                    self._frames += 1
                    self._last_frame_at = storage.now_iso()
                    self._last_source = source
                    if self._frames == 1 or self._frames % 30 == 0:
                        device_status.record_data(
                            "node_radar_001",
                            "radar",
                            "radar_frame",
                            source_ip=source[0],
                            source_port=source[1],
                            byte_count=len(packet),
                        )
                except ValueError as exc:
                    if "crc mismatch" in str(exc):
                        self._crc_errors += 1
                    else:
                        self._parse_errors += 1
                    self._last_error = str(exc)
                flush_ready_events(dataset_dir, ring, pending_events)
            flush_ready_events(dataset_dir, ring, pending_events)
        except OSError as exc:
            self._last_error = str(exc)
            if self._startup_event is not None:
                self._startup_event.set()
        finally:
            sock.close()


radar_manager = RadarCollectorManager()
