from __future__ import annotations

import json
import re
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import config


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def now_unix_ms() -> int:
    return int(time.time() * 1000)


def parse_iso_time(value: str | None) -> datetime | None:
    """解析本项目写入的 ISO 时间；解析失败时返回 None，避免状态页崩溃。"""
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def seconds_between(start_at: str | None, end_at: str | None = None) -> int:
    """计算两个 ISO 时间之间的秒数，end_at 缺省时表示当前时间。"""
    start = parse_iso_time(start_at)
    if start is None:
        return 0
    end = parse_iso_time(end_at) if end_at else datetime.now(start.tzinfo) if start.tzinfo else datetime.now()
    if end is None:
        return 0
    return max(0, int((end - start).total_seconds()))


def session_capture_elapsed_seconds(session: dict[str, Any], active: dict[str, Any] | None = None) -> int:
    """返回一个批次的累计采集时长。

    已停止的运行段写入 capture_duration_seconds；如果批次正在运行，再叠加当前运行段。
    """
    completed = int(session.get("capture_duration_seconds") or 0)
    if session.get("status") == "running":
        active_started_at = (
            (active or {}).get("started_at")
            or session.get("active_started_at")
            or session.get("started_at")
        )
        return completed + seconds_between(active_started_at)

    if completed:
        return completed
    # 旧批次可能只有 started_at/stopped_at，按已有字段推导一次，避免展示为空。
    return seconds_between(session.get("started_at"), session.get("stopped_at"))


def safe_name(value: str, fallback: str) -> str:
    """把外部输入压缩成稳定的目录名片段。"""
    text = (value or "").strip() or fallback
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", text)[:80]


def ensure_data_dirs() -> None:
    for path in (
        config.DATA_ROOT,
        config.SUBJECTS_DIR,
        config.RUNTIME_DIR,
        config.DATA_ROOT / "legacy",
    ):
        path.mkdir(parents=True, exist_ok=True)


def read_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    with path.open("r", encoding="utf-8") as file:
        return json.load(file)


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as file:
        json.dump(payload, file, ensure_ascii=False, indent=2)


def relative_posix(path: Path, base_dir: Path) -> str:
    return path.relative_to(base_dir).as_posix()


def create_subject(payload: dict[str, Any]) -> dict[str, Any]:
    ensure_data_dirs()
    subject_id = safe_name(str(payload.get("subject_id") or ""), f"subject_{now_unix_ms()}")
    root = subject_dir(subject_id)
    root.mkdir(parents=True, exist_ok=True)
    (root / "sessions").mkdir(parents=True, exist_ok=True)
    profile_path = root / "profile.json"
    profile = {
        "subject_id": subject_id,
        "name": payload.get("name", ""),
        "gender": payload.get("gender", ""),
        "age": payload.get("age"),
        "height_cm": payload.get("height_cm"),
        "weight_kg": payload.get("weight_kg"),
        "notes": payload.get("notes", ""),
        "created_at": now_iso(),
        "extra": payload.get("extra", {}),
    }
    if profile_path.exists():
        existing = read_json(profile_path, {})
        profile["created_at"] = existing.get("created_at", profile["created_at"])
    write_json(profile_path, profile)
    return profile


def list_subjects() -> list[dict[str, Any]]:
    ensure_data_dirs()
    subjects = []
    for profile_path in sorted(config.SUBJECTS_DIR.glob("*/profile.json")):
        subjects.append(read_json(profile_path, {}))
    return subjects


def delete_subject(subject_id: str) -> dict[str, Any]:
    """删除人员资料；如果人员下已有批次则拒绝，避免误删原始采集数据。"""
    safe_subject_id = safe_name(subject_id, "subject")
    root = subject_dir(subject_id)
    profile_path = root / "profile.json"
    if not profile_path.exists():
        raise FileNotFoundError(f"subject not found: {subject_id}")
    if any((root / "sessions").glob("*/session.json")) or any(
        session.get("subject_id") == safe_subject_id for session in list_sessions()
    ):
        raise ValueError(f"subject has sessions: {subject_id}")
    profile = read_json(profile_path, {})
    shutil.rmtree(root)
    return profile


def subject_dir(subject_id: str) -> Path:
    return config.SUBJECTS_DIR / safe_name(subject_id, "subject")


def subject_sessions_dir(subject_id: str) -> Path:
    return subject_dir(subject_id) / "sessions"


def iter_session_dirs() -> list[Path]:
    """返回人员目录下的所有批次目录。"""
    ensure_data_dirs()
    return [meta_path.parent for meta_path in sorted(config.SUBJECTS_DIR.glob("*/sessions/*/session.json"), reverse=True)]


