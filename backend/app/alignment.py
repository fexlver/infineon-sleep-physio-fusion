from __future__ import annotations

from pathlib import Path
from typing import Any

from . import storage


def _file_status(path: Path) -> str:
    return "ready" if path.exists() else "missing"


def build_event_alignment(event_dir: Path) -> dict[str, Any]:
    audio_meta = storage.read_json(event_dir / "audio_meta.json", {})
    radar_meta = storage.read_json(event_dir / "meta.json", {})
    heart_rate_dir = event_dir / "heart_rate"
    heart_rate_dir.mkdir(exist_ok=True)
    heart_rate_files = [path.name for path in sorted(heart_rate_dir.iterdir()) if path.is_file()]
    audio_query = audio_meta.get("query") or {}

    alignment = {
        "event_id": event_dir.name,
        "alignment_level": "event",
        "reference": "snore_event_trigger",
        "created_at": storage.now_iso(),
        "audio": {
            "status": _file_status(event_dir / "audio_meta.json"),
            "received_at_unix_ms": audio_meta.get("received_at_unix_ms"),
            "trigger_cloud_timestamp_us": (audio_meta.get("radar_event") or {}).get("trigger_cloud_timestamp_us"),
            "trigger_device_ms": audio_query.get("trigger_device_ms"),
            "record_start_device_ms": audio_query.get("record_start_device_ms"),
            "record_end_device_ms": audio_query.get("record_end_device_ms"),
        },
        "radar": {
            "status": _file_status(event_dir / "meta.json"),
            "trigger_timestamp_us": radar_meta.get("trigger_timestamp_us"),
            "radar_window": radar_meta.get("radar_window"),
            "radar_time_offset_us": (radar_meta.get("sync") or {}).get("radar_time_offset_us"),
        },
        "heart_rate": {
            "status": "ready" if heart_rate_files else "pending_heart_rate",
            "files": heart_rate_files,
        },
    }
    storage.write_json(event_dir / "alignment.json", alignment)
    return alignment


def align_session(session_id: str) -> dict[str, Any]:
    events_root = storage.session_events_dir(session_id)
    if not events_root.exists():
        return {"session_id": session_id, "aligned_count": 0, "events": []}
    events = [
        build_event_alignment(event_dir)
        for event_dir in sorted(events_root.iterdir())
        if event_dir.is_dir()
    ]
    return {"session_id": session_id, "aligned_count": len(events), "events": events}
