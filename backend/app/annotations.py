from __future__ import annotations

import io
import json
import wave
import zipfile
from pathlib import Path
from typing import Any

from . import cleaning, db, event_detail, storage


SCHEMA_VERSION = 2
MIN_AUDIO_SEGMENT_SECONDS = 0.05

ANNOTATION_OPTIONS: dict[str, list[dict[str, str]]] = {
    "event_label": [
        {"value": "snore", "label": "鼾声"},
        {"value": "non_snore", "label": "非鼾声"},
        {"value": "uncertain", "label": "不确定"},
        {"value": "invalid", "label": "坏音频/无效事件"},
    ],
    "audio_quality": [
        {"value": "good", "label": "音频可用"},
        {"value": "noisy", "label": "噪声明显"},
        {"value": "clipped", "label": "爆音/削顶"},
        {"value": "too_short", "label": "时长过短"},
        {"value": "missing", "label": "缺失"},
    ],
    "radar_quality": [
        {"value": "usable", "label": "雷达可用"},
        {"value": "partially_usable", "label": "部分可用"},
        {"value": "missing", "label": "缺失"},
        {"value": "low_signal", "label": "信号差"},
        {"value": "packet_loss", "label": "丢包严重"},
    ],
    "radar_observation": [
        {"value": "breathing_visible", "label": "呼吸节律可见"},
        {"value": "breathing_weak", "label": "呼吸节律较弱"},
        {"value": "body_motion", "label": "体动明显"},
        {"value": "no_clear_pattern", "label": "无清晰模式"},
    ],
    "heart_rate_quality": [
        {"value": "usable", "label": "心率可用"},
        {"value": "missing", "label": "缺失"},
        {"value": "time_mismatch", "label": "时间不匹配"},
    ],
    "heart_rate_response": [
        {"value": "stable", "label": "平稳"},
        {"value": "rise_after_event", "label": "事件后上升"},
        {"value": "drop_after_event", "label": "事件后下降"},
        {"value": "rr_variability_increase", "label": "RR 波动增大"},
        {"value": "unknown", "label": "无法判断"},
    ],
    "fusion_grade": [
        {"value": "high_quality", "label": "高质量融合样本"},
        {"value": "audio_only", "label": "仅音频可用"},
        {"value": "needs_review", "label": "需要复核"},
        {"value": "reject", "label": "排除"},
    ],
    "audio_segment_label": [
        {"value": "snore", "label": "呼噜片段"},
    ],
}

DEFAULT_VALUES = {
    "event_label": "uncertain",
    "audio_quality": "good",
    "radar_quality": "missing",
    "radar_observation": "no_clear_pattern",
    "heart_rate_quality": "missing",
    "heart_rate_response": "unknown",
    "fusion_grade": "needs_review",
}

SUGGESTION_ORDER = db.SUGGESTION_ORDER
SUGGESTION_FILTERS = db.SUGGESTION_FILTERS
QUEUE_FILTERS = db.QUEUE_FILTERS


def annotation_schema() -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "fields": ANNOTATION_OPTIONS,
        "defaults": DEFAULT_VALUES,
        "queue_filters": sorted(QUEUE_FILTERS),
    }


def _allowed_values(field: str) -> set[str]:
    return {item["value"] for item in ANNOTATION_OPTIONS[field]}


def _allowed_audio_segment_labels() -> set[str]:
    return _allowed_values("audio_segment_label")


def _annotation_dir(session_id: str) -> Path:
    root = storage.session_dir(session_id) / "annotations"
    root.mkdir(parents=True, exist_ok=True)
    (root / "labels.jsonl").touch(exist_ok=True)
    return root


def _labels_jsonl_path(session_id: str) -> Path:
    return _annotation_dir(session_id) / "labels.jsonl"


def _latest_labels_path(session_id: str) -> Path:
    return _annotation_dir(session_id) / "latest_labels.json"