def subject_id_from_session_path(root: Path) -> str | None:
    """只有 data/subjects/<subject_id>/sessions/<session_id> 才返回人员 ID。"""
    try:
        if root.parent.name == "sessions" and root.parent.parent.parent.resolve() == config.SUBJECTS_DIR.resolve():
            return root.parent.parent.name
    except OSError:
        return None
    return None


def resolve_session_dir(session_id: str) -> Path | None:
    safe_session_id = safe_name(session_id, "session")
    for meta_path in sorted(config.SUBJECTS_DIR.glob(f"*/sessions/{safe_session_id}/session.json"), reverse=True):
        return meta_path.parent
    return None


def new_session_dir(session_id: str, subject_id: str) -> Path:
    existing = resolve_session_dir(session_id)
    if existing is not None:
        return existing
    return subject_sessions_dir(subject_id) / safe_name(session_id, "session")


def session_dir(session_id: str) -> Path:
    root = resolve_session_dir(session_id)
    if root is None:
        raise FileNotFoundError(f"session not found: {session_id}")
    return root


def session_raw_dir(session_id: str) -> Path:
    """原始采集数据直接归档到 session 根目录。"""
    return session_dir(session_id)


def session_events_dir(session_id: str) -> Path:
    return session_dir(session_id) / "events"


def ensure_session_sidecars(session: dict[str, Any], root: Path | None = None) -> None:
    """为 session 补齐场景说明和 session 索引文件。"""
    session_id = str(session.get("session_id") or "")
    if not session_id:
        return
    root = root or session_dir(session_id)
    capture_context = session.get("capture_context") or {}
    scene_path = root / "scene_meta.json"
    if not scene_path.exists():
        write_json(
            scene_path,
            {
                "scene_id": safe_name(str(session.get("scenario") or "sleep_default"), "sleep_default"),
                "description": session.get("scenario", ""),
                "radar_position": capture_context.get("radar_position", ""),
                "audio_position": capture_context.get("audio_position", ""),
                "notes": session.get("notes", ""),
                "updated_at": now_iso(),
            },
        )
    session_meta_path = root / "session_meta.json"
    if not session_meta_path.exists():
        write_json(
            session_meta_path,
            {
                "session_id": session_id,
                "subject_id": session.get("subject_id", ""),
                "events_dir": "events",
                "created_at": session.get("created_at"),
            },
        )


def create_session(payload: dict[str, Any]) -> dict[str, Any]:
    ensure_data_dirs()
    session_id = safe_name(
        str(payload.get("session_id") or ""),
        "session_" + datetime.now().strftime("%Y%m%d_%H%M%S_%f"),
    )
    subject_id = safe_name(str(payload.get("subject_id") or ""), "")
    if not subject_id:
        raise ValueError("subject_id is required")
    if not (subject_dir(subject_id) / "profile.json").exists():
        raise FileNotFoundError(f"subject not found: {subject_id}")
    root = new_session_dir(session_id, subject_id)
    root.mkdir(parents=True, exist_ok=True)
    (root / "events").mkdir(parents=True, exist_ok=True)
    (root / "processed" / "snore_cleaning").mkdir(parents=True, exist_ok=True)
    (root / "annotations").mkdir(parents=True, exist_ok=True)
    labels_path = root / "annotations" / "labels.jsonl"
    labels_path.touch(exist_ok=True)

    meta_path = root / "session.json"
    existing = read_json(meta_path, {})
    session = {
        "session_id": session_id,
        "subject_id": subject_id,
        "title": payload.get("title") or session_id,
        "scenario": payload.get("scenario", ""),
        "capture_context": {
            "radar_position": payload.get("radar_position", ""),
            "audio_position": payload.get("audio_position", ""),
        },
        "notes": payload.get("notes", ""),
        "status": existing.get("status", "created"),
        "created_at": existing.get("created_at", now_iso()),
        "started_at": existing.get("started_at"),
        "stopped_at": existing.get("stopped_at"),
        "active_started_at": existing.get("active_started_at"),
        "capture_duration_seconds": int(existing.get("capture_duration_seconds") or 0),
        "capture_runs": existing.get("capture_runs", []),
    }
    write_json(meta_path, session)
    ensure_session_sidecars(session, root=root)
    return session


