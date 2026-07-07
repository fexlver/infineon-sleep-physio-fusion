from __future__ import annotations

import argparse
import json
import re
import shutil
from dataclasses import dataclass
from datetime import time
from pathlib import Path
from typing import Iterable


DEFAULT_SUBJECT_ROOT = Path("data") / "subjects" / "subject_default"
EVENT_TIME_RE = re.compile(r"^(?P<date>\d{8})_(?P<hms>\d{6})_")


@dataclass(frozen=True)
class EventDecision:
    event_dir: Path
    session_dir: Path
    event_time: time | None
    keep: bool
    reason: str


def parse_hhmm(value: str) -> time:
    parts = value.split(":")
    if len(parts) not in {2, 3}:
        raise argparse.ArgumentTypeError("time must be HH:MM or HH:MM:SS")
    hour = int(parts[0])
    minute = int(parts[1])
    second = int(parts[2]) if len(parts) == 3 else 0
    return time(hour, minute, second)


def parse_event_time(event_name: str) -> time | None:
    match = EVENT_TIME_RE.match(event_name)
    if not match:
        return None
    hms = match.group("hms")
    return time(int(hms[:2]), int(hms[2:4]), int(hms[4:6]))


def in_time_window(value: time, start: time, end: time) -> bool:
    # 支持跨零点窗口；本任务默认 01:00-06:00 不跨零点。
    if start <= end:
        return start <= value <= end
    return value >= start or value <= end


def iter_session_dirs(subject_root: Path) -> Iterable[Path]:
    sessions_root = subject_root / "sessions"
    if not sessions_root.exists():
        return []
    return [path for path in sorted(sessions_root.iterdir()) if path.is_dir()]


def decide_events(subject_root: Path, start: time, end: time) -> list[EventDecision]:
    decisions: list[EventDecision] = []
    for session_dir in iter_session_dirs(subject_root):
        events_root = session_dir / "events"
        if not events_root.exists():
            continue
        for event_dir in sorted(path for path in events_root.iterdir() if path.is_dir()):
            event_time = parse_event_time(event_dir.name)
            if event_time is None:
                decisions.append(
                    EventDecision(
                        event_dir=event_dir,
                        session_dir=session_dir,
                        event_time=None,
                        keep=False,
                        reason="event name has no YYYYMMDD_HHMMSS prefix",
                    )
                )
                continue
            keep = in_time_window(event_time, start, end)
            decisions.append(
                EventDecision(
                    event_dir=event_dir,
                    session_dir=session_dir,
                    event_time=event_time,
                    keep=keep,
                    reason="inside window" if keep else "outside window",
                )
            )
    return decisions


def safe_move_event(event_dir: Path, target_root: Path, subject_root: Path) -> Path:
    relative = event_dir.relative_to(subject_root)
    target = target_root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        raise FileExistsError(f"target already exists: {target}")
    shutil.move(str(event_dir), str(target))
    return target


def write_manifest(path: Path, decisions: list[EventDecision], moved: dict[str, str]) -> None:
    payload = {
        "total": len(decisions),
        "kept": sum(1 for item in decisions if item.keep),
        "excluded": sum(1 for item in decisions if not item.keep),
        "events": [
            {
                "event_dir": item.event_dir.as_posix(),
                "session_dir": item.session_dir.as_posix(),
                "event_time": item.event_time.isoformat() if item.event_time else None,
                "keep": item.keep,
                "reason": item.reason,
                "moved_to": moved.get(item.event_dir.as_posix()),
            }
            for item in decisions
        ],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Filter subject event directories by event time. Default keeps 01:00-06:00."
    )
    parser.add_argument("--subject-root", type=Path, default=DEFAULT_SUBJECT_ROOT)
    parser.add_argument("--start", type=parse_hhmm, default=parse_hhmm("01:00"))
    parser.add_argument("--end", type=parse_hhmm, default=parse_hhmm("06:00"))
    parser.add_argument(
        "--excluded-root",
        type=Path,
        default=None,
        help="where excluded events are moved when --apply is set",
    )
    parser.add_argument("--apply", action="store_true", help="actually move excluded events")
    args = parser.parse_args()

    subject_root = args.subject_root.resolve()
    if not subject_root.exists():
        raise FileNotFoundError(subject_root)

    excluded_root = (
        args.excluded_root.resolve()
        if args.excluded_root
        else subject_root / "filtered_out_before_0100_after_0600"
    )
    decisions = decide_events(subject_root, args.start, args.end)
    kept = [item for item in decisions if item.keep]
    excluded = [item for item in decisions if not item.keep]

    print(f"subject_root={subject_root}")
    print(f"time_window={args.start.isoformat()}~{args.end.isoformat()}")
    print(f"total={len(decisions)} kept={len(kept)} excluded={len(excluded)}")
    print(f"excluded_root={excluded_root}")
    print(f"mode={'apply' if args.apply else 'dry-run'}")

    moved: dict[str, str] = {}
    if args.apply:
        if not str(excluded_root).startswith(str(subject_root)):
            raise ValueError("excluded_root must stay inside subject_root for safety")
        for item in excluded:
            target = safe_move_event(item.event_dir, excluded_root, subject_root)
            moved[item.event_dir.as_posix()] = target.as_posix()

    manifest_name = "time_filter_0100_0600_apply.json" if args.apply else "time_filter_0100_0600_dry_run.json"
    manifest_path = subject_root / "processed" / manifest_name
    write_manifest(manifest_path, decisions, moved)
    print(f"manifest={manifest_path}")

    if not args.apply:
        print("未修改数据。确认统计无误后，加 --apply 执行移动过滤。")


if __name__ == "__main__":
    main()
