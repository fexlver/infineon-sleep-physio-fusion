from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any


DATA_FRAME_MAGIC = 0x534C5044
DATA_FRAME_HEADER_LEN = 36
SENSOR_ID_RADAR_EXTERNAL = 4
HEADER_STRUCT = struct.Struct("<IHHHHQIIII")
U32_STRUCT = struct.Struct("<I")

DEFAULT_MIN_FRAME_COUNT = 300
DEFAULT_MIN_WINDOW_SECONDS = 10.0
DEFAULT_MAX_LOSS_RATIO = 0.02


@dataclass(frozen=True)
class RadarFrame:
    sequence_id: int
    timestamp_us: int
    sample_rate_hz: int
    samples: tuple[int, ...]


@dataclass(frozen=True)
class RadarDiagnosticResult:
    event_dir: Path
    report: dict[str, Any]
    frame_rows: list[dict[str, Any]]
    plot_series: dict[str, list[float]]


def read_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    with path.open("r", encoding="utf-8") as file:
        return json.load(file)


def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    index = min(len(values) - 1, max(0, int(round((len(values) - 1) * q))))
    return sorted(values)[index]


def mean_std(values: tuple[int, ...] | list[float]) -> tuple[float, float]:
    if not values:
        return 0.0, 0.0
    count = len(values)
    total = float(sum(values))
    total_sq = float(sum(float(value) * float(value) for value in values))
    mean = total / count
    variance = max(0.0, total_sq / count - mean * mean)
    return mean, math.sqrt(variance)


def parse_radar_frames_bin(path: Path) -> list[RadarFrame]:
    """解析 collector 写出的 radar_frames.bin，每帧前 4 字节是原始 UDP 包长度。"""
    frames: list[RadarFrame] = []
    with path.open("rb") as file:
        while True:
            length_bytes = file.read(U32_STRUCT.size)
            if not length_bytes:
                break
            if len(length_bytes) != U32_STRUCT.size:
                raise ValueError("truncated frame length prefix")

            packet_len = U32_STRUCT.unpack(length_bytes)[0]
            packet = file.read(packet_len)
            if len(packet) != packet_len:
                raise ValueError(f"truncated radar packet: expected {packet_len}, got {len(packet)}")
            if packet_len < DATA_FRAME_HEADER_LEN:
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
            ) = HEADER_STRUCT.unpack_from(packet)

            if magic != DATA_FRAME_MAGIC:
                raise ValueError(f"invalid radar magic: 0x{magic:08x}")
            if header_len != DATA_FRAME_HEADER_LEN:
                raise ValueError(f"invalid radar header length: {header_len}")
            if sensor_id != SENSOR_ID_RADAR_EXTERNAL:
                raise ValueError(f"unexpected radar sensor id: {sensor_id}")
            if packet_len != header_len + payload_len:
                raise ValueError(f"invalid radar packet length: {packet_len}")
            if payload_len % 2 != 0:
                raise ValueError(f"radar payload is not uint16 aligned: {payload_len}")

            sample_count = payload_len // 2
            samples = struct.unpack_from(f"<{sample_count}H", packet, header_len)
            frames.append(
                RadarFrame(
                    sequence_id=sequence_id,
                    timestamp_us=timestamp_us,
                    sample_rate_hz=sample_rate_hz,
                    samples=samples,
                )
            )
    return frames


def missing_count_from_ranges(ranges: list[list[int]] | None) -> int:
    total = 0
    for item in ranges or []:
        if len(item) != 2:
            continue
        start, end = int(item[0]), int(item[1])
        total += max(0, end - start + 1)
    return total