def get_session(session_id: str) -> dict[str, Any] | None:
    root = resolve_session_dir(session_id)
    if root is None:
        return None
    meta_path = root / "session.json"
    session = read_json(meta_path) if meta_path.exists() else None
    if session:
        path_subject_id = subject_id_from_session_path(root)
        if not session.get("subject_id") and path_subject_id:
            session["subject_id"] = path_subject_id
        ensure_session_sidecars(session, root=root)
    return session


def delete_session(session_id: str) -> dict[str, Any]:
    """删除一个采集批次目录；运行中的 active session 由上层接口拦截。"""
    session = get_session(session_id)
    if session is None:
        raise FileNotFoundError(f"session not found: {session_id}")
    root = session_dir(session_id)
    shutil.rmtree(root)
    return session


def list_sessions(*, compact: bool = False) -> list[dict[str, Any]]:
    """列出采集批次。

    compact 模式用于前端选择器，只读取批次自身的元数据。事件数量需要遍历目录，
    capture_runs 也可能随多次启停持续增长，因此均不放入轻量列表响应。
    """
    ensure_data_dirs()
    sessions = []
    for root in iter_session_dirs():
        meta_path = root / "session.json"
        session = read_json(meta_path, {})
        path_subject_id = subject_id_from_session_path(root)
        if not session.get("subject_id") and path_subject_id:
            session["subject_id"] = path_subject_id
        ensure_session_sidecars(session, root=root)
        if compact:
            session.pop("event_count", None)
            session.pop("capture_runs", None)
        else:
            event_dirs = [
                event_dir
                for event_root in (meta_path.parent / "events",)
                if event_root.exists()
                for event_dir in event_root.iterdir()
                if event_dir.is_dir()
            ]
            session["event_count"] = len(event_dirs)
        session["capture_duration_seconds"] = session_capture_elapsed_seconds(session)
        session["storage_path"] = root.as_posix()
        session["storage_layout"] = "subject_sessions"
        sessions.append(session)
    return sessions


def set_active_session(session_id: str) -> dict[str, Any]:
    session = get_session(session_id)
    if session is None:
        raise FileNotFoundError(f"session not found: {session_id}")
    now = now_iso()
    completed_seconds = session_capture_elapsed_seconds(session)
    session["status"] = "running"
    # started_at 表示批次首次开始时间，active_started_at 表示当前这次运行段开始时间。
    session["started_at"] = session.get("started_at") or now
    session["active_started_at"] = now
    session["stopped_at"] = None
    session["capture_duration_seconds"] = completed_seconds
    session.setdefault("capture_runs", [])
    write_json(session_dir(session_id) / "session.json", session)
    active = {"session_id": session_id, "started_at": now}
    write_json(config.ACTIVE_SESSION_FILE, active)
    return session


def clear_active_session(session_id: str | None = None) -> dict[str, Any] | None:
    active = get_active_session()
    if active is None:
        return None
    active_id = active["session_id"]
    if session_id is not None and active_id != session_id:
        raise ValueError(f"active session is {active_id}, not {session_id}")
    session = get_session(active_id) or {"session_id": active_id}
    stopped_at = now_iso()
    run_started_at = active.get("started_at") or session.get("active_started_at") or session.get("started_at")
    run_seconds = seconds_between(run_started_at, stopped_at)
    session["status"] = "stopped"
    session["stopped_at"] = stopped_at
    session["active_started_at"] = None
    session["capture_duration_seconds"] = int(session.get("capture_duration_seconds") or 0) + run_seconds
    runs = session.get("capture_runs")
    if not isinstance(runs, list):
        runs = []
    runs.append({"started_at": run_started_at, "stopped_at": stopped_at, "duration_seconds": run_seconds})
    session["capture_runs"] = runs
    write_json(session_dir(active_id) / "session.json", session)
    if config.ACTIVE_SESSION_FILE.exists():
        config.ACTIVE_SESSION_FILE.unlink()
    return session


def get_active_session() -> dict[str, Any] | None:
    active = read_json(config.ACTIVE_SESSION_FILE)
    if not active:
        return None
    session = get_session(active["session_id"])
    if session is None:
        return None
    return {**active, "session": session}


def require_active_session_id() -> str:
    active = get_active_session()
    if active is None:
        raise RuntimeError("no active session")
    return str(active["session_id"])


def list_session_events(session_id: str) -> list[dict[str, Any]]:
    events = []
    seen = set()
    events_root = session_events_dir(session_id)
    if not events_root.exists():
        return events
    for event_dir in sorted(events_root.iterdir(), reverse=True):
        if not event_dir.is_dir() or event_dir.name in seen:
            continue
        seen.add(event_dir.name)
        events.append(read_event_summary(event_dir, session_id=session_id))
    return events


