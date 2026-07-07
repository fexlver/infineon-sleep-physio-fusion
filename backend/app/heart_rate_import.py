from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email import policy
from email.parser import BytesParser
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import alignment, db, storage


DEFAULT_TIMEZONE = "Asia/Hong_Kong"


@dataclass(frozen=True)
class UploadFilePayload:
    filename: str
    content: bytes


@dataclass(frozen=True)
class HeartRateSample:
    source_at: datetime
    aligned_at: datetime
    heart_rate: float | None = None
    rr_ms: float | None = None


@dataclass(frozen=True)
class EventWindow:
    event_id: str
    event_dir: Path
    trigger_at: datetime


def _decode_csv_bytes(content: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    return content.decode("utf-8", errors="replace")


def parse_multipart_form(content_type: str, body: bytes) -> tuple[dict[str, str], dict[str, UploadFilePayload]]:
    """使用标准库解析简单 multipart，避免额外依赖 python-multipart。"""
    if "multipart/form-data" not in content_type.lower():
        raise ValueError("heart_rate_import_requires_multipart_form_data")

    raw_message = (
        f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8")
        + body
    )
    message = BytesParser(policy=policy.default).parsebytes(raw_message)
    fields: dict[str, str] = {}
    files: dict[str, UploadFilePayload] = {}
    for part in message.iter_parts():
        name = part.get_param("name", header="content-disposition")
        if not name:
            continue
        payload = part.get_payload(decode=True) or b""
        filename = part.get_filename()
        if filename:
            files[name] = UploadFilePayload(filename=filename, content=payload)
        else:
            fields[name] = payload.decode("utf-8", errors="replace").strip()
    return fields, files


def _csv_rows(text: str) -> list[list[str]]:
    return [[cell.strip() for cell in row] for row in csv.reader(io.StringIO(text))]


def _lower_cells(row: list[str]) -> list[str]:
    return [cell.strip().lower() for cell in row]


def _find_metadata(rows: list[list[str]]) -> tuple[str, str]:
    for index, row in enumerate(rows[:-1]):
        lower = _lower_cells(row)
        if "date" in lower and "start time" in lower:
            values = rows[index + 1]
            date_index = lower.index("date")
            start_index = lower.index("start time")
            if date_index < len(values) and start_index < len(values):
                return values[date_index], values[start_index]
    raise ValueError("heart_rate_csv_missing_date_or_start_time")


def _parse_start_datetime(rows: list[list[str]], tz: ZoneInfo) -> datetime:
    date_text, time_text = _find_metadata(rows)
    try:
        date_value = datetime.strptime(date_text, "%Y-%m-%d").date()
        time_value = datetime.strptime(time_text.split()[0], "%H:%M:%S").time()
    except ValueError as exc:
        raise ValueError(f"invalid_heart_rate_start_time: {date_text} {time_text}") from exc
    return datetime.combine(date_value, time_value, tzinfo=tz)


def _find_header(rows: list[list[str]], required: tuple[str, ...]) -> tuple[int, list[str]]:
    required_set = set(required)
    for index, row in enumerate(rows):
        lower = _lower_cells(row)
        if required_set.issubset(set(lower)):
            return index, lower
    raise ValueError(f"missing_csv_detail_header: {','.join(required)}")


def _to_float(value: Any) -> float | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _time_token(value: str) -> str:
    return str(value or "").strip().split()[0]


def _datetime_from_clock(start_at: datetime, clock_text: str, previous: datetime | None) -> datetime | None:
    token = _time_token(clock_text)
    if not token:
        return None
    try:
        time_value = datetime.strptime(token, "%H:%M:%S").time()
    except ValueError:
        return None
    candidate = datetime.combine(start_at.date(), time_value, tzinfo=start_at.tzinfo)
    if previous and candidate < previous - timedelta(hours=12):
        candidate += timedelta(days=1)
    return candidate


def parse_heart_rate_csv(content: bytes, tz: ZoneInfo, offset_s: float) -> list[HeartRateSample]:
    rows = _csv_rows(_decode_csv_bytes(content))
    start_at = _parse_start_datetime(rows, tz)
    header_index, header = _find_header(rows, ("time", "second", "hr (bpm)"))
    time_index = header.index("time")
    second_index = header.index("second")
    hr_index = header.index("hr (bpm)")
    offset = timedelta(seconds=offset_s)

    samples: list[HeartRateSample] = []
    previous: datetime | None = None
    for row in rows[header_index + 1 :]:
        if max(time_index, second_index, hr_index) >= len(row):
            continue
        heart_rate = _to_float(row[hr_index])
        if heart_rate is None:
            continue
        second_value = _to_float(row[second_index])
        if second_value is not None:
            source_at = start_at + timedelta(seconds=second_value)
        else:
            source_at = _datetime_from_clock(start_at, row[time_index], previous)
            if source_at is None:
                continue
        previous = source_at
        samples.append(
            HeartRateSample(
                source_at=source_at,
                aligned_at=source_at + offset,
                heart_rate=heart_rate,
            )
        )
    return samples


def parse_rri_csv(content: bytes, tz: ZoneInfo, offset_s: float) -> list[HeartRateSample]:
    rows = _csv_rows(_decode_csv_bytes(content))
    start_at = _parse_start_datetime(rows, tz)
    header_index, header = _find_header(rows, ("time", "rri"))
    time_index = header.index("time")
    rri_index = header.index("rri")
    offset = timedelta(seconds=offset_s)

    samples: list[HeartRateSample] = []
    previous: datetime | None = None
    for row in rows[header_index + 1 :]:
        if max(time_index, rri_index) >= len(row):
            continue
        rr_ms = _to_float(row[rri_index])
        if rr_ms is None:
            continue
        source_at = _datetime_from_clock(start_at, row[time_index], previous)
        if source_at is None:
            continue
        previous = source_at
        samples.append(
            HeartRateSample(
                source_at=source_at,
                aligned_at=source_at + offset,
                rr_ms=rr_ms,
            )
        )
    return samples


def _event_trigger_time(event_dir: Path) -> datetime | None:
    audio_meta = storage.read_json(event_dir / "audio_meta.json", {})
    trigger_us = (audio_meta.get("radar_event") or {}).get("trigger_cloud_timestamp_us")
    if trigger_us is not None:
        try:
            return datetime.fromtimestamp(int(trigger_us) / 1_000_000, tz=timezone.utc)
        except (TypeError, ValueError, OSError):
            pass
    received_ms = audio_meta.get("received_at_unix_ms")
    if received_ms is not None:
        try:
            return datetime.fromtimestamp(int(received_ms) / 1000, tz=timezone.utc)
        except (TypeError, ValueError, OSError):
            return None
    return None


def _session_events(session_id: str) -> list[EventWindow]:
    events_root = storage.session_events_dir(session_id)
    if not events_root.exists():
        return []
    events: list[EventWindow] = []
    for event_dir in sorted(events_root.iterdir()):
        if not event_dir.is_dir():
            continue
        trigger_at = _event_trigger_time(event_dir)
        if trigger_at is None:
            continue
        events.append(EventWindow(event_id=event_dir.name, event_dir=event_dir, trigger_at=trigger_at))
    return events


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _sample_range(samples: list[HeartRateSample]) -> dict[str, str | None]:
    if not samples:
        return {
            "source_start_at": None,
            "source_end_at": None,
            "aligned_start_at": None,
            "aligned_end_at": None,
        }
    return {
        "source_start_at": _iso(min(sample.source_at for sample in samples)),
        "source_end_at": _iso(max(sample.source_at for sample in samples)),
        "aligned_start_at": _iso(min(sample.aligned_at for sample in samples)),
        "aligned_end_at": _iso(max(sample.aligned_at for sample in samples)),
    }


def _event_range(events: list[EventWindow], pre_event_s: float, post_event_s: float) -> dict[str, str | None]:
    if not events:
        return {
            "trigger_start_at": None,
            "trigger_end_at": None,
            "window_start_at": None,
            "window_end_at": None,
        }
    first = min(event.trigger_at for event in events)
    last = max(event.trigger_at for event in events)
    return {
        "trigger_start_at": _iso(first),
        "trigger_end_at": _iso(last),
        "window_start_at": _iso(first - timedelta(seconds=pre_event_s)),
        "window_end_at": _iso(last + timedelta(seconds=post_event_s)),
    }


def _filter_window(samples: list[HeartRateSample], start_at: datetime, end_at: datetime) -> list[HeartRateSample]:
    return [sample for sample in samples if start_at <= sample.aligned_at <= end_at]


def _relative_seconds(sample: HeartRateSample, trigger_at: datetime) -> float:
    return round((sample.aligned_at - trigger_at).total_seconds(), 6)


def _csv_number(value: float | None) -> float | int | str:
    if value is None:
        return ""
    return int(value) if float(value).is_integer() else value


def _write_heart_csv(path: Path, samples: list[HeartRateSample], trigger_at: datetime) -> None:
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=("time_s", "heart_rate", "rr_ms", "source_time"))
        writer.writeheader()
        for sample in samples:
            writer.writerow(
                {
                    "time_s": _relative_seconds(sample, trigger_at),
                    "heart_rate": _csv_number(sample.heart_rate),
                    # RR 间期单独写入 rri.csv，避免详情页同时读取 heart.csv 和 rri.csv 时重复绘制同一个 RR 点。
                    "rr_ms": "",
                    "source_time": sample.source_at.isoformat(),
                }
            )