def _read_jsonl_records(path: Path) -> list[dict[str, Any]]:
    records = []
    if not path.exists():
        return records
    with path.open("r", encoding="utf-8") as file:
        for line in file:
            line = line.strip()
            if not line:
                continue
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(payload, dict) and payload.get("event_id"):
                records.append(payload)
    return records


def _write_latest_index(session_id: str, items: dict[str, dict[str, Any]]) -> None:
    compact_items = {event_id: _label_export_record(record) for event_id, record in items.items()}
    storage.write_json(
        _latest_labels_path(session_id),
        {
            "schema_version": SCHEMA_VERSION,
            "updated_at": storage.now_iso(),
            "items": compact_items,
        },
    )


def latest_annotations(session_id: str) -> dict[str, dict[str, Any]]:
    """读取最新标注索引；旧数据缺索引时从 JSONL 自动重建。"""
    db_latest = db.latest_annotations(session_id)
    if db_latest:
        return {event_id: _label_export_record(record) for event_id, record in db_latest.items()}

    index_path = _latest_labels_path(session_id)
    payload = storage.read_json(index_path, {})
    items = payload.get("items") if isinstance(payload, dict) else None
    if isinstance(items, dict):
        latest = {
            str(event_id): _label_export_record(value)
            for event_id, value in items.items()
            if isinstance(value, dict)
        }
        for record in latest.values():
            db.save_annotation(record)
        return latest

    latest: dict[str, dict[str, Any]] = {}
    for record in _read_jsonl_records(_labels_jsonl_path(session_id)):
        compact_record = _label_export_record(record)
        latest[str(record["event_id"])] = compact_record
        db.save_annotation(compact_record)
    _write_latest_index(session_id, latest)
    return latest


def _cleaning_context(result: dict[str, Any] | None) -> dict[str, Any]:
    if not result:
        return {"status": "missing"}
    return {
        "status": "ready",
        "suggestion": result.get("suggestion"),
        "reason": result.get("reason"),
        "audio": {
            "label": (result.get("audio") or {}).get("label"),
            "snore_score": (result.get("audio") or {}).get("snore_score"),
            "board_confidence": (result.get("audio") or {}).get("board_confidence"),
            "segments": (result.get("audio") or {}).get("segments") or [],
        },
        "radar": {
            "quality": ((result.get("radar") or {}).get("quality") or {}).get("grade"),
            "frame_count": (result.get("radar") or {}).get("frame_count"),
            "loss_ratio": (result.get("radar") or {}).get("loss_ratio"),
            "motion_level": (result.get("radar") or {}).get("motion_level"),
        },
        "heart_rate": {
            "status": (result.get("heart_rate") or {}).get("status"),
        },
    }


def _event_summary(session_id: str, event_id: str) -> dict[str, Any]:
    event_dir = event_detail.resolve_event_dir(session_id, event_id)
    return storage.read_event_summary(event_dir, session_id=session_id, include_alignment_payload=False)


def _default_event_label(result: dict[str, Any] | None) -> str:
    suggestion = (result or {}).get("suggestion")
    audio_label = (((result or {}).get("audio") or {}).get("label"))
    if suggestion == "keep" or audio_label == "snore_like":
        return "snore"
    if suggestion == "reject":
        return "non_snore"
    if suggestion == "invalid":
        return "invalid"
    return "uncertain"


def _compact_audio_segment(segment: dict[str, Any]) -> dict[str, Any] | None:
    try:
        start_s = round(float(segment.get("start_s")), 3)
        end_s = round(float(segment.get("end_s")), 3)
    except (TypeError, ValueError):
        return None
    label = str(segment.get("label") or "snore")
    if label not in _allowed_audio_segment_labels() or end_s <= start_s:
        return None
    return {"start_s": start_s, "end_s": end_s, "label": label}


