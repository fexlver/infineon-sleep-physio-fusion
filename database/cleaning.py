from __future__ import annotations

import json
import math
import time
import wave
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from . import db, external_audio_model, radar_diagnostic, storage


DEFAULT_KEEP_THRESHOLD = external_audio_model.DEFAULT_KEEP_THRESHOLD
DEFAULT_REVIEW_THRESHOLD = external_audio_model.DEFAULT_REVIEW_THRESHOLD
DEFAULT_CHUNK_SECONDS = 0.5
DEFAULT_SEGMENT_PADDING_SECONDS = 0.15
MIN_CANDIDATE_SEGMENT_SECONDS = 0.3
PROGRESS_WRITE_INTERVAL = 8
STALE_RUNNING_SECONDS = 10 * 60
RECOMMENDED_SNORE_MODEL = external_audio_model.model_spec()


@dataclass(frozen=True)
class AudioFeatures:
    status: str
    duration_s: float = 0.0
    sample_rate: int | None = None
    channels: int | None = None
    rms_dbfs: float | None = None
    peak_dbfs: float | None = None
    active_chunk_ratio: float = 0.0
    envelope_periodicity: float = 0.0
    zero_crossing_rate: float | None = None
    reason: str = ""


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _clamp(value: float, lower: float = 0.0, upper: float = 1.0) -> float:
    return max(lower, min(upper, value))


def _dbfs(value: float) -> float:
    if value <= 1e-12:
        return -120.0
    return 20.0 * math.log10(value)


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
        channel_values = []
        for channel in range(channels):
            start = offset + channel * sample_width
            channel_values.append(int.from_bytes(raw[start : start + sample_width], "little", signed=True))
        samples.append(int(sum(channel_values) / len(channel_values)))
    duration_s = len(samples) / sample_rate if sample_rate else 0.0
    return samples, sample_rate, channels, duration_s


