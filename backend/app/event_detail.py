from __future__ import annotations

import csv
import json
import math
import struct
import wave
from pathlib import Path
from typing import Any

from . import radar_diagnostic, storage


DEFAULT_MAX_POINTS = 1200
MIN_MAX_POINTS = 100
MAX_MAX_POINTS = 5000
HEART_RATE_EXTENSIONS = {".csv", ".json", ".jsonl", ".txt"}

TIME_FIELD_ALIASES = (
    "timestamp",
    "time",
    "time_s",
    "seconds",
    "received_at_unix_ms",
    "unix_ms",
    "ts",
)
HEART_RATE_FIELD_ALIASES = ("heart_rate", "hr", "bpm", "heart_rate_bpm")
RR_FIELD_ALIASES = ("rr_ms", "rri", "rri_ms", "rr_interval_ms", "rr")


def clamp_max_points(value: int | None) -> int:
    """限制前端请求的图表点数，避免一次返回过大的原始数据。"""
    if value is None:
        return DEFAULT_MAX_POINTS
    return max(MIN_MAX_POINTS, min(MAX_MAX_POINTS, int(value)))


def resolve_event_dir(session_id: str, event_id: str) -> Path:
    """只允许访问当前 session 的事件目录，避免用 event_id 拼出越界路径。"""
    if storage.get_session(session_id) is None:
        raise FileNotFoundError(f"session not found: {session_id}")

    events_root = storage.session_events_dir(session_id).resolve()
    event_dir = events_root / storage.safe_name(event_id, "event")
    resolved_event_dir = event_dir.resolve()
    if events_root != resolved_event_dir and events_root not in resolved_event_dir.parents:
        raise FileNotFoundError(f"event not found: {event_id}")
    if not resolved_event_dir.is_dir():
        raise FileNotFoundError(f"event not found: {event_id}")
    return resolved_event_dir


def _file_info(path: Path) -> dict[str, Any]:
    exists = path.exists()
    return {
        "name": path.name,
        "exists": exists,
        "size_bytes": path.stat().st_size if exists and path.is_file() else None,
    }


def _list_heart_rate_files(event_dir: Path) -> list[dict[str, Any]]:
    heart_rate_dir = event_dir / "heart_rate"
    if not heart_rate_dir.exists():
        return []
    return [
        _file_info(path)
        for path in sorted(heart_rate_dir.iterdir())
        if path.is_file() and path.suffix.lower() in HEART_RATE_EXTENSIONS
    ]


def _compact_json(payload: Any, max_text_length: int = 120_000) -> Any:
    """限制详情接口返回的元数据体积，防止超大 JSON 影响页面响应。"""
    if payload is None:
        return None
    text = json.dumps(payload, ensure_ascii=False)
    if len(text) <= max_text_length:
        return payload
    return {
        "truncated": True,
        "text_length": len(text),
        "preview": text[:max_text_length],
    }


def build_event_detail(session_id: str, event_id: str) -> dict[str, Any]:
    event_dir = resolve_event_dir(session_id, event_id)
    summary = storage.read_event_summary(event_dir, session_id=session_id)
    heart_rate_files = _list_heart_rate_files(event_dir)

    return {
        **summary,
        "files": {
            **summary.get("files", {}),
            "audio_wav_info": _file_info(event_dir / "audio.wav"),
            "audio_pcm_info": _file_info(event_dir / "audio.pcm"),
            "audio_meta_info": _file_info(event_dir / "audio_meta.json"),
            "radar_bin_info": _file_info(event_dir / "radar_frames.bin"),
            "radar_npy_info": _file_info(event_dir / "radar_frames.npy"),
            "radar_meta_info": _file_info(event_dir / "meta.json"),
            "alignment_info": _file_info(event_dir / "alignment.json"),
            "heart_rate_files": heart_rate_files,
        },
        "metadata": {
            "audio_meta": _compact_json(storage.read_json(event_dir / "audio_meta.json")),
            "radar_meta": _compact_json(storage.read_json(event_dir / "meta.json")),
            "alignment": _compact_json(storage.read_json(event_dir / "alignment.json")),
        },
        "heart_rate": {
            "status": "ready" if heart_rate_files else "pending",
            "file_count": len(heart_rate_files),
            "files": heart_rate_files,
        },
    }