def _default_audio_segments(result: dict[str, Any] | None) -> list[dict[str, Any]]:
    audio = (result or {}).get("audio") or {}
    if audio.get("label") != "snore_like":
        return []
    segments = []
    for segment in audio.get("segments") or []:
        compact = _compact_audio_segment(segment)
        if compact:
            segments.append(compact)
    return segments


def _default_radar_quality(summary: dict[str, Any], result: dict[str, Any] | None) -> str:
    radar = (result or {}).get("radar") or {}
    quality = radar.get("quality") or {}
    grade = quality.get("grade") if isinstance(quality, dict) else quality
    loss_ratio = radar.get("loss_ratio")
    if isinstance(loss_ratio, (int, float)) and loss_ratio >= 0.2:
        return "packet_loss"
    if grade in {"usable", "partially_usable"}:
        return str(grade)
    if grade in {"invalid", "low_signal"}:
        return "low_signal"
    return "missing" if not summary.get("files", {}).get("radar_bin") else "partially_usable"


def _default_radar_observation(radar_quality: str, result: dict[str, Any] | None) -> str:
    motion_level = ((result or {}).get("radar") or {}).get("motion_level")
    if motion_level in {"high", "strong"}:
        return "body_motion"
    if radar_quality == "usable":
        return "breathing_visible"
    if radar_quality == "partially_usable":
        return "breathing_weak"
    return "no_clear_pattern"


def _heart_rate_has_files(summary: dict[str, Any]) -> bool:
    heart_rate_dir = Path(str(summary.get("path", ""))) / "heart_rate"
    return heart_rate_dir.is_dir() and any(path.is_file() for path in heart_rate_dir.iterdir())


def _default_heart_rate_quality(summary: dict[str, Any], result: dict[str, Any] | None) -> str:
    status = ((result or {}).get("heart_rate") or {}).get("status")
    if status == "ready":
        return "usable"
    return "time_mismatch" if _heart_rate_has_files(summary) else "missing"


def draft_annotation(session_id: str, event_id: str) -> dict[str, Any]:
    results_by_event = cleaning.latest_cleaning_results_by_event(session_id)
    result = results_by_event.get(event_id)
    summary = _event_summary(session_id, event_id)
    radar_quality = _default_radar_quality(summary, result)
    heart_rate_quality = _default_heart_rate_quality(summary, result)
    event_label = _default_event_label(result)

    if event_label == "snore" and radar_quality == "usable" and heart_rate_quality == "usable":
        fusion_grade = "high_quality"
    elif event_label == "snore":
        fusion_grade = "audio_only"
    elif event_label in {"invalid", "non_snore"}:
        fusion_grade = "reject"
    else:
        fusion_grade = "needs_review"

    return {
        "schema_version": SCHEMA_VERSION,
        "session_id": session_id,
        "event_id": event_id,
        "event_label": event_label,
        "audio_quality": "good" if summary.get("files", {}).get("audio_wav") else "missing",
        "radar_quality": radar_quality,
        "radar_observation": _default_radar_observation(radar_quality, result),
        "heart_rate_quality": heart_rate_quality,
        "heart_rate_response": "unknown",
        "fusion_grade": fusion_grade,
        "audio_segments": _default_audio_segments(result),
        "note": "",
        "annotator": "管理员",
        "model_context": _cleaning_context(result),
        "event_summary": {
            "files": summary.get("files", {}),
            "received_at_unix_ms": summary.get("received_at_unix_ms"),
            "audio_bytes": summary.get("audio_bytes"),
            "radar_frame_count": summary.get("radar_frame_count"),
        },
    }


def get_annotation(session_id: str, event_id: str) -> dict[str, Any]:
    event_detail.resolve_event_dir(session_id, event_id)
    annotation = latest_annotations(session_id).get(event_id)
    draft = annotation or draft_annotation(session_id, event_id)
    return {
        "schema_version": SCHEMA_VERSION,
        "session_id": session_id,
        "event_id": event_id,
        "is_labeled": annotation is not None,
        "annotation": annotation,
        "draft": draft,
    }