def _envelope_periodicity(envelope: list[float]) -> float:
    """用短时能量包络的自相关粗略估计周期性，作为鼾声初筛辅助特征。"""
    if len(envelope) < 6:
        return 0.0
    mean_value = sum(envelope) / len(envelope)
    centered = [value - mean_value for value in envelope]
    energy = sum(value * value for value in centered)
    if energy <= 1e-12:
        return 0.0

    best = 0.0
    for lag in range(2, min(9, len(centered) // 2 + 1)):
        numerator = sum(centered[index] * centered[index - lag] for index in range(lag, len(centered)))
        denominator = math.sqrt(
            sum(centered[index] ** 2 for index in range(lag, len(centered)))
            * sum(centered[index - lag] ** 2 for index in range(lag, len(centered)))
        )
        if denominator > 1e-12:
            best = max(best, numerator / denominator)
    return _clamp(best)


def extract_audio_features(event_dir: Path) -> AudioFeatures:
    wav_path = event_dir / "audio.wav"
    if not wav_path.exists():
        return AudioFeatures(status="missing", reason="缺少 audio.wav")

    try:
        samples, sample_rate, channels, duration_s = _read_pcm16_wav(wav_path)
    except (wave.Error, ValueError, OSError) as exc:
        return AudioFeatures(status="invalid", reason=f"音频无法解析：{exc}")

    if duration_s < 1.0 or not samples:
        return AudioFeatures(status="invalid", duration_s=duration_s, sample_rate=sample_rate, channels=channels, reason="音频过短")

    peak = max(abs(sample) for sample in samples) / 32768.0
    rms = math.sqrt(sum(sample * sample for sample in samples) / len(samples)) / 32768.0
    rms_dbfs = _dbfs(rms)
    peak_dbfs = _dbfs(peak)

    chunk_size = max(1, int(sample_rate * DEFAULT_CHUNK_SECONDS))
    envelope = []
    active_chunks = 0
    for start in range(0, len(samples), chunk_size):
        chunk = samples[start : start + chunk_size]
        if not chunk:
            continue
        chunk_rms = math.sqrt(sum(sample * sample for sample in chunk) / len(chunk)) / 32768.0
        envelope.append(chunk_rms)
        if _dbfs(chunk_rms) > -45.0:
            active_chunks += 1

    zero_crossings = 0
    previous = samples[0]
    for current in samples[1:]:
        if (previous < 0 <= current) or (previous >= 0 > current):
            zero_crossings += 1
        previous = current
    zero_crossing_rate = zero_crossings / max(1, len(samples) - 1)

    status = "ready"
    reason = ""
    if peak < 0.005 or rms_dbfs < -55.0:
        status = "invalid"
        reason = "音频接近静音"

    return AudioFeatures(
        status=status,
        duration_s=duration_s,
        sample_rate=sample_rate,
        channels=channels,
        rms_dbfs=rms_dbfs,
        peak_dbfs=peak_dbfs,
        active_chunk_ratio=active_chunks / len(envelope) if envelope else 0.0,
        envelope_periodicity=_envelope_periodicity(envelope),
        zero_crossing_rate=zero_crossing_rate,
        reason=reason,
    )


def _features_payload(features: AudioFeatures) -> dict[str, Any]:
    return {
        **features.__dict__,
        "rms_dbfs": round(features.rms_dbfs or -120.0, 3),
        "peak_dbfs": round(features.peak_dbfs or -120.0, 3),
        "active_chunk_ratio": round(features.active_chunk_ratio, 6),
        "envelope_periodicity": round(features.envelope_periodicity, 6),
        "zero_crossing_rate": round(features.zero_crossing_rate or 0.0, 6),
        "duration_s": round(features.duration_s, 3),
    }


def _merge_active_spans(spans: list[tuple[float, float]], duration_s: float) -> list[tuple[float, float]]:
    if not spans:
        return []

    merged: list[tuple[float, float]] = []
    for start_s, end_s in spans:
        padded_start = max(0.0, start_s - DEFAULT_SEGMENT_PADDING_SECONDS)
        padded_end = min(duration_s, end_s + DEFAULT_SEGMENT_PADDING_SECONDS)
        if not merged or padded_start > merged[-1][1] + DEFAULT_SEGMENT_PADDING_SECONDS:
            merged.append((padded_start, padded_end))
            continue
        previous_start, previous_end = merged[-1]
        merged[-1] = (previous_start, max(previous_end, padded_end))
    return [
        (start_s, end_s)
        for start_s, end_s in merged
        if end_s - start_s >= MIN_CANDIDATE_SEGMENT_SECONDS
    ]


def _candidate_snore_segments(event_dir: Path, snore_score: float | None) -> list[dict[str, Any]]:
    """根据能量包络生成待人工复核的鼾声片段候选，不把模型候选当成最终标签。"""
    wav_path = event_dir / "audio.wav"
    try:
        samples, sample_rate, _channels, duration_s = _read_pcm16_wav(wav_path)
    except (wave.Error, ValueError, OSError):
        return []
    if not samples or sample_rate <= 0 or duration_s <= 0:
        return []

    chunk_size = max(1, int(sample_rate * DEFAULT_CHUNK_SECONDS))
    chunks: list[tuple[float, float, float]] = []
    for start in range(0, len(samples), chunk_size):
        chunk = samples[start : start + chunk_size]
        if not chunk:
            continue
        rms = math.sqrt(sum(sample * sample for sample in chunk) / len(chunk)) / 32768.0
        chunks.append((start / sample_rate, min(duration_s, (start + len(chunk)) / sample_rate), rms))

    max_rms = max((chunk[2] for chunk in chunks), default=0.0)
    if max_rms <= 1e-9:
        return []

    # 阈值同时参考相对峰值和固定静音门限，避免全段低噪声被误框满。
    threshold = max(max_rms * 0.35, 10 ** (-45.0 / 20.0))
    spans = [(start_s, end_s) for start_s, end_s, rms in chunks if rms >= threshold]
    merged = _merge_active_spans(spans, duration_s)
    if not merged and duration_s >= MIN_CANDIDATE_SEGMENT_SECONDS:
        merged = [(0.0, duration_s)]

    return [
        {
            "start_s": round(start_s, 3),
            "end_s": round(end_s, 3),
            "label": "snore",
            "source": "energy_envelope",
            "model_confidence": round(float(snore_score), 6) if snore_score is not None else None,
        }
        for start_s, end_s in merged
    ]


def classify_audio(event_dir: Path) -> dict[str, Any]:
    audio_meta = storage.read_json(event_dir / "audio_meta.json", {})
    query = audio_meta.get("query") or {}
    board_confidence = _safe_float(query.get("confidence"))
    features = extract_audio_features(event_dir)

    if features.status != "ready":
        return {
            "status": features.status,
            "model_name": RECOMMENDED_SNORE_MODEL["name"],
            "model_backend": "audio_file_validator",
            "model_ready": False,
            "label": "bad_audio",
            "snore_score": 0.0,
            "board_confidence": board_confidence,
            "segments": [],
            "reason": features.reason or "音频不可用",
            "features": _features_payload(features),
        }

    try:
        external_result = external_audio_model.classify_audio_file(event_dir / "audio.wav")
    except external_audio_model.ExternalModelUnavailable as exc:
        return {
            "status": "pending_model",
            "model_name": RECOMMENDED_SNORE_MODEL["name"],
            "model_id": RECOMMENDED_SNORE_MODEL["model_id"],
            "model_backend": "external_model_unavailable",
            "model_ready": False,
            "label": "needs_external_model",
            "snore_score": None,
            "board_confidence": board_confidence,
            "segments": [],
            "reason": f"外部预训练模型未就绪：{exc}",
            "features": _features_payload(features),
        }

    audio_label = external_result.get("label")
    snore_score = _safe_float(external_result.get("snore_score"), 0.0)
    return {
        **external_result,
        "board_confidence": board_confidence,
        "segments": _candidate_snore_segments(event_dir, snore_score) if audio_label == "snore_like" else [],
        "features": _features_payload(features),
    }


def classify_heart_rate(event_dir: Path) -> dict[str, Any]:
    heart_rate_dir = event_dir / "heart_rate"
    if not heart_rate_dir.exists():
        return {"status": "missing", "file_count": 0, "reason": "未预留 heart_rate 目录"}
    files = [path.name for path in heart_rate_dir.iterdir() if path.is_file()]
    if not files:
        return {"status": "pending", "file_count": 0, "reason": "心率数据待导入"}
    return {"status": "ready", "file_count": len(files), "files": files}


def _failed_event_result(event_dir: Path, exc: Exception) -> dict[str, Any]:
    return {
        "event_id": event_dir.name,
        "event_dir": event_dir.as_posix(),
        "audio": {"status": "invalid", "label": "bad_audio", "snore_score": 0.0, "reason": str(exc)},
        "radar": {"quality": {"grade": "invalid"}, "frame_count": None},
        "heart_rate": {"status": "unknown"},
        "suggestion": "invalid",
        "reason": f"事件清洗失败：{exc}",
    }


def clean_event(event_dir: Path) -> dict[str, Any]:
    audio = classify_audio(event_dir)
    radar_result = radar_diagnostic.diagnose_event(event_dir)
    radar = radar_result.report
    heart_rate = classify_heart_rate(event_dir)

    audio_label = audio["label"]
    if audio_label == "bad_audio":
        suggestion = "invalid"
        reason = audio["reason"]
    elif audio_label == "needs_external_model":
        suggestion = "review"
        reason = "外部预训练模型未就绪，当前批次不能自动保留或丢弃"
    elif audio_label == "snore_like":
        suggestion = "review"
        reason = "模型检出疑似鼾声片段，需要人工复核起止时间"
    elif audio_label == "non_snore_like":
        suggestion = "reject"
        reason = "云端音频初筛认为更像误检"
    else:
        suggestion = "review"
        reason = "至少一个模态处于不确定或质量不足状态，需要人工复核"

    return {
        "event_id": event_dir.name,
        "event_dir": event_dir.as_posix(),
        "audio": audio,
        "radar": {
            "quality": radar.get("quality"),
            "frame_count": (radar.get("radar") or {}).get("parsed_frame_count"),
            "loss_ratio": (radar.get("radar") or {}).get("loss_ratio"),
            "signal_status": (radar.get("signal") or {}).get("status"),
            "motion_level": (radar.get("motion") or {}).get("level"),
            "respiration_candidate": radar.get("respiration_candidate"),
        },
        "heart_rate": heart_rate,
        "suggestion": suggestion,
        "reason": reason,
    }


def _summary_from_results(results: list[dict[str, Any]], total: int | None = None) -> dict[str, Any]:
    summary = {
        "total": len(results) if total is None else total,
        "processed": len(results),
        "keep": 0,
        "review": 0,
        "reject": 0,
        "invalid": 0,
        "audio_ready": 0,
        "radar_usable": 0,
        "heart_rate_ready": 0,
    }
    for result in results:
        suggestion = result.get("suggestion")
        if suggestion in summary:
            summary[suggestion] += 1
        if (result.get("audio") or {}).get("status") == "ready":
            summary["audio_ready"] += 1
        if ((result.get("radar") or {}).get("quality") or {}).get("grade") == "usable":
            summary["radar_usable"] += 1
        if (result.get("heart_rate") or {}).get("status") == "ready":
            summary["heart_rate_ready"] += 1
    return summary


def _cleaning_root(session_id: str) -> Path:
    return storage.session_dir(session_id) / "processed" / "snore_cleaning"


def _run_dir(session_id: str, run_id: str) -> Path:
    return _cleaning_root(session_id) / storage.safe_name(run_id, "cleaning")


def _session_event_dirs(session_id: str) -> list[Path]:
    events_root = storage.session_events_dir(session_id)
    if not events_root.exists():
        return []
    return sorted([path for path in events_root.iterdir() if path.is_dir()], reverse=True)


def _read_partial_results(run_dir: Path) -> list[dict[str, Any]]:
    results_path = run_dir / "event_results.jsonl"
    if not results_path.exists():
        return []

    results: list[dict[str, Any]] = []
    with results_path.open("r", encoding="utf-8") as file:
        for line in file:
            line = line.strip()
            if not line:
                continue
            try:
                results.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return results


def _write_run_payload(run_dir: Path, run_meta: dict[str, Any], results: list[dict[str, Any]]) -> dict[str, Any]:
    total = int(run_meta.get("event_count") or len(results))
    summary = _summary_from_results(results, total=total)
    payload = {"run": run_meta, "summary": summary, "results": results}
    storage.write_json(run_dir / "summary.json", summary)
    storage.write_json(run_dir / "results.json", payload)
    return payload


def _write_run_progress(run_dir: Path, run_meta: dict[str, Any], results: list[dict[str, Any]]) -> dict[str, Any]:
    """只落盘轻量进度，避免处理过程中反复重写不断增长的完整结果。"""
    total = int(run_meta.get("event_count") or len(results))
    summary = _summary_from_results(results, total=total)
    storage.write_json(run_dir / "summary.json", summary)
    return {"run": run_meta, "summary": summary, "results": []}


def start_cleaning_run(session_id: str, mode: str = "fast") -> dict[str, Any]:
    session = storage.get_session(session_id)
    if session is None:
        raise FileNotFoundError(f"session not found: {session_id}")

    event_dirs = _session_event_dirs(session_id)
    run_id = f"cleaning_{storage.now_unix_ms()}"
    run_dir = _run_dir(session_id, run_id)
    (run_dir / "artifacts").mkdir(parents=True, exist_ok=True)

    run_meta = {
        "run_id": run_id,
        "session_id": session_id,
        "mode": mode,
        "status": "running",
        "created_at": storage.now_iso(),
        "updated_at": storage.now_iso(),
        "model": external_audio_model.model_spec(),
        "thresholds": external_audio_model.thresholds(),
        "event_count": len(event_dirs),
        "processed_count": 0,
        "current_event_id": None,
    }
    storage.write_json(run_dir / "run_meta.json", run_meta)
    return _write_run_progress(run_dir, run_meta, [])


def _load_run_meta(session_id: str, run_id: str) -> tuple[Path, dict[str, Any]]:
    run_dir = _run_dir(session_id, run_id)
    run_meta = storage.read_json(run_dir / "run_meta.json")
    if run_meta is None:
        raise FileNotFoundError(f"cleaning run not found: {run_id}")
    return run_dir, run_meta


def process_cleaning_run(session_id: str, run_id: str) -> dict[str, Any]:
    run_dir, run_meta = _load_run_meta(session_id, run_id)
    if run_meta.get("status") == "completed":
        return read_cleaning_run(session_id, run_id)

    event_dirs = _session_event_dirs(session_id)
    results: list[dict[str, Any]] = []
    artifacts_dir = run_dir / "artifacts"
    artifacts_dir.mkdir(parents=True, exist_ok=True)

    with (run_dir / "event_results.jsonl").open("w", encoding="utf-8") as results_file:
        for index, event_dir in enumerate(event_dirs, start=1):
            try:
                result = clean_event(event_dir)
            except Exception as exc:  # 单个事件失败不应中断整批清洗。
                result = _failed_event_result(event_dir, exc)

            results.append(result)
            artifact_dir = artifacts_dir / event_dir.name
            artifact_dir.mkdir(parents=True, exist_ok=True)
            storage.write_json(artifact_dir / "result.json", result)
            results_file.write(json.dumps(result, ensure_ascii=False) + "\n")
            results_file.flush()

            if index % PROGRESS_WRITE_INTERVAL == 0 or index == len(event_dirs):
                run_meta = {
                    **run_meta,
                    "status": "running",
                    "processed_count": index,
                    "current_event_id": event_dir.name,
                    "updated_at": storage.now_iso(),
                }
                storage.write_json(run_dir / "run_meta.json", run_meta)
                _write_run_progress(run_dir, run_meta, results)

    summary = _summary_from_results(results)
    run_meta = {
        **run_meta,
        "status": "completed",
        "processed_count": len(results),
        "current_event_id": None,
        "completed_at": storage.now_iso(),
        "updated_at": storage.now_iso(),
    }
    storage.write_json(run_dir / "run_meta.json", run_meta)
    storage.write_json(run_dir / "summary.json", summary)
    db.sync_session_events(session_id)
    db.replace_cleaning_results(session_id, run_id, results)
    return _write_run_payload(run_dir, run_meta, results)


def mark_cleaning_run_failed(session_id: str, run_id: str, exc: Exception) -> dict[str, Any]:
    run_dir, run_meta = _load_run_meta(session_id, run_id)
    results = _read_partial_results(run_dir)
    run_meta = {
        **run_meta,
        "status": "failed",
        "error": str(exc),
        "processed_count": len(results),
        "updated_at": storage.now_iso(),
        "completed_at": storage.now_iso(),
    }
    storage.write_json(run_dir / "run_meta.json", run_meta)
    return _write_run_payload(run_dir, run_meta, results)


def _is_stale_running_run(run_dir: Path, run_meta: dict[str, Any]) -> bool:
    if run_meta.get("status") != "running":
        return False
    # 运行中的任务会定期重写 run_meta.json；超过阈值没有更新基本可以认为后台任务已中断。
    try:
        last_update = (run_dir / "run_meta.json").stat().st_mtime
    except OSError:
        return True
    return time.time() - last_update > STALE_RUNNING_SECONDS


def mark_cleaning_run_interrupted(session_id: str, run_id: str) -> dict[str, Any]:
    run_dir, run_meta = _load_run_meta(session_id, run_id)
    if run_meta.get("status") != "running":
        return read_cleaning_run(session_id, run_id)

    results = _read_partial_results(run_dir)
    run_meta = {
        **run_meta,
        "status": "interrupted",
        "error": "后台清洗任务长时间没有更新，可能已被后端重启或进程退出中断",
        "processed_count": len(results),
        "current_event_id": None,
        "updated_at": storage.now_iso(),
        "completed_at": storage.now_iso(),
    }
    storage.write_json(run_dir / "run_meta.json", run_meta)
    return _write_run_payload(run_dir, run_meta, results)


def run_cleaning_job(session_id: str, run_id: str) -> None:
    try:
        process_cleaning_run(session_id, run_id)
    except Exception as exc:  # 后台任务失败时把状态落盘，前端轮询能看到失败原因。
        mark_cleaning_run_failed(session_id, run_id, exc)


def create_cleaning_run(session_id: str, mode: str = "fast") -> dict[str, Any]:
    run = start_cleaning_run(session_id, mode=mode)
    return process_cleaning_run(session_id, run["run"]["run_id"])


def read_cleaning_run(session_id: str, run_id: str) -> dict[str, Any]:
    run_dir, run_meta = _load_run_meta(session_id, run_id)
    if _is_stale_running_run(run_dir, run_meta):
        return mark_cleaning_run_interrupted(session_id, run_id)

    payload = storage.read_json(run_dir / "results.json")
    if payload is not None:
        return _mark_payload_stale_if_dataset_changed(session_id, payload)

    results = _read_partial_results(run_dir)
    payload = {"run": run_meta, "summary": _summary_from_results(results, total=run_meta.get("event_count")), "results": results}
    return _mark_payload_stale_if_dataset_changed(session_id, payload)


def _mark_payload_stale_if_dataset_changed(session_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    run_meta = payload.get("run") or {}
    if not run_meta:
        return payload

    status = run_meta.get("status")
    if status == "running":
        return payload

    current_event_count = len(_session_event_dirs(session_id))
    recorded_event_count = run_meta.get("event_count")
    if recorded_event_count in {None, current_event_count}:
        return payload

    stale_run = {
        **run_meta,
        "status": "stale",
        "current_event_count": current_event_count,
        "stale_reason": "当前事件目录数量已变化，旧清洗结果不再对应当前数据集",
    }
    stale_summary = {
        "total": current_event_count,
        "processed": 0,
        "keep": 0,
        "review": 0,
        "reject": 0,
        "invalid": 0,
        "audio_ready": 0,
        "radar_usable": 0,
        "heart_rate_ready": 0,
    }
    return {"run": stale_run, "summary": stale_summary, "results": []}


def latest_cleaning_run(session_id: str) -> dict[str, Any]:
    latest_dir = _latest_run_dir(session_id)
    if latest_dir is None:
        return {"run": None, "summary": None, "results": []}
    return read_cleaning_run(session_id, latest_dir.name)


def _latest_run_dir(session_id: str) -> Path | None:
    root = _cleaning_root(session_id)
    if not root.exists():
        return None
    run_dirs = [path for path in root.iterdir() if path.is_dir() and (path / "run_meta.json").exists()]
    if not run_dirs:
        return None
    return max(run_dirs, key=lambda path: (path / "run_meta.json").stat().st_mtime)


def latest_cleaning_status(session_id: str) -> dict[str, Any]:
    """读取最新清洗任务状态，不携带事件级结果。"""
    latest_dir = _latest_run_dir(session_id)
    if latest_dir is None:
        return {"run": None, "summary": None}

    run_meta = storage.read_json(latest_dir / "run_meta.json", {})
    if _is_stale_running_run(latest_dir, run_meta):
        interrupted = mark_cleaning_run_interrupted(session_id, latest_dir.name)
        return {"run": interrupted.get("run"), "summary": interrupted.get("summary")}

    summary = storage.read_json(latest_dir / "summary.json")
    if summary is None:
        legacy_payload = storage.read_json(latest_dir / "results.json", {})
        summary = legacy_payload.get("summary") or _summary_from_results([], total=run_meta.get("event_count"))

    payload = _mark_payload_stale_if_dataset_changed(
        session_id,
        {"run": run_meta, "summary": summary, "results": []},
    )
    return {"run": payload.get("run"), "summary": payload.get("summary")}


@lru_cache(maxsize=12)
def _read_result_file_cached(path_text: str, modified_ns: int, size_bytes: int) -> tuple[dict[str, Any], ...]:
    """按文件版本缓存结果，翻页和筛选时避免重复解析整个 JSONL。"""
    del modified_ns, size_bytes
    path = Path(path_text)
    if path.name == "event_results.jsonl":
        results: list[dict[str, Any]] = []
        with path.open("r", encoding="utf-8") as file:
            for line in file:
                try:
                    results.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        return tuple(results)

    payload = storage.read_json(path, {})
    return tuple(payload.get("results") or [])


def _read_run_results_cached(run_dir: Path) -> tuple[dict[str, Any], ...]:
    results_path = run_dir / "event_results.jsonl"
    if not results_path.exists():
        results_path = run_dir / "results.json"
    if not results_path.exists():
        return ()
    stat = results_path.stat()
    return _read_result_file_cached(str(results_path), stat.st_mtime_ns, stat.st_size)


def _pending_queue_row(event_dir: Path, session_id: str) -> dict[str, Any]:
    summary = storage.read_event_summary(
        event_dir,
        session_id=session_id,
        include_alignment_payload=False,
    )
    return {
        "event_id": event_dir.name,
        "suggestion": "pending",
        "audio": {"snore_score": None, "label": "pending", "reason": "尚未运行清洗"},
        "radar": {
            "quality": {"grade": "pending" if summary["files"].get("radar_bin") else "missing"},
            "frame_count": summary.get("radar_frame_count"),
        },
        "heart_rate": {"status": "pending" if summary["files"].get("heart_rate_dir") else "missing"},
        "reason": "尚未运行清洗",
        "files": summary.get("files", {}),
    }


def _completed_queue_row(event_dir: Path, result: dict[str, Any]) -> dict[str, Any]:
    """给清洗结果补充列表展示所需的轻量文件状态。"""
    return {
        **result,
        "files": {
            "audio_wav": (event_dir / "audio.wav").exists(),
            "radar_bin": (event_dir / "radar_frames.bin").exists(),
            "heart_rate_dir": (event_dir / "heart_rate").exists(),
            "alignment": (event_dir / "alignment.json").exists(),
        },
    }


def latest_cleaning_queue_page(
    session_id: str,
    *,
    offset: int = 0,
    limit: int = 50,
    suggestion: str = "all",
    search: str = "",
) -> dict[str, Any]:
    """分页返回清洗队列；未处理事件在服务端合并为 pending 行。"""
    safe_offset = max(0, int(offset))
    safe_limit = max(1, min(200, int(limit)))
    normalized_search = search.strip().lower()
    normalized_suggestion = suggestion if suggestion in {"keep", "review", "reject", "invalid", "pending"} else "all"
    status_payload = latest_cleaning_status(session_id)
    run_meta = status_payload.get("run") or {}
    latest_dir = _latest_run_dir(session_id)
    results = () if run_meta.get("status") == "stale" or latest_dir is None else _read_run_results_cached(latest_dir)
    results_by_event = {str(result.get("event_id")): result for result in results if result.get("event_id")}

    event_dirs = _session_event_dirs(session_id)
    candidates: list[tuple[Path, dict[str, Any] | None]] = []
    for event_dir in event_dirs:
        event_id = event_dir.name
        if normalized_search and normalized_search not in event_id.lower():
            continue
        result = results_by_event.get(event_id)
        row_suggestion = str((result or {}).get("suggestion") or "pending")
        if normalized_suggestion != "all" and row_suggestion != normalized_suggestion:
            continue
        candidates.append((event_dir, result))

    if candidates and safe_offset >= len(candidates):
        safe_offset = ((len(candidates) - 1) // safe_limit) * safe_limit
    selected = candidates[safe_offset : safe_offset + safe_limit]
    items = [
        _completed_queue_row(event_dir, result) if result is not None else _pending_queue_row(event_dir, session_id)
        for event_dir, result in selected
    ]
    next_offset = safe_offset + len(items)
    has_more = next_offset < len(candidates)
    return {
        **status_payload,
        "items": items,
        "total": len(candidates),
        "dataset_total": len(event_dirs),
        "offset": safe_offset,
        "limit": safe_limit,
        "has_more": has_more,
        "next_offset": next_offset if has_more else None,
    }


def latest_cleaning_results_by_event(session_id: str) -> dict[str, dict[str, Any]]:
    """返回最近一次有效清洗结果索引，供标注页叠加模型建议。"""
    status_payload = latest_cleaning_status(session_id)
    run_meta = status_payload.get("run") or {}
    latest_dir = _latest_run_dir(session_id)
    if run_meta.get("status") == "stale" or latest_dir is None:
        return {}

    return {
        str(result.get("event_id")): result
        for result in _read_run_results_cached(latest_dir)
        if result.get("event_id")
    }