def list_session_events_page(
    session_id: str,
    *,
    offset: int = 0,
    limit: int = 50,
    search: str = "",
) -> dict[str, Any]:
    """分页读取事件摘要，避免切换批次时扫描并解析全部事件文件。"""
    events_root = session_events_dir(session_id)
    safe_offset = max(0, int(offset))
    safe_limit = max(1, min(200, int(limit)))
    normalized_search = search.strip().lower()
    if not events_root.exists():
        return {
            "items": [],
            "total": 0,
            "offset": safe_offset,
            "limit": safe_limit,
            "has_more": False,
            "next_offset": None,
        }

    event_dirs = sorted(
        (
            event_dir
            for event_dir in events_root.iterdir()
            if event_dir.is_dir() and (not normalized_search or normalized_search in event_dir.name.lower())
        ),
        reverse=True,
    )
    if event_dirs and safe_offset >= len(event_dirs):
        safe_offset = ((len(event_dirs) - 1) // safe_limit) * safe_limit
    selected_dirs = event_dirs[safe_offset : safe_offset + safe_limit]
    items = [
        read_event_summary(event_dir, session_id=session_id, include_alignment_payload=False)
        for event_dir in selected_dirs
    ]
    next_offset = safe_offset + len(items)
    has_more = next_offset < len(event_dirs)
    return {
        "items": items,
        "total": len(event_dirs),
        "offset": safe_offset,
        "limit": safe_limit,
        "has_more": has_more,
        "next_offset": next_offset if has_more else None,
    }


def collect_session_audio_stats(session_id: str, recent_limit: int = 5) -> dict[str, Any]:
    """从 session 事件目录汇总采集控制页需要的音频统计。

    该统计直接来自落盘文件，避免音频服务重启后前端的事件数和最近音频变为空。
    """
    events = list_session_events(session_id)
    audio_events = [event for event in events if event["files"].get("audio_meta")]
    total_audio_bytes = sum(int(event.get("audio_bytes") or 0) for event in audio_events)
    recent_audio = audio_events[:recent_limit]
    last_event = recent_audio[0] if recent_audio else None
    return {
        "accepted_count": len(audio_events),
        "total_audio_bytes": total_audio_bytes,
        "last_audio_at": last_event.get("received_at_unix_ms") if last_event else None,
        "last_event_dir": last_event.get("event_id") if last_event else None,
        "recent_audio": recent_audio,
    }


def read_event_summary(
    event_dir: Path,
    session_id: str | None = None,
    *,
    include_alignment_payload: bool = True,
) -> dict[str, Any]:
    audio_meta = read_json(event_dir / "audio_meta.json", {})
    radar_meta = read_json(event_dir / "meta.json", {})
    alignment_path = event_dir / "alignment.json"
    alignment_exists = alignment_path.exists()
    alignment = read_json(alignment_path) if include_alignment_payload and alignment_exists else None
    heart_rate_dir = event_dir / "heart_rate"
    files = {
        "audio_pcm": (event_dir / "audio.pcm").exists(),
        "audio_wav": (event_dir / "audio.wav").exists(),
        "audio_meta": (event_dir / "audio_meta.json").exists(),
        "radar_bin": (event_dir / "radar_frames.bin").exists(),
        "radar_csv": (event_dir / "radar_frames.csv").exists(),
        "radar_meta": (event_dir / "meta.json").exists(),
        "heart_rate_dir": heart_rate_dir.exists(),
        "alignment": alignment_exists,
    }
    summary = {
        "event_id": event_dir.name,
        "session_id": session_id,
        "path": event_dir.as_posix(),
        "received_at_unix_ms": audio_meta.get("received_at_unix_ms"),
        "confidence": (audio_meta.get("query") or {}).get("confidence"),
        "max_db": (audio_meta.get("query") or {}).get("max_db"),
        "duration_ms": (audio_meta.get("query") or {}).get("duration_ms"),
        "audio_bytes": audio_meta.get("content_length"),
        "radar_frame_count": (radar_meta.get("radar_window") or {}).get("frame_count"),
        "files": files,
    }
    # 旧接口和详情接口仍保留完整对齐信息；分页列表只返回是否存在。
    if include_alignment_payload:
        summary["alignment"] = alignment
    return summary


def find_event_dir(event_id: str) -> tuple[Path, str | None] | None:
    for session_path in iter_session_dirs():
        event_dir = session_path / "events" / event_id
        if event_dir.exists():
            return event_dir, session_path.name
    return None