def _audio_duration_seconds(event_dir: Path) -> float:
    wav_path = event_dir / "audio.wav"
    if wav_path.exists():
        try:
            with wave.open(str(wav_path), "rb") as wav_file:
                sample_rate = wav_file.getframerate()
                frame_count = wav_file.getnframes()
                return frame_count / sample_rate if sample_rate else 0.0
        except (wave.Error, OSError):
            return 0.0

    summary = storage.read_event_summary(event_dir, include_alignment_payload=False)
    try:
        return float(summary.get("duration_ms") or 0.0) / 1000.0
    except (TypeError, ValueError):
        return 0.0


def _normalize_audio_segments(payload: Any, duration_s: float) -> list[dict[str, Any]]:
    if payload in (None, ""):
        return []
    if not isinstance(payload, list):
        raise ValueError("invalid audio_segments: expected list")

    normalized: list[dict[str, Any]] = []
    for index, item in enumerate(payload, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"invalid audio_segments[{index}]: expected object")
        label = str(item.get("label") or "snore")
        if label not in _allowed_audio_segment_labels():
            raise ValueError(f"invalid audio_segments[{index}].label: {label}")
        try:
            start_s = float(item.get("start_s"))
            end_s = float(item.get("end_s"))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"invalid audio_segments[{index}]: start_s/end_s must be numbers") from exc
        if start_s < 0:
            raise ValueError(f"invalid audio_segments[{index}]: start_s must be >= 0")
        if end_s <= start_s:
            raise ValueError(f"invalid audio_segments[{index}]: end_s must be greater than start_s")
        if end_s - start_s < MIN_AUDIO_SEGMENT_SECONDS:
            raise ValueError(f"invalid audio_segments[{index}]: segment is too short")
        if duration_s > 0 and end_s > duration_s + 0.001:
            raise ValueError(f"invalid audio_segments[{index}]: end_s exceeds audio duration")
        normalized.append(
            {
                "start_s": round(start_s, 3),
                "end_s": round(end_s, 3),
                "label": label,
            }
        )

    normalized.sort(key=lambda segment: (segment["start_s"], segment["end_s"], segment["label"]))
    return normalized