def _write_rri_csv(path: Path, samples: list[HeartRateSample], trigger_at: datetime) -> None:
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=("time_s", "rr_ms", "source_time"))
        writer.writeheader()
        for sample in samples:
            writer.writerow(
                {
                    "time_s": _relative_seconds(sample, trigger_at),
                    "rr_ms": _csv_number(sample.rr_ms),
                    "source_time": sample.source_at.isoformat(),
                }
            )


def _write_event_files(
    session_id: str,
    event: EventWindow,
    heart_samples: list[HeartRateSample],
    rri_samples: list[HeartRateSample],
    *,
    timezone_name: str,
    pre_event_s: float,
    post_event_s: float,
    offset_s: float,
) -> None:
    heart_rate_dir = event.event_dir / "heart_rate"
    heart_rate_dir.mkdir(exist_ok=True)
    if heart_samples:
        _write_heart_csv(heart_rate_dir / "heart.csv", heart_samples, event.trigger_at)
    if rri_samples:
        _write_rri_csv(heart_rate_dir / "rri.csv", rri_samples, event.trigger_at)
    storage.write_json(
        heart_rate_dir / "meta.json",
        {
            "schema_version": 1,
            "event_id": event.event_id,
            "trigger_at": event.trigger_at.isoformat(),
            "timezone": timezone_name,
            "pre_event_s": pre_event_s,
            "post_event_s": post_event_s,
            "offset_s": offset_s,
            "heart_point_count": len(heart_samples),
            "rri_point_count": len(rri_samples),
            "time_axis": "seconds_relative_to_snore_trigger",
            "updated_at": storage.now_iso(),
        },
    )
    alignment.build_event_alignment(event.event_dir)
    db.sync_session_event(session_id, event.event_id, event.event_dir)


