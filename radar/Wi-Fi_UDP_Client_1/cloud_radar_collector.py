#!/usr/bin/env python3
"""云端雷达采集服务。

持续接收雷达节点 UDP 数据，维护最近 30 秒环形缓存；收到 E84 事件
JSON 后，按事件时间窗裁剪雷达帧并写入事件目录。
"""

from __future__ import annotations

import argparse
import binascii
import json
import socket
import struct
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Deque, Iterable


DATA_FRAME_MAGIC = 0x534C5044
DATA_FRAME_HEADER_LEN = 36
DATA_FRAME_CRC_OFFSET = 32
SENSOR_ID_RADAR_EXTERNAL = 4

RADAR_BUFFER_SECONDS = 30
EVENT_PRE_SECONDS = 2
EVENT_POST_SECONDS = 10

DEFAULT_DATASET_DIR = Path(__file__).resolve().parents[2] / "data"

HEADER_STRUCT = struct.Struct("<IHHHHQIIII")
RADAR_SAMPLE_STRUCT = struct.Struct("<H")
NPY_MAGIC = b"\x93NUMPY"
NPY_HEADER_LEN_STRUCT = struct.Struct("<H")
NPY_ROW_HEADER_STRUCT = struct.Struct("<IQQIII")


@dataclass(frozen=True)
class RadarFrame:
    raw_packet: bytes
    timestamp_us: int
    sequence_id: int
    sample_rate_hz: int
    payload_len: int
    cloud_receive_timestamp_us: int
    source: tuple[str, int]


@dataclass
class PendingEvent:
    event_id: str
    trigger_timestamp_us: int
    start_timestamp_us: int
    end_timestamp_us: int
    ready_after_cloud_us: int
    radar_time_offset_us: int | None
    source_payload: dict


class RadarRingBuffer:
    """按设备时间戳保留最近 duration_us 的雷达帧。"""

    def __init__(self, duration_seconds: int) -> None:
        self.duration_us = duration_seconds * 1_000_000
        self.frames: Deque[RadarFrame] = deque()

    def append(self, frame: RadarFrame) -> None:
        self.frames.append(frame)
        min_timestamp_us = frame.timestamp_us - self.duration_us
        while self.frames and self.frames[0].timestamp_us < min_timestamp_us:
            self.frames.popleft()

    def slice(self, start_timestamp_us: int, end_timestamp_us: int) -> list[RadarFrame]:
        return [
            frame
            for frame in self.frames
            if start_timestamp_us <= frame.timestamp_us <= end_timestamp_us
        ]

    def oldest_timestamp_us(self) -> int | None:
        return self.frames[0].timestamp_us if self.frames else None


def now_us() -> int:
    return time.time_ns() // 1_000


def crc32_for_frame(packet: bytes) -> int:
    """CRC 覆盖 crc 字段之前的 header 和 payload。"""
    header_without_crc = packet[:DATA_FRAME_CRC_OFFSET]
    payload = packet[DATA_FRAME_HEADER_LEN:]
    return binascii.crc32(header_without_crc + payload) & 0xFFFFFFFF


def parse_radar_frame(packet: bytes, source: tuple[str, int]) -> RadarFrame:
    if len(packet) < DATA_FRAME_HEADER_LEN:
        raise ValueError("packet shorter than data frame header")

    (
        magic,
        header_len,
        version,
        sensor_id,
        flags,
        timestamp_us,
        sequence_id,
        sample_rate_hz,
        payload_len,
        crc32_value,
    ) = HEADER_STRUCT.unpack_from(packet)

    if magic != DATA_FRAME_MAGIC:
        raise ValueError(f"invalid magic: 0x{magic:08x}")
    if header_len != DATA_FRAME_HEADER_LEN:
        raise ValueError(f"invalid header length: {header_len}")
    if sensor_id != SENSOR_ID_RADAR_EXTERNAL:
        raise ValueError(f"unexpected sensor id: {sensor_id}")
    if len(packet) != header_len + payload_len:
        raise ValueError(f"invalid packet length: {len(packet)}")

    expected_crc = crc32_for_frame(packet)
    if crc32_value != expected_crc:
        raise ValueError(f"crc mismatch: got 0x{crc32_value:08x}, expected 0x{expected_crc:08x}")

    return RadarFrame(
        raw_packet=packet,
        timestamp_us=timestamp_us,
        sequence_id=sequence_id,
        sample_rate_hz=sample_rate_hz,
        payload_len=payload_len,
        cloud_receive_timestamp_us=now_us(),
        source=source,
    )