def _normalize_annotation_payload(session_id: str, event_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    base = draft_annotation(session_id, event_id)
    event_dir = event_detail.resolve_event_dir(session_id, event_id)
    normalized = {**base}
    for field in DEFAULT_VALUES:
        value = payload.get(field, normalized.get(field))
        if value not in _allowed_values(field):
            raise ValueError(f"invalid {field}: {value}")
        normalized[field] = value

    normalized["audio_segments"] = _normalize_audio_segments(
        payload.get("audio_segments", normalized.get("audio_segments", [])),
        _audio_duration_seconds(event_dir),
    )
    if normalized["event_label"] == "snore" and not normalized["audio_segments"]:
        raise ValueError("snore annotation requires at least one audio segment")
    normalized["note"] = str(payload.get("note", normalized.get("note", "")))[:2000]
    normalized["annotator"] = str(payload.get("annotator", normalized.get("annotator", "管理员")))[:80] or "管理员"
    return normalized


def save_annotation(session_id: str, event_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    event_dir = event_detail.resolve_event_dir(session_id, event_id)
    db.sync_session_event(session_id, event_id, event_dir)
    current = latest_annotations(session_id)
    previous = current.get(event_id)
    record = _normalize_annotation_payload(session_id, event_id, payload)
    now = storage.now_iso()
    record.update(
        {
            "schema_version": SCHEMA_VERSION,
            "session_id": session_id,
            "event_id": event_id,
            "annotated_at": previous.get("annotated_at") if previous else now,
            "updated_at": now,
            "revision": int((previous or {}).get("revision") or 0) + 1,
        }
    )
    record = _label_export_record(record)

    # JSONL 保存标签修改历史，latest_labels.json 保存当前最新状态；两者都只保留人工标签字段。
    with _labels_jsonl_path(session_id).open("a", encoding="utf-8") as file:
        file.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
    current[event_id] = record
    _write_latest_index(session_id, current)
    db.save_annotation(record)
    return record


def _sync_latest_cleaning_results(session_id: str) -> None:
    results = list(cleaning.latest_cleaning_results_by_event(session_id).values())
    if not results:
        return
    run_id = None
    status_payload = cleaning.latest_cleaning_status(session_id)
    run_meta = status_payload.get("run") or {}
    if run_meta.get("status") != "stale":
        run_id = run_meta.get("run_id")
    db.replace_cleaning_results(session_id, run_id, results)


def _filesystem_event_ids(session_id: str) -> set[str]:
    events_root = storage.session_events_dir(session_id)
    if not events_root.exists():
        return set()
    return {event_dir.name for event_dir in events_root.iterdir() if event_dir.is_dir()}


def _prepare_annotation_database(session_id: str, *, force_event_sync: bool = False) -> None:
    db.init_db()
    # 普通进入标注页和翻页只需要确认事件集合是否变化；只有目录集合变化或用户手动刷新时，
    # 才重扫每个事件的元数据文件，避免首屏被大量 JSON 读取和 SQLite 写入阻塞。
    if force_event_sync or db.indexed_event_ids(session_id) != _filesystem_event_ids(session_id):
        db.sync_session_events(session_id)
    _sync_latest_cleaning_results(session_id)
    latest_annotations(session_id)


def _annotation_status(annotation: dict[str, Any] | None) -> str:
    return "labeled" if annotation else "unlabeled"


def _row_radar_quality(row: dict[str, Any]) -> str:
    annotation = row.get("annotation")
    if annotation:
        return str(annotation.get("radar_quality") or "missing")
    radar_quality = ((row.get("cleaning") or {}).get("radar") or {}).get("quality")
    if radar_quality in {"usable", "partially_usable"}:
        return str(radar_quality)
    return "missing" if not row.get("files", {}).get("radar_bin") else "partially_usable"


def _row_heart_quality(row: dict[str, Any]) -> str:
    annotation = row.get("annotation")
    if annotation:
        return str(annotation.get("heart_rate_quality") or "missing")
    heart_status = ((row.get("cleaning") or {}).get("heart_rate") or {}).get("status")
    if heart_status == "ready":
        return "usable"
    return "missing"


def _matches_filter(row: dict[str, Any], queue_filter: str) -> bool:
    if queue_filter == "all":
        return True
    if queue_filter in SUGGESTION_FILTERS:
        return row.get("suggestion") == queue_filter
    if queue_filter == "unlabeled":
        return row["annotation_status"] == "unlabeled"
    if queue_filter == "labeled":
        return row["annotation_status"] == "labeled"
    if queue_filter == "needs_review":
        annotation = row.get("annotation")
        return (
            (annotation and annotation.get("fusion_grade") == "needs_review")
            or (not annotation and row.get("suggestion") == "review")
        )
    if queue_filter == "high_quality":
        annotation = row.get("annotation")
        return bool(annotation and annotation.get("fusion_grade") == "high_quality")
    if queue_filter == "radar_missing":
        return _row_radar_quality(row) == "missing"
    if queue_filter == "heart_rate_missing":
        return _row_heart_quality(row) == "missing"
    return True


def _queue_row(
    session_id: str,
    event_dir: Path,
    annotation: dict[str, Any] | None,
    cleaning_result: dict[str, Any] | None,
) -> dict[str, Any]:
    summary = storage.read_event_summary(event_dir, session_id=session_id, include_alignment_payload=False)
    context = _cleaning_context(cleaning_result)
    return {
        "session_id": session_id,
        "event_id": event_dir.name,
        "annotation_status": _annotation_status(annotation),
        "annotation": annotation,
        "suggestion": cleaning_result.get("suggestion") if cleaning_result else "pending",
        "cleaning": context,
        "files": summary.get("files", {}),
        "audio": (cleaning_result or {}).get("audio") or {},
        "radar": (cleaning_result or {}).get("radar") or {},
        "heart_rate": (cleaning_result or {}).get("heart_rate") or {},
        "fusion_grade": (annotation or {}).get("fusion_grade") or "unlabeled",
    }


def _queue_stats(rows: list[dict[str, Any]]) -> dict[str, int]:
    stats = {
        "total": len(rows),
        "labeled": 0,
        "unlabeled": 0,
        "high_quality": 0,
        "radar_usable": 0,
        "heart_rate_usable": 0,
        "keep": 0,
        "review": 0,
        "reject": 0,
        "invalid": 0,
        "pending": 0,
    }
    for row in rows:
        suggestion = row.get("suggestion")
        if suggestion in SUGGESTION_ORDER:
            stats[suggestion] += 1
        if row["annotation_status"] == "labeled":
            stats["labeled"] += 1
        else:
            stats["unlabeled"] += 1
        if (row.get("annotation") or {}).get("fusion_grade") == "high_quality":
            stats["high_quality"] += 1
        if _row_radar_quality(row) == "usable":
            stats["radar_usable"] += 1
        if _row_heart_quality(row) == "usable":
            stats["heart_rate_usable"] += 1
    return stats


def annotation_queue_page(
    session_id: str,
    *,
    offset: int = 0,
    limit: int = 50,
    queue_filter: str = "all",
    search: str = "",
    force_event_sync: bool = False,
) -> dict[str, Any]:
    storage.session_dir(session_id)
    _prepare_annotation_database(session_id, force_event_sync=force_event_sync)
    page = db.annotation_queue_page(
        session_id,
        offset=offset,
        limit=limit,
        queue_filter=queue_filter,
        search=search,
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "session_id": session_id,
        "filter": queue_filter if queue_filter in QUEUE_FILTERS else "all",
        **page,
    }


LABEL_EXPORT_FIELDS = (
    "schema_version",
    "session_id",
    "event_id",
    "event_label",
    "audio_quality",
    "radar_quality",
    "radar_observation",
    "heart_rate_quality",
    "heart_rate_response",
    "fusion_grade",
    "audio_segments",
    "note",
    "annotator",
    "annotated_at",
    "updated_at",
    "revision",
)


def _label_export_record(annotation: dict[str, Any]) -> dict[str, Any]:
    """只导出人工标注字段，避免把文件路径、大小等运行期索引混进标签。"""
    return {field: annotation.get(field) for field in LABEL_EXPORT_FIELDS if field in annotation}


def export_annotations(session_id: str) -> str:
    storage.session_dir(session_id)
    records = [
        json.dumps(_label_export_record(record), ensure_ascii=False, sort_keys=True)
        for _event_id, record in sorted(latest_annotations(session_id).items())
    ]
    return "\n".join(records) + ("\n" if records else "")


def export_labeled_dataset_zip(session_id: str) -> io.BytesIO:
    session_root = storage.session_dir(session_id)
    annotations_by_event = sorted(latest_annotations(session_id).items())
    labels_jsonl = "\n".join(
        json.dumps(_label_export_record(record), ensure_ascii=False, sort_keys=True)
        for _event_id, record in annotations_by_event
    )
    if labels_jsonl:
        labels_jsonl += "\n"

    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zip_file:
        zip_file.writestr("labels.jsonl", labels_jsonl)
        for event_id, _record in annotations_by_event:
            event_dir = event_detail.resolve_event_dir(session_id, event_id)
            for path in sorted(event_dir.rglob("*")):
                if not path.is_file():
                    continue
                # ZIP 中保留 events/<event_id>/... 结构，解压后就是可直接使用的标注事件数据集。
                arcname = storage.relative_posix(path, session_root)
                zip_file.write(path, arcname)

    archive.seek(0)
    return archive