def _has_overlap(samples: list[HeartRateSample], events: list[EventWindow], pre_event_s: float, post_event_s: float) -> bool:
    if not samples or not events:
        return False
    data_start = min(sample.aligned_at for sample in samples)
    data_end = max(sample.aligned_at for sample in samples)
    window_start = min(event.trigger_at for event in events) - timedelta(seconds=pre_event_s)
    window_end = max(event.trigger_at for event in events) + timedelta(seconds=post_event_s)
    return data_start <= window_end and data_end >= window_start


def import_heart_rate_files(
    session_id: str,
    *,
    heart_csv: bytes,
    rri_csv: bytes | None = None,
    timezone_name: str = DEFAULT_TIMEZONE,
    pre_event_s: float = 30.0,
    post_event_s: float = 120.0,
    offset_s: float = 0.0,
    dry_run: bool = False,
) -> dict[str, Any]:
    storage.session_dir(session_id)
    try:
        tz = ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"invalid_timezone: {timezone_name}") from exc

    heart_samples = parse_heart_rate_csv(heart_csv, tz, offset_s)
    rri_samples = parse_rri_csv(rri_csv, tz, offset_s) if rri_csv else []
    all_samples = [*heart_samples, *rri_samples]
    if not heart_samples:
        raise ValueError("heart_csv_has_no_heart_rate_samples")

    events = _session_events(session_id)
    matched_count = 0
    unmatched_count = 0
    written_count = 0
    examples: list[dict[str, Any]] = []
    for event in events:
        start_at = event.trigger_at - timedelta(seconds=pre_event_s)
        end_at = event.trigger_at + timedelta(seconds=post_event_s)
        heart_window = _filter_window(heart_samples, start_at, end_at)
        rri_window = _filter_window(rri_samples, start_at, end_at)
        matched = bool(heart_window or rri_window)
        if matched:
            matched_count += 1
            if not dry_run:
                _write_event_files(
                    session_id,
                    event,
                    heart_window,
                    rri_window,
                    timezone_name=timezone_name,
                    pre_event_s=pre_event_s,
                    post_event_s=post_event_s,
                    offset_s=offset_s,
                )
                written_count += 1
        else:
            unmatched_count += 1
        if len(examples) < 8:
            examples.append(
                {
                    "event_id": event.event_id,
                    "trigger_at": event.trigger_at.isoformat(),
                    "status": "matched" if matched else "no_heart_rate_window",
                    "heart_points": len(heart_window),
                    "rri_points": len(rri_window),
                }
            )

    overlap = _has_overlap(all_samples, events, pre_event_s, post_event_s)
    return {
        "schema_version": 1,
        "session_id": session_id,
        "timezone": timezone_name,
        "pre_event_s": pre_event_s,
        "post_event_s": post_event_s,
        "offset_s": offset_s,
        "dry_run": dry_run,
        "heart_sample_count": len(heart_samples),
        "rri_sample_count": len(rri_samples),
        "event_count": len(events),
        "matched_count": matched_count,
        "no_match_count": unmatched_count,
        "written_count": written_count,
        "overlap": {
            "overlaps": overlap,
            "status": "overlap" if overlap else "no_overlap",
            "message": "心率时间覆盖了当前批次事件窗口" if overlap else "心率时间未覆盖当前批次事件窗口，请检查批次或设置时间偏移秒数",
        },
        "heart_rate_time_range": _sample_range(all_samples),
        "event_time_range": _event_range(events, pre_event_s, post_event_s),
        "examples": examples,
    }


def import_heart_rate_multipart(session_id: str, content_type: str, body: bytes) -> dict[str, Any]:
    fields, files = parse_multipart_form(content_type, body)
    heart_file = files.get("heart_csv")
    if heart_file is None or not heart_file.content:
        raise ValueError("heart_csv_file_required")
    rri_file = files.get("rri_csv")
    return import_heart_rate_files(
        session_id,
        heart_csv=heart_file.content,
        rri_csv=rri_file.content if rri_file and rri_file.content else None,
        timezone_name=fields.get("timezone") or DEFAULT_TIMEZONE,
        pre_event_s=float(fields.get("pre_event_s") or 30),
        post_event_s=float(fields.get("post_event_s") or 120),
        offset_s=float(fields.get("offset_s") or 0),
        dry_run=str(fields.get("dry_run") or "false").lower() in {"1", "true", "yes"},
    )