def build_frame_rows(frames: list[RadarFrame]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    start_us = frames[0].timestamp_us if frames else 0
    previous_samples: tuple[int, ...] | None = None

    for frame in frames:
        frame_mean, frame_std = mean_std(frame.samples)
        diff_rms = None
        if previous_samples is not None and len(previous_samples) == len(frame.samples):
            diff_rms = math.sqrt(
                sum((current - previous) ** 2 for current, previous in zip(frame.samples, previous_samples))
                / len(frame.samples)
            )
        rows.append(
            {
                "time_s": round((frame.timestamp_us - start_us) / 1_000_000, 6),
                "timestamp_us": frame.timestamp_us,
                "sequence_id": frame.sequence_id,
                "sample_rate_hz": frame.sample_rate_hz,
                "sample_count": len(frame.samples),
                "frame_mean": frame_mean,
                "frame_std": frame_std,
                "frame_min": min(frame.samples) if frame.samples else None,
                "frame_max": max(frame.samples) if frame.samples else None,
                "frame_span": (max(frame.samples) - min(frame.samples)) if frame.samples else None,
                "diff_rms_from_prev": diff_rms,
            }
        )
        previous_samples = frame.samples
    return rows


def temporal_bin_stats(frames: list[RadarFrame]) -> dict[str, Any]:
    """计算每个采样点沿时间轴的变化，用来判断雷达是不是有动态信号。"""
    if not frames:
        return {"supported": False, "reason": "no_frames"}

    sample_count = len(frames[0].samples)
    if sample_count == 0 or any(len(frame.samples) != sample_count for frame in frames):
        return {"supported": False, "reason": "inconsistent_sample_count"}

    frame_count = len(frames)
    sums = [0.0] * sample_count
    sums_sq = [0.0] * sample_count
    for frame in frames:
        for index, value in enumerate(frame.samples):
            sums[index] += value
            sums_sq[index] += value * value

    means = [value / frame_count for value in sums]
    stds = [
        math.sqrt(max(0.0, sums_sq[index] / frame_count - means[index] * means[index]))
        for index in range(sample_count)
    ]
    top_bins = [
        {"bin_index": index, "temporal_std": round(value, 6)}
        for index, value in sorted(enumerate(stds), key=lambda item: item[1], reverse=True)[:12]
    ]
    return {
        "supported": True,
        "sample_count": sample_count,
        "temporal_std_mean": sum(stds) / len(stds),
        "temporal_std_median": statistics.median(stds),
        "temporal_std_p95": percentile(stds, 0.95),
        "temporal_std_max": max(stds),
        "top_dynamic_bins": top_bins,
        "bin_means": means,
        "bin_stds": stds,
    }


def estimate_low_frequency_periodicity(
    frames: list[RadarFrame],
    bin_stats: dict[str, Any],
    top_bin_count: int = 16,
) -> dict[str, Any]:
    """在动态最明显的距离采样点上估计低频周期，粗略对应呼吸节律候选。"""
    if not frames or not bin_stats.get("supported"):
        return {"candidate": False, "reason": "no_supported_signal"}

    duration_s = (frames[-1].timestamp_us - frames[0].timestamp_us) / 1_000_000 if len(frames) > 1 else 0.0
    if duration_s < DEFAULT_MIN_WINDOW_SECONDS:
        return {"candidate": False, "reason": "window_too_short", "duration_s": duration_s}

    top_bins = [
        index
        for index, _value in sorted(
            enumerate(bin_stats["bin_stds"]),
            key=lambda item: item[1],
            reverse=True,
        )[:top_bin_count]
    ]
    bin_means = bin_stats["bin_means"]
    signal = [
        sum(frame.samples[index] - bin_means[index] for index in top_bins) / len(top_bins)
        for frame in frames
    ]
    signal_mean = sum(signal) / len(signal)
    signal = [value - signal_mean for value in signal]
    signal_energy = sum(value * value for value in signal)
    if signal_energy <= 1e-9:
        return {"candidate": False, "reason": "signal_energy_too_low"}

    times_s = [(frame.timestamp_us - frames[0].timestamp_us) / 1_000_000 for frame in frames]
    candidates: list[tuple[float, float]] = []
    for step in range(8, 61):
        frequency_hz = step / 100.0
        real = sum(value * math.cos(2 * math.pi * frequency_hz * time_s) for value, time_s in zip(signal, times_s))
        imag = sum(value * math.sin(2 * math.pi * frequency_hz * time_s) for value, time_s in zip(signal, times_s))
        # 归一化后大致表示该频率解释了多少低频变化能量。
        score = 2 * (real * real + imag * imag) / (len(signal) * signal_energy)
        candidates.append((score, frequency_hz))

    best_score, best_frequency = max(candidates, key=lambda item: item[0])
    if best_score >= 0.25:
        confidence = "moderate"
    elif best_score >= 0.15:
        confidence = "weak"
    else:
        confidence = "uncertain"

    return {
        "candidate": best_score >= 0.15,
        "frequency_hz": round(best_frequency, 4),
        "breaths_per_min": round(best_frequency * 60, 2),
        "score": round(best_score, 6),
        "confidence": confidence,
        "top_bins_used": top_bins,
        "note": "12 秒事件窗只能做粗略估计，不能当医学呼吸率。",
    }


def classify_motion(diff_rms_values: list[float]) -> dict[str, Any]:
    p50 = percentile(diff_rms_values, 0.5)
    p95 = percentile(diff_rms_values, 0.95)
    max_value = max(diff_rms_values) if diff_rms_values else None
    if p95 is None:
        level = "unknown"
    elif p95 >= 15.0 or (max_value is not None and max_value >= 30.0):
        level = "large_motion"
    elif p95 >= 3.0:
        level = "small_motion_or_breathing"
    elif p95 >= 0.5:
        level = "very_small_motion"
    else:
        level = "near_static"
    return {
        "level": level,
        "diff_rms_median": p50,
        "diff_rms_p95": p95,
        "diff_rms_max": max_value,
    }


def quality_grade(report: dict[str, Any]) -> dict[str, Any]:
    radar = report["radar"]
    signal = report["signal"]
    reasons: list[str] = []

    packet_ok = True
    if not radar["has_radar_bin"]:
        packet_ok = False
        reasons.append("缺少 radar_frames.bin")
    if radar["parsed_frame_count"] < DEFAULT_MIN_FRAME_COUNT:
        packet_ok = False
        reasons.append(f"雷达帧数偏少：{radar['parsed_frame_count']} < {DEFAULT_MIN_FRAME_COUNT}")
    if radar["time_span_s"] is not None and radar["time_span_s"] < DEFAULT_MIN_WINDOW_SECONDS:
        packet_ok = False
        reasons.append(f"雷达窗口偏短：{radar['time_span_s']:.3f}s")
    if radar["pre_window_incomplete"]:
        packet_ok = False
        reasons.append("触发前 2 秒雷达窗口不完整")
    if radar["loss_ratio"] is not None and radar["loss_ratio"] > DEFAULT_MAX_LOSS_RATIO:
        packet_ok = False
        reasons.append(f"雷达丢包比例偏高：{radar['loss_ratio']:.3%}")

    signal_ok = True
    if signal["status"] in {"frozen", "near_static"}:
        signal_ok = False
        reasons.append("雷达信号近似不变，可能没有有效人体反射或设备未动")

    if packet_ok and signal_ok:
        grade = "usable"
        summary = "可用：帧完整、丢包少，且信号存在时间变化。"
    elif radar["has_radar_bin"] and radar["parsed_frame_count"] > 0:
        grade = "partially_usable"
        summary = "部分可用：文件能解析，但存在质量或信号问题，需要人工复核。"
    else:
        grade = "unusable"
        summary = "不可用：缺少雷达文件或无法解析有效帧。"

    return {
        "grade": grade,
        "summary": summary,
        "packet_ok": packet_ok,
        "signal_ok": signal_ok,
        "reasons": reasons,
    }


def diagnose_event(event_dir: Path) -> RadarDiagnosticResult:
    event_dir = event_dir.resolve()
    audio_meta = read_json(event_dir / "audio_meta.json", {})
    radar_meta = read_json(event_dir / "meta.json", {})
    radar_window = radar_meta.get("radar_window") or {}
    audio_query = audio_meta.get("query") or {}
    radar_bin = event_dir / "radar_frames.bin"

    frames = parse_radar_frames_bin(radar_bin) if radar_bin.exists() else []
    frame_rows = build_frame_rows(frames)
    bin_stats = temporal_bin_stats(frames)
    diff_rms_values = [
        float(row["diff_rms_from_prev"])
        for row in frame_rows
        if row.get("diff_rms_from_prev") is not None
    ]
    motion = classify_motion(diff_rms_values)
    respiration = estimate_low_frequency_periodicity(frames, bin_stats)

    all_mins = [row["frame_min"] for row in frame_rows if row["frame_min"] is not None]
    all_maxes = [row["frame_max"] for row in frame_rows if row["frame_max"] is not None]
    frame_stds = [float(row["frame_std"]) for row in frame_rows]
    frame_means = [float(row["frame_mean"]) for row in frame_rows]

    temporal_std_median = bin_stats.get("temporal_std_median") if bin_stats.get("supported") else None
    diff_p95 = motion.get("diff_rms_p95")
    if not frames:
        signal_status = "missing"
    elif all_maxes and all_mins and max(all_maxes) - min(all_mins) < 5:
        signal_status = "frozen"
    elif (temporal_std_median is not None and temporal_std_median < 0.5) and (diff_p95 is None or diff_p95 < 0.5):
        signal_status = "near_static"
    else:
        signal_status = "active"

    parsed_missing_count = 0
    if frames:
        sorted_sequences = sorted(frame.sequence_id for frame in frames)
        for previous, current in zip(sorted_sequences, sorted_sequences[1:]):
            parsed_missing_count += max(0, current - previous - 1)

    meta_missing_count = missing_count_from_ranges(radar_window.get("missing_sequence_ranges"))
    first_sequence_id = frames[0].sequence_id if frames else radar_window.get("first_sequence_id")
    last_sequence_id = frames[-1].sequence_id if frames else radar_window.get("last_sequence_id")
    expected_count = None
    if first_sequence_id is not None and last_sequence_id is not None:
        expected_count = int(last_sequence_id) - int(first_sequence_id) + 1
    missing_count = max(parsed_missing_count, meta_missing_count)
    loss_ratio = (missing_count / expected_count) if expected_count else None
    time_span_s = None
    if len(frames) > 1:
        time_span_s = round((frames[-1].timestamp_us - frames[0].timestamp_us) / 1_000_000, 6)

    report: dict[str, Any] = {
        "event_id": event_dir.name,
        "event_dir": event_dir.as_posix(),
        "audio": {
            "status": "ready" if (event_dir / "audio.wav").exists() else "missing",
            "confidence": audio_query.get("confidence"),
            "max_db": audio_query.get("max_db"),
            "duration_ms": audio_query.get("duration_ms"),
            "received_at_unix_ms": audio_meta.get("received_at_unix_ms"),
        },
        "radar": {
            "has_radar_bin": radar_bin.exists(),
            "has_radar_npy": (event_dir / "radar_frames.npy").exists(),
            "parsed_frame_count": len(frames),
            "meta_frame_count": radar_window.get("frame_count"),
            "time_span_s": time_span_s,
            "first_sequence_id": first_sequence_id,
            "last_sequence_id": last_sequence_id,
            "missing_count": missing_count,
            "loss_ratio": loss_ratio,
            "pre_window_incomplete": bool(radar_window.get("pre_window_incomplete")),
            "sample_rate_hz_values": sorted({frame.sample_rate_hz for frame in frames}),
            "sample_count_values": sorted({len(frame.samples) for frame in frames}),
        },
        "signal": {
            "status": signal_status,
            "sample_min": min(all_mins) if all_mins else None,
            "sample_max": max(all_maxes) if all_maxes else None,
            "frame_mean_min": min(frame_means) if frame_means else None,
            "frame_mean_max": max(frame_means) if frame_means else None,
            "frame_std_mean": sum(frame_stds) / len(frame_stds) if frame_stds else None,
            "temporal_std_mean": bin_stats.get("temporal_std_mean"),
            "temporal_std_median": bin_stats.get("temporal_std_median"),
            "temporal_std_p95": bin_stats.get("temporal_std_p95"),
            "temporal_std_max": bin_stats.get("temporal_std_max"),
            "top_dynamic_bins": bin_stats.get("top_dynamic_bins", []),
        },
        "motion": motion,
        "respiration_candidate": respiration,
    }
    report["quality"] = quality_grade(report)

    plot_series = {
        "time_s": [float(row["time_s"]) for row in frame_rows],
        "frame_mean": frame_means,
        "frame_std": frame_stds,
        "diff_rms": [float(row["diff_rms_from_prev"] or 0.0) for row in frame_rows],
    }
    return RadarDiagnosticResult(event_dir=event_dir, report=report, frame_rows=frame_rows, plot_series=plot_series)


def write_frame_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "time_s",
        "timestamp_us",
        "sequence_id",
        "sample_rate_hz",
        "sample_count",
        "frame_mean",
        "frame_std",
        "frame_min",
        "frame_max",
        "frame_span",
        "diff_rms_from_prev",
    ]
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def scaled_points(x_values: list[float], y_values: list[float], x: int, y: int, width: int, height: int) -> str:
    if not x_values or not y_values:
        return ""
    x_min, x_max = min(x_values), max(x_values)
    y_min, y_max = min(y_values), max(y_values)
    x_span = x_max - x_min or 1.0
    y_span = y_max - y_min or 1.0
    points = []
    for x_value, y_value in zip(x_values, y_values):
        px = x + (x_value - x_min) / x_span * width
        py = y + height - (y_value - y_min) / y_span * height
        points.append(f"{px:.2f},{py:.2f}")
    return " ".join(points)