def audio_wav_path(session_id: str, event_id: str) -> Path:
    event_dir = resolve_event_dir(session_id, event_id)
    path = event_dir / "audio.wav"
    if not path.exists():
        raise FileNotFoundError("audio.wav not found")
    return path


def _read_pcm16_wav(path: Path) -> tuple[list[int], int, int, float]:
    with wave.open(str(path), "rb") as wav_file:
        channels = wav_file.getnchannels()
        sample_width = wav_file.getsampwidth()
        sample_rate = wav_file.getframerate()
        frame_count = wav_file.getnframes()
        if sample_width != 2:
            raise ValueError(f"unsupported_sample_width_{sample_width}")
        raw = wav_file.readframes(frame_count)

    samples: list[int] = []
    frame_width = sample_width * channels
    for offset in range(0, len(raw), frame_width):
        values = []
        for channel in range(channels):
            start = offset + channel * sample_width
            values.append(int.from_bytes(raw[start : start + sample_width], "little", signed=True))
        samples.append(int(sum(values) / len(values)))
    duration_s = len(samples) / sample_rate if sample_rate else 0.0
    return samples, sample_rate, channels, duration_s


def _downsample_audio(samples: list[int], sample_rate: int, max_points: int) -> list[dict[str, float]]:
    if not samples or sample_rate <= 0:
        return []
    bucket_size = max(1, math.ceil(len(samples) / max_points))
    points = []
    for index, start in enumerate(range(0, len(samples), bucket_size)):
        bucket = samples[start : start + bucket_size]
        if not bucket:
            continue
        normalized = [value / 32768.0 for value in bucket]
        rms = math.sqrt(sum(value * value for value in normalized) / len(normalized))
        points.append(
            {
                "time_s": round(start / sample_rate, 6),
                "min": round(min(normalized), 6),
                "max": round(max(normalized), 6),
                "rms": round(rms, 6),
            }
        )
    return points


def build_audio_visualization(event_dir: Path, max_points: int) -> dict[str, Any]:
    wav_path = event_dir / "audio.wav"
    if not wav_path.exists():
        return {"status": "missing", "reason": "缺少 audio.wav", "points": []}
    try:
        samples, sample_rate, channels, duration_s = _read_pcm16_wav(wav_path)
    except (OSError, wave.Error, ValueError) as exc:
        return {"status": "invalid", "reason": f"音频无法解析：{exc}", "points": []}

    peak = max((abs(sample) for sample in samples), default=0) / 32768.0
    rms = math.sqrt(sum(sample * sample for sample in samples) / len(samples)) / 32768.0 if samples else 0.0
    return {
        "status": "ready",
        "sample_rate_hz": sample_rate,
        "channels": channels,
        "duration_s": round(duration_s, 6),
        "sample_count": len(samples),
        "peak": round(peak, 6),
        "rms": round(rms, 6),
        "points": _downsample_audio(samples, sample_rate, max_points),
    }


def _downsample_series(series: dict[str, list[float]], max_points: int) -> dict[str, list[float]]:
    time_values = series.get("time_s") or []
    if len(time_values) <= max_points:
        return series

    step = max(1, math.ceil(len(time_values) / max_points))
    keys = list(series.keys())
    return {key: values[::step] for key, values in series.items() if key in keys}


def build_radar_visualization(event_dir: Path, max_points: int) -> dict[str, Any]:
    if not (event_dir / "radar_frames.bin").exists():
        return {"status": "missing", "reason": "缺少 radar_frames.bin", "report": None, "series": {}}
    try:
        report, series = build_lightweight_radar_preview(event_dir, max_points=max_points)
    except Exception as exc:
        return {"status": "invalid", "reason": f"雷达数据无法解析：{exc}", "report": None, "series": {}}

    return {
        "status": "ready",
        "report": report,
        "series": series,
    }