def parse_event(payload: dict, radar_time_offset_us: int | None) -> PendingEvent | None:
    if payload.get("type") != "snore_event":
        return None

    if "trigger_cloud_timestamp_us" in payload and radar_time_offset_us is not None:
        trigger_timestamp_us = int(payload["trigger_cloud_timestamp_us"]) - radar_time_offset_us
    elif "trigger_timestamp_us" in payload:
        # 兼容旧版雷达节点直接发送雷达设备时间戳的事件协议。
        trigger_timestamp_us = int(payload["trigger_timestamp_us"])
    elif "trigger_cloud_timestamp_us" in payload:
        raise ValueError("radar time offset is not ready for trigger_cloud_timestamp_us event")
    else:
        raise ValueError("missing trigger_timestamp_us or trigger_cloud_timestamp_us")

    event_id = str(payload.get("event_id") or f"event_{trigger_timestamp_us}")
    return PendingEvent(
        event_id=event_id,
        trigger_timestamp_us=trigger_timestamp_us,
        start_timestamp_us=trigger_timestamp_us - EVENT_PRE_SECONDS * 1_000_000,
        end_timestamp_us=trigger_timestamp_us + EVENT_POST_SECONDS * 1_000_000,
        ready_after_cloud_us=now_us() + EVENT_POST_SECONDS * 1_000_000,
        radar_time_offset_us=radar_time_offset_us,
        source_payload=payload,
    )


def missing_sequence_ranges(frames: Iterable[RadarFrame]) -> list[list[int]]:
    sorted_frames = sorted(frames, key=lambda frame: frame.sequence_id)
    missing: list[list[int]] = []
    for previous, current in zip(sorted_frames, sorted_frames[1:]):
        if current.sequence_id > previous.sequence_id + 1:
            missing.append([previous.sequence_id + 1, current.sequence_id - 1])
    return missing


def get_radar_payload(frame: RadarFrame) -> bytes:
    """取出雷达原始 payload，并确认它可以按 uint16 小端样本解释。"""
    payload = frame.raw_packet[DATA_FRAME_HEADER_LEN:]
    if len(payload) % RADAR_SAMPLE_STRUCT.size != 0:
        raise ValueError(f"radar payload length is not uint16 aligned: {len(payload)}")
    return payload


def npy_header_bytes(descr: list[tuple], shape: tuple[int, ...]) -> bytes:
    """生成 NumPy .npy v1.0 文件头，避免运行采集服务时强依赖 numpy。"""
    header = {
        "descr": descr,
        "fortran_order": False,
        "shape": shape,
    }
    header_bytes = repr(header).encode("latin1")
    prefix_len = len(NPY_MAGIC) + 2 + NPY_HEADER_LEN_STRUCT.size
    padding_len = (16 - ((prefix_len + len(header_bytes) + 1) % 16)) % 16
    return header_bytes + (b" " * padding_len) + b"\n"