def write_signal_svg(path: Path, report: dict[str, Any], series: dict[str, list[float]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    time_s = series["time_s"]
    panels = [
        ("帧均值变化", "frame_mean", "#2563eb"),
        ("帧内标准差", "frame_std", "#16a34a"),
        ("相邻帧差分 RMS", "diff_rms", "#dc2626"),
    ]
    width = 920
    panel_height = 170
    left = 64
    plot_width = 800
    svg_height = 90 + panel_height * len(panels)
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{svg_height}" viewBox="0 0 {width} {svg_height}">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        f'<text x="24" y="32" font-size="20" font-family="Arial" fill="#111827">雷达事件诊断：{report["event_id"]}</text>',
        f'<text x="24" y="56" font-size="13" font-family="Arial" fill="#4b5563">结论：{report["quality"]["grade"]} - {report["quality"]["summary"]}</text>',
    ]
    for index, (title, key, color) in enumerate(panels):
        top = 78 + index * panel_height
        values = series[key]
        points = scaled_points(time_s, values, left, top + 24, plot_width, 100)
        value_min = min(values) if values else 0.0
        value_max = max(values) if values else 0.0
        lines.extend(
            [
                f'<text x="24" y="{top + 16}" font-size="14" font-family="Arial" fill="#111827">{title}</text>',
                f'<rect x="{left}" y="{top + 24}" width="{plot_width}" height="100" fill="#f9fafb" stroke="#d1d5db"/>',
                f'<polyline points="{points}" fill="none" stroke="{color}" stroke-width="1.5"/>',
                f'<text x="{left}" y="{top + 142}" font-size="11" font-family="Arial" fill="#6b7280">0s</text>',
                f'<text x="{left + plot_width - 42}" y="{top + 142}" font-size="11" font-family="Arial" fill="#6b7280">{time_s[-1] if time_s else 0:.2f}s</text>',
                f'<text x="{left + plot_width + 10}" y="{top + 48}" font-size="11" font-family="Arial" fill="#6b7280">max {value_max:.3f}</text>',
                f'<text x="{left + plot_width + 10}" y="{top + 108}" font-size="11" font-family="Arial" fill="#6b7280">min {value_min:.3f}</text>',
            ]
        )
    lines.append("</svg>")
    path.write_text("\n".join(lines), encoding="utf-8")


def write_outputs(result: RadarDiagnosticResult, output_dir: Path | None = None) -> dict[str, str]:
    output_dir = output_dir or (result.event_dir / "diagnostics")
    output_dir.mkdir(parents=True, exist_ok=True)
    report_path = output_dir / "radar_diagnostic.json"
    csv_path = output_dir / "radar_frame_summary.csv"
    svg_path = output_dir / "radar_signal.svg"

    report_path.write_text(json.dumps(result.report, ensure_ascii=False, indent=2), encoding="utf-8")
    write_frame_csv(csv_path, result.frame_rows)
    write_signal_svg(svg_path, result.report, result.plot_series)
    return {
        "report": report_path.as_posix(),
        "frame_csv": csv_path.as_posix(),
        "signal_svg": svg_path.as_posix(),
    }


def format_console_summary(report: dict[str, Any], outputs: dict[str, str] | None = None) -> str:
    radar = report["radar"]
    signal = report["signal"]
    motion = report["motion"]
    respiration = report["respiration_candidate"]
    lines = [
        f"事件：{report['event_id']}",
        f"质量：{report['quality']['grade']} - {report['quality']['summary']}",
        f"雷达帧：{radar['parsed_frame_count']} 帧，时间跨度 {radar['time_span_s']}s，丢包比例 {radar['loss_ratio'] if radar['loss_ratio'] is not None else 'unknown'}",
        f"信号：{signal['status']}，样本范围 {signal['sample_min']}..{signal['sample_max']}，动态最强采样点 {signal['top_dynamic_bins'][:3]}",
        f"体动：{motion['level']}，diff_rms_p95={motion['diff_rms_p95']}",
        f"疑似呼吸周期：{respiration.get('candidate')}，{respiration.get('breaths_per_min')} bpm，score={respiration.get('score')}",
    ]
    if report["quality"]["reasons"]:
        lines.append("需要复核：" + "；".join(report["quality"]["reasons"]))
    if outputs:
        lines.extend(
            [
                f"报告：{outputs['report']}",
                f"逐帧表：{outputs['frame_csv']}",
                f"波形图：{outputs['signal_svg']}",
            ]
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="诊断一个事件目录中的雷达数据是否可用。")
    parser.add_argument("event_dir", type=Path, help="事件目录，例如 data/subjects/.../events/<event_id>")
    parser.add_argument("--output-dir", type=Path, default=None, help="输出目录，默认写到事件目录 diagnostics/")
    parser.add_argument("--no-write", action="store_true", help="只在终端输出摘要，不写 JSON/CSV/SVG")
    args = parser.parse_args(argv)

    result = diagnose_event(args.event_dir)
    outputs = None if args.no_write else write_outputs(result, args.output_dir)
    print(format_console_summary(result.report, outputs))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
