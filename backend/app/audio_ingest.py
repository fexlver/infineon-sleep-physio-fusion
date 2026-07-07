from __future__ import annotations

import json
import socket
import time
import wave
from pathlib import Path
from typing import Any

from . import config, device_status, storage


def build_event_directory_name(query: dict[str, str], received_at_unix_ms: int) -> str:
    node_id = storage.safe_name(query.get("node_id", ""), "node")
    event_id = storage.safe_name(query.get("event_id", ""), str(received_at_unix_ms))
    timestamp = time.strftime("%Y%m%d_%H%M%S", time.localtime(received_at_unix_ms / 1000))
    millisecond = received_at_unix_ms % 1000
    return f"{timestamp}_{millisecond:03d}_{node_id}_event_{event_id}"


def query_int(query: dict[str, str], key: str) -> int | None:
    try:
        return int(query[key])
    except (KeyError, TypeError, ValueError):
        return None


def estimate_trigger_cloud_timestamp_us(query: dict[str, str], received_at_unix_ms: int) -> int:
    """按现有 E84 query 元数据估算鼾声触发的云端时间。"""
    elapsed_ms = None
    trigger_device_ms = query_int(query, "trigger_device_ms")
    record_end_device_ms = query_int(query, "record_end_device_ms")
    if trigger_device_ms is not None and record_end_device_ms is not None:
        elapsed_ms = max(0, record_end_device_ms - trigger_device_ms)
    else:
        duration_ms = query_int(query, "duration_ms")
        if duration_ms is not None:
            elapsed_ms = max(0, duration_ms)
    return (received_at_unix_ms - (elapsed_ms or 0)) * 1000


def write_wav_from_pcm(
    wav_path: Path,
    pcm_data: bytes,
    sample_rate_hz: int,
    channels: int,
    sample_width_bytes: int = 2,
) -> None:
    with wave.open(str(wav_path), "wb") as wav_file:
        wav_file.setnchannels(channels)
        wav_file.setsampwidth(sample_width_bytes)
        wav_file.setframerate(sample_rate_hz)
        wav_file.writeframes(pcm_data)


def forward_radar_event(payload: dict[str, Any]) -> bool:
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.sendto(data, (config.RADAR_EVENT_HOST, config.RADAR_EVENT_PORT))
        return True
    except OSError:
        return False


def save_audio_event(
    query: dict[str, str],
    body: bytes,
    session_id: str | None = None,
    source_ip: str | None = None,
    source_port: int | None = None,
) -> dict[str, Any]:
    """保存 E84 上传事件；没有指定或 active session 时拒绝落盘，避免新数据继续平铺。"""
    if not body:
        raise ValueError("empty audio body")

    session_id = session_id or storage.require_active_session_id()
    raw_dir = storage.session_raw_dir(session_id)
    received_at_unix_ms = storage.now_unix_ms()
    event_dir_name = build_event_directory_name(query, received_at_unix_ms)
    event_dir = raw_dir / "events" / event_dir_name
    event_dir.mkdir(parents=True, exist_ok=True)
    (event_dir / "heart_rate").mkdir(exist_ok=True)

    pcm_path = event_dir / "audio.pcm"
    wav_path = event_dir / "audio.wav"
    meta_path = event_dir / "audio_meta.json"
    pcm_path.write_bytes(body)

    sample_rate_hz = query_int(query, "sample_rate") or config.DEFAULT_AUDIO_SAMPLE_RATE_HZ
    channels = query_int(query, "channels") or config.DEFAULT_AUDIO_CHANNELS
    write_wav_from_pcm(wav_path, body, sample_rate_hz, channels)

    pcm_rel_path = storage.relative_posix(pcm_path, raw_dir)
    wav_rel_path = storage.relative_posix(wav_path, raw_dir)
    meta_rel_path = storage.relative_posix(meta_path, raw_dir)
    radar_event = {
        "type": "snore_event",
        "event_id": event_dir_name,
        "source": "fastapi_audio_ingest",
        "node_id": query.get("node_id", ""),
        "trigger_cloud_timestamp_us": estimate_trigger_cloud_timestamp_us(query, received_at_unix_ms),
        "audio_received_at_unix_ms": received_at_unix_ms,
        "audio_bytes": len(body),
        "audio_pcm_file": pcm_rel_path,
        "audio_wav_file": wav_rel_path,
        "audio_query": query,
    }
    radar_event_forwarded = forward_radar_event(radar_event)

    meta = {
        "event_dir": event_dir_name,
        "session_id": session_id,
        "received_at_unix_ms": received_at_unix_ms,
        "path": "/api/audio/events",
        "content_type": "application/octet-stream",
        "content_length": len(body),
        "query": query,
        "pcm_file": pcm_rel_path,
        "wav_file": wav_rel_path,
        "heart_rate_dir": storage.relative_posix(event_dir / "heart_rate", raw_dir),
        "radar_event": radar_event,
        "radar_event_forwarded": radar_event_forwarded,
    }
    storage.write_json(meta_path, meta)
    device_status.record_data(
        query.get("node_id", "node_audio_e84"),
        "audio",
        "audio_event",
        source_ip=source_ip,
        source_port=source_port,
        byte_count=len(body),
    )
    return {
        "ok": True,
        "session_id": session_id,
        "bytes": len(body),
        "event_dir": event_dir_name,
        "pcm_file": pcm_rel_path,
        "wav_file": wav_rel_path,
        "meta_file": meta_rel_path,
        "heart_rate_dir": meta["heart_rate_dir"],
        "radar_event_forwarded": radar_event_forwarded,
    }