def _frame_stats(samples: tuple[int, ...]) -> tuple[float, float, int | None, int | None]:
    if not samples:
        return 0.0, 0.0, None, None
    count = len(samples)
    total = float(sum(samples))
    total_sq = float(sum(float(value) * float(value) for value in samples))
    mean = total / count
    variance = max(0.0, total_sq / count - mean * mean)
    return mean, math.sqrt(variance), min(samples), max(samples)


def _read_radar_frame_rows(path: Path, max_frames: int | None = None) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    previous_samples: tuple[int, ...] | None = None
    first_timestamp_us: int | None = None

    with path.open("rb") as file:
      while True:
        length_bytes = file.read(radar_diagnostic.U32_STRUCT.size)
        if not length_bytes:
            break
        if len(length_bytes) != radar_diagnostic.U32_STRUCT.size:
            raise ValueError("truncated frame length prefix")

        packet_len = radar_diagnostic.U32_STRUCT.unpack(length_bytes)[0]
        packet = file.read(packet_len)
        if len(packet) != packet_len:
            raise ValueError(f"truncated radar packet: expected {packet_len}, got {len(packet)}")
        if packet_len < radar_diagnostic.DATA_FRAME_HEADER_LEN:
            raise ValueError(f"radar packet shorter than header: {packet_len}")

        (
            magic,
            header_len,
            _version,
            sensor_id,
            _flags,
            timestamp_us,
            sequence_id,
            sample_rate_hz,
            payload_len,
            _crc32_value,
        ) = radar_diagnostic.HEADER_STRUCT.unpack_from(packet)

        if magic != radar_diagnostic.DATA_FRAME_MAGIC:
            raise ValueError(f"invalid radar magic: 0x{magic:08x}")
        if header_len != radar_diagnostic.DATA_FRAME_HEADER_LEN:
            raise ValueError(f"invalid radar header length: {header_len}")
        if sensor_id != radar_diagnostic.SENSOR_ID_RADAR_EXTERNAL:
            raise ValueError(f"unexpected radar sensor id: {sensor_id}")
        if packet_len != header_len + payload_len:
            raise ValueError(f"invalid radar packet length: {packet_len}")
        if payload_len % 2 != 0:
            raise ValueError(f"radar payload is not uint16 aligned: {payload_len}")

        sample_count = payload_len // 2
        samples = struct.unpack_from(f"<{sample_count}H", packet, header_len)
        first_timestamp_us = timestamp_us if first_timestamp_us is None else first_timestamp_us
        mean, std, sample_min, sample_max = _frame_stats(samples)
        diff_rms = None
        if previous_samples is not None and len(previous_samples) == len(samples):
            diff_rms = math.sqrt(
                sum((current - previous) ** 2 for current, previous in zip(samples, previous_samples))
                / len(samples)
            )
        rows.append(
            {
                "time_s": round((timestamp_us - first_timestamp_us) / 1_000_000, 6),
                "timestamp_us": timestamp_us,
                "sequence_id": sequence_id,
                "sample_rate_hz": sample_rate_hz,
                "sample_count": sample_count,
                "frame_mean": mean,
                "frame_std": std,
                "frame_min": sample_min,
                "frame_max": sample_max,
                "diff_rms_from_prev": diff_rms,
            }
        )
        previous_samples = samples
        if max_frames is not None and len(rows) >= max_frames:
            break
    return rows


def _radar_series_from_rows(rows: list[dict[str, Any]], max_points: int) -> dict[str, list[float]]:
    series = {
        "time_s": [float(row["time_s"]) for row in rows],
        "frame_mean": [float(row["frame_mean"]) for row in rows],
        "frame_std": [float(row["frame_std"]) for row in rows],
        "diff_rms": [float(row["diff_rms_from_prev"] or 0.0) for row in rows],
    }
    return _downsample_series(series, max_points)