def write_radar_npy(npy_path: Path, frames: list[RadarFrame]) -> None:
    """写出事件内雷达帧的结构化 NPY 副本，体积接近 bin，便于 Python 离线处理。"""
    payloads = [get_radar_payload(frame) for frame in frames]
    sample_counts = [len(payload) // RADAR_SAMPLE_STRUCT.size for payload in payloads]
    max_sample_count = max(sample_counts, default=0)
    descr = [
        ("sequence_id", "<u4"),
        ("timestamp_us", "<u8"),
        ("cloud_receive_timestamp_us", "<u8"),
        ("sample_rate_hz", "<u4"),
        ("payload_len", "<u4"),
        ("sample_count", "<u4"),
        ("samples", "<u2", (max_sample_count,)),
    ]

    header = npy_header_bytes(descr, (len(frames),))
    with npy_path.open("wb") as npy_file:
        npy_file.write(NPY_MAGIC)
        npy_file.write(b"\x01\x00")
        npy_file.write(NPY_HEADER_LEN_STRUCT.pack(len(header)))
        npy_file.write(header)
        for frame, payload, sample_count in zip(frames, payloads, sample_counts):
            npy_file.write(
                NPY_ROW_HEADER_STRUCT.pack(
                    frame.sequence_id,
                    frame.timestamp_us,
                    frame.cloud_receive_timestamp_us,
                    frame.sample_rate_hz,
                    frame.payload_len,
                    sample_count,
                )
            )
            npy_file.write(payload)
            npy_file.write(b"\x00" * ((max_sample_count - sample_count) * RADAR_SAMPLE_STRUCT.size))


def write_event(dataset_dir: Path, event: PendingEvent, frames: list[RadarFrame], pre_incomplete: bool) -> None:
    event_dir = dataset_dir / "events" / event.event_id
    event_dir.mkdir(parents=True, exist_ok=True)

    radar_path = event_dir / "radar_frames.bin"
    with radar_path.open("wb") as radar_file:
        for frame in frames:
            radar_file.write(struct.pack("<I", len(frame.raw_packet)))
            radar_file.write(frame.raw_packet)

    radar_npy_path = event_dir / "radar_frames.npy"
    write_radar_npy(radar_npy_path, frames)

    meta = {
        "event_id": event.event_id,
        "event_type": "snore",
        "trigger_timestamp_us": event.trigger_timestamp_us,
        "files": {
            "radar_binary": radar_path.name,
            "radar_npy": radar_npy_path.name,
        },
        "radar_window": {
            "start_timestamp_us": event.start_timestamp_us,
            "end_timestamp_us": event.end_timestamp_us,
            "pre_window_incomplete": pre_incomplete,
            "frame_count": len(frames),
            "first_sequence_id": frames[0].sequence_id if frames else None,
            "last_sequence_id": frames[-1].sequence_id if frames else None,
            "missing_sequence_ranges": missing_sequence_ranges(frames),
        },
        "source_event": event.source_payload,
        "sync": {
            "radar_time_offset_us": event.radar_time_offset_us,
            "strategy": "heartbeat_offset_or_direct_timestamp",
        },
    }

    with (event_dir / "meta.json").open("w", encoding="utf-8") as meta_file:
        json.dump(meta, meta_file, ensure_ascii=False, indent=2)


def append_jsonl(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as file:
        file.write(json.dumps(payload, ensure_ascii=False) + "\n")


def handle_text_packet(
    packet: bytes,
    dataset_dir: Path,
    radar_time_offset_us: int | None,
) -> tuple[PendingEvent | None, int | None]:
    payload = json.loads(packet.decode("utf-8"))
    if payload.get("type") == "heartbeat":
        cloud_receive_timestamp_us = now_us()
        payload["cloud_receive_timestamp_us"] = cloud_receive_timestamp_us
        if "device_timestamp_us" in payload:
            radar_time_offset_us = cloud_receive_timestamp_us - int(payload["device_timestamp_us"])
            payload["radar_time_offset_us"] = radar_time_offset_us
        append_jsonl(dataset_dir / "logs" / "heartbeat.jsonl", payload)
        return None, radar_time_offset_us
    return parse_event(payload, radar_time_offset_us), radar_time_offset_us


def flush_ready_events(dataset_dir: Path, ring: RadarRingBuffer, pending_events: list[PendingEvent]) -> None:
    current_time_us = now_us()
    ready = [event for event in pending_events if current_time_us >= event.ready_after_cloud_us]
    for event in ready:
        oldest_timestamp_us = ring.oldest_timestamp_us()
        pre_incomplete = oldest_timestamp_us is None or oldest_timestamp_us > event.start_timestamp_us
        frames = ring.slice(event.start_timestamp_us, event.end_timestamp_us)
        write_event(dataset_dir, event, frames, pre_incomplete)
        pending_events.remove(event)
        print(f"event saved: {event.event_id}, radar_frames={len(frames)}")


def run_collector(host: str, port: int, dataset_dir: Path) -> None:
    ring = RadarRingBuffer(RADAR_BUFFER_SECONDS)
    pending_events: list[PendingEvent] = []
    radar_time_offset_us: int | None = None
    stats = {"frames": 0, "crc_errors": 0, "parse_errors": 0}

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind((host, port))
    sock.settimeout(0.5)
    print(f"listening on {host}:{port}, radar cache={RADAR_BUFFER_SECONDS}s")

    while True:
        try:
            packet, source = sock.recvfrom(4096)
        except socket.timeout:
            flush_ready_events(dataset_dir, ring, pending_events)
            continue

        if packet.startswith(b"{"):
            try:
                event, radar_time_offset_us = handle_text_packet(packet, dataset_dir, radar_time_offset_us)
                if event is not None:
                    pending_events.append(event)
                    print(f"event pending: {event.event_id}")
            except (json.JSONDecodeError, KeyError, ValueError) as exc:
                stats["parse_errors"] += 1
                print(f"text packet parse error: {exc}")
            flush_ready_events(dataset_dir, ring, pending_events)
            continue

        try:
            frame = parse_radar_frame(packet, source)
            ring.append(frame)
            radar_time_offset_us = frame.cloud_receive_timestamp_us - frame.timestamp_us
            stats["frames"] += 1
            if stats["frames"] % 300 == 0:
                append_jsonl(dataset_dir / "logs" / "packet_stats.jsonl", {**stats, "timestamp_us": now_us()})
        except ValueError as exc:
            stats["crc_errors"] += 1 if "crc mismatch" in str(exc) else 0
            stats["parse_errors"] += 0 if "crc mismatch" in str(exc) else 1
            print(f"radar packet parse error: {exc}")

        flush_ready_events(dataset_dir, ring, pending_events)


def main() -> None:
    parser = argparse.ArgumentParser(description="Receive radar node UDP data and cut event windows.")
    parser.add_argument("--host", default="0.0.0.0", help="UDP listen address.")
    parser.add_argument("--port", type=int, default=9988, help="UDP listen port.")
    parser.add_argument(
        "--dataset-dir",
        default=str(DEFAULT_DATASET_DIR),
        help=f"Output dataset directory. Default: {DEFAULT_DATASET_DIR}",
    )
    args = parser.parse_args()

    run_collector(args.host, args.port, Path(args.dataset_dir))


if __name__ == "__main__":
    main()