def build_lightweight_radar_preview(event_dir: Path, max_points: int) -> tuple[dict[str, Any], dict[str, list[float]]]:
    radar_meta = storage.read_json(event_dir / "meta.json", {})
    radar_window = radar_meta.get("radar_window") or {}
    rows = _read_radar_frame_rows(event_dir / "radar_frames.bin")
    if not rows:
        raise ValueError("no radar frames")

    sequence_ids = [int(row["sequence_id"]) for row in rows]
    parsed_missing_count = 0
    for previous, current in zip(sequence_ids, sequence_ids[1:]):
        parsed_missing_count += max(0, current - previous - 1)
    meta_missing_count = radar_diagnostic.missing_count_from_ranges(radar_window.get("missing_sequence_ranges"))
    first_sequence_id = sequence_ids[0]
    last_sequence_id = sequence_ids[-1]
    expected_count = max(1, last_sequence_id - first_sequence_id + 1)
    missing_count = max(parsed_missing_count, meta_missing_count)
    loss_ratio = missing_count / expected_count

    frame_means = [float(row["frame_mean"]) for row in rows]
    frame_stds = [float(row["frame_std"]) for row in rows]
    all_mins = [int(row["frame_min"]) for row in rows if row["frame_min"] is not None]
    all_maxes = [int(row["frame_max"]) for row in rows if row["frame_max"] is not None]
    diff_rms_values = [float(row["diff_rms_from_prev"]) for row in rows if row["diff_rms_from_prev"] is not None]
    motion = radar_diagnostic.classify_motion(diff_rms_values)
    sample_span = (max(all_maxes) - min(all_mins)) if all_mins and all_maxes else 0
    signal_status = "near_static" if sample_span < 5 and (motion.get("diff_rms_p95") or 0.0) < 0.5 else "active"
    grade = "usable" if signal_status == "active" and loss_ratio <= radar_diagnostic.DEFAULT_MAX_LOSS_RATIO else "partially_usable"

    report = {
        "event_id": event_dir.name,
        "event_dir": event_dir.as_posix(),
        "quality": {
            "grade": grade,
            "summary": "轻量预览：已解析雷达帧统计，完整诊断请运行清洗分析。",
            "packet_ok": loss_ratio <= radar_diagnostic.DEFAULT_MAX_LOSS_RATIO,
            "signal_ok": signal_status == "active",
            "reasons": [],
        },
        "radar": {
            "has_radar_bin": True,
            "has_radar_npy": (event_dir / "radar_frames.npy").exists(),
            "parsed_frame_count": len(rows),
            "meta_frame_count": radar_window.get("frame_count"),
            "time_span_s": round(float(rows[-1]["time_s"]), 6),
            "first_sequence_id": first_sequence_id,
            "last_sequence_id": last_sequence_id,
            "missing_count": missing_count,
            "loss_ratio": loss_ratio,
            "pre_window_incomplete": bool(radar_window.get("pre_window_incomplete")),
            "sample_rate_hz_values": sorted({int(row["sample_rate_hz"]) for row in rows}),
            "sample_count_values": sorted({int(row["sample_count"]) for row in rows}),
        },
        "signal": {
            "status": signal_status,
            "sample_min": min(all_mins) if all_mins else None,
            "sample_max": max(all_maxes) if all_maxes else None,
            "frame_mean_min": min(frame_means) if frame_means else None,
            "frame_mean_max": max(frame_means) if frame_means else None,
            "frame_std_mean": sum(frame_stds) / len(frame_stds) if frame_stds else None,
        },
        "motion": motion,
        "respiration_candidate": {"candidate": False, "reason": "lightweight_preview"},
    }
    return report, _radar_series_from_rows(rows, max_points)


def _first_value(row: dict[str, Any], aliases: tuple[str, ...]) -> Any:
    lower_row = {str(key).strip().lower(): value for key, value in row.items()}
    for alias in aliases:
        if alias in lower_row and lower_row[alias] not in (None, ""):
            return lower_row[alias]
    return None


def _to_float(value: Any) -> float | None:
    try:
        if value in (None, ""):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _normalize_heart_row(row: dict[str, Any], index: int) -> dict[str, float] | None:
    time_value = _to_float(_first_value(row, TIME_FIELD_ALIASES))
    heart_rate = _to_float(_first_value(row, HEART_RATE_FIELD_ALIASES))
    rr_ms = _to_float(_first_value(row, RR_FIELD_ALIASES))
    if heart_rate is None and rr_ms is None:
        return None
    if time_value is None:
        time_value = float(index)
    if time_value > 1_000_000_000_000:
        time_value = time_value / 1000.0
    return {
        "time": round(time_value, 6),
        "heart_rate_bpm": heart_rate,
        "rr_ms": rr_ms,
    }


def _read_heart_rate_csv(path: Path) -> list[dict[str, float]]:
    rows: list[dict[str, float]] = []
    with path.open("r", encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        for index, row in enumerate(reader):
            normalized = _normalize_heart_row(row, index)
            if normalized:
                rows.append(normalized)
    return rows


def _iter_json_records(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        for key in ("records", "samples", "data", "heart_rate"):
            value = payload.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
        return [payload]
    return []


def _read_heart_rate_json(path: Path) -> list[dict[str, float]]:
    if path.suffix.lower() == ".jsonl":
        rows = []
        with path.open("r", encoding="utf-8") as file:
            for index, line in enumerate(file):
                try:
                    payload = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(payload, dict):
                    normalized = _normalize_heart_row(payload, index)
                    if normalized:
                        rows.append(normalized)
        return rows

    payload = storage.read_json(path)
    records = _iter_json_records(payload)
    rows = []
    for index, row in enumerate(records):
        normalized = _normalize_heart_row(row, index)
        if normalized:
            rows.append(normalized)
    return rows


def _downsample_records(rows: list[dict[str, float]], max_points: int) -> list[dict[str, float]]:
    if len(rows) <= max_points:
        return rows
    step = max(1, math.ceil(len(rows) / max_points))
    return rows[::step]


def build_heart_rate_visualization(event_dir: Path, max_points: int) -> dict[str, Any]:
    files = [Path(item["name"]) for item in _list_heart_rate_files(event_dir)]
    if not files:
        return {"status": "pending", "reason": "心率数据未覆盖当前事件或待导入", "files": [], "points": []}

    all_points: list[dict[str, float]] = []
    parsed_files = []
    heart_rate_dir = event_dir / "heart_rate"
    errors = []
    for relative_file in files:
        path = heart_rate_dir / relative_file.name
        try:
            if path.suffix.lower() == ".csv":
                points = _read_heart_rate_csv(path)
            elif path.suffix.lower() in {".json", ".jsonl"}:
                points = _read_heart_rate_json(path)
            else:
                points = []
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, csv.Error) as exc:
            errors.append({"file": path.name, "error": str(exc)})
            continue
        all_points.extend(points)
        parsed_files.append({"name": path.name, "point_count": len(points)})

    all_points.sort(key=lambda item: item["time"])
    status = "ready" if all_points else "invalid"
    return {
        "status": status,
        "reason": "" if all_points else "未能从心率文件解析出 heart_rate 或 RR 字段",
        "files": parsed_files,
        "errors": errors,
        "point_count": len(all_points),
        "points": _downsample_records(all_points, max_points),
    }


def build_event_visualization(session_id: str, event_id: str, max_points: int | None = None) -> dict[str, Any]:
    event_dir = resolve_event_dir(session_id, event_id)
    point_limit = clamp_max_points(max_points)
    return {
        "event_id": event_dir.name,
        "session_id": session_id,
        "max_points": point_limit,
        "audio": build_audio_visualization(event_dir, point_limit),
        "radar": build_radar_visualization(event_dir, point_limit),
        "heart_rate": build_heart_rate_visualization(event_dir, point_limit),
    }
