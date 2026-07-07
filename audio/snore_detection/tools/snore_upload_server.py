#!/usr/bin/env python3
"""本地鼾声事件上传接收服务。

板端会把 10 秒 pcm_s16le 原始音频 POST 到 /api/audio/events，并把事件元数据放在
URL query 中。本脚本收到上传后保存 .pcm、.wav 音频和 .json 元数据，返回 HTTP 201。

为了让雷达采集服务同步切片，本脚本还会把音频事件转换成 UDP JSON，转发给
cloud_radar_collector.py 监听的端口。
"""

from __future__ import annotations

import argparse
import json
import re
import socket
import time
import wave
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse


RECENT_AUDIO_LIMIT = 5


def _safe_name(value: str, fallback: str) -> str:
    """把 query 字段转换为适合文件名的短字符串。"""
    text = value.strip() or fallback
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", text)[:80]


def _relative_posix_path(path: Path, base_dir: Path) -> str:
    """把本地路径转换成 JSON 中稳定的相对路径。"""
    return path.relative_to(base_dir).as_posix()


def build_session_id(started_at_unix_ms: int) -> str:
    """按服务启动时间生成默认 session 编号，避免每次采集互相覆盖。"""
    timestamp = time.strftime("%Y%m%d_%H%M%S", time.localtime(started_at_unix_ms / 1000))
    return f"sess_{timestamp}"


def build_session_directory(upload_dir: Path, subject_id: str, session_id: str) -> Path:
    """生成 session 目录；人员编号写入元数据，不额外增加目录层级。"""
    # subject_id 保留在 session_meta.json 中，目录只按 session_id 分层。
    _ = subject_id
    safe_session_id = _safe_name(session_id, "session_default")
    return upload_dir / "sessions" / safe_session_id


def build_event_directory_name(query: dict[str, str], received_at_unix_ms: int) -> str:
    """按接收时间生成事件目录名，并保留节点和板端事件号。"""
    node_id = _safe_name(query.get("node_id", ""), "node")
    event_id = _safe_name(query.get("event_id", ""), str(received_at_unix_ms))
    timestamp = time.strftime("%Y%m%d_%H%M%S", time.localtime(received_at_unix_ms / 1000))
    millisecond = received_at_unix_ms % 1000
    return f"{timestamp}_{millisecond:03d}_{node_id}_event_{event_id}"


def _read_json_file(path: Path) -> dict:
    """读取 JSON 文件，文件不存在或损坏时返回空字典。"""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _write_json_file(path: Path, payload: dict) -> None:
    """统一写 JSON，保证父目录存在。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def ensure_session_metadata(
    session_dir: Path,
    subject_id: str,
    session_id: str,
    scene_id: str,
    scene_description: str,
    started_at_unix_ms: int,
) -> None:
    """在 session 目录下维护采集说明和场景说明。

    目录结构保持为：
    sessions/<session_id>/scene_meta.json
    sessions/<session_id>/events/<event_id>/...
    """
    session_dir.mkdir(parents=True, exist_ok=True)

    session_meta_path = session_dir / "session_meta.json"
    existing_session_meta = _read_json_file(session_meta_path)
    session_meta = {
        **existing_session_meta,
        "subject_id": subject_id,
        "session_id": session_id,
        "started_at_unix_ms": existing_session_meta.get(
            "started_at_unix_ms",
            started_at_unix_ms,
        ),
        "events_dir": "events",
    }
    _write_json_file(session_meta_path, session_meta)

    scene_meta_path = session_dir / "scene_meta.json"
    existing_scene_meta = _read_json_file(scene_meta_path)
    scene_meta = {
        **existing_scene_meta,
        "scene_id": scene_id,
        "description": scene_description,
        "updated_at_unix_ms": int(time.time() * 1000),
    }
    _write_json_file(scene_meta_path, scene_meta)


def collect_session_status(
    upload_dir: Path,
    subject_id: str,
    session_id: str,
    scene_id: str,
    scene_description: str,
    started_at_unix_ms: int,
    now_unix_ms: int | None = None,
) -> dict:
    """汇总采集控制页需要展示的 session 状态。"""
    now_ms = now_unix_ms or int(time.time() * 1000)
    session_dir = build_session_directory(upload_dir, subject_id, session_id)
    events_dir = session_dir / "events"
    event_meta_files = sorted(
        events_dir.glob("*/audio_meta.json"),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    ) if events_dir.exists() else []

    recent_audio = []
    for meta_path in event_meta_files[:RECENT_AUDIO_LIMIT]:
        meta = _read_json_file(meta_path)
        if not meta:
            continue
        recent_audio.append(
            {
                "event_dir": meta.get("event_dir", meta_path.parent.name),
                "received_at_unix_ms": meta.get("received_at_unix_ms"),
                "audio_file": meta.get("audio_file", ""),
                "wav_file": meta.get("wav_file", ""),
                "meta_file": _relative_posix_path(meta_path, upload_dir),
                "content_length": meta.get("content_length", 0),
                "query": meta.get("query", {}),
            }
        )

    return {
        "ok": True,
        "subject_id": subject_id,
        "session_id": session_id,
        "scene_id": scene_id,
        "scene_description": scene_description,
        "session_dir": _relative_posix_path(session_dir, upload_dir),
        "started_at_unix_ms": started_at_unix_ms,
        "now_unix_ms": now_ms,
        "duration_ms": max(0, now_ms - started_at_unix_ms),
        "duration_seconds": max(0, (now_ms - started_at_unix_ms) // 1000),
        "audio_event_count": len(event_meta_files),
        "recent_audio": recent_audio,
        "recent_audio_events": recent_audio,
    }


def _query_int(query: dict[str, str], key: str) -> int | None:
    """把 query 中的整数元数据安全转换为 int。"""
    try:
        return int(query[key])
    except (KeyError, TypeError, ValueError):
        return None


def _estimate_trigger_cloud_timestamp_us(
    query: dict[str, str],
    received_at_unix_ms: int,
    trigger_adjust_ms: int,
) -> int:
    """根据服务端接收时间反推事件触发云端时间。

    HTTP 服务收到请求时，板端通常已经完成录音并上传了一段时间。这里优先用
    record_end_device_ms - trigger_device_ms 反推录音窗口起点；元数据不完整时
    退化为 duration_ms，最后才使用接收时间。trigger_adjust_ms 用于现场手动补偿。
    """
    elapsed_ms = None
    trigger_device_ms = _query_int(query, "trigger_device_ms")
    record_end_device_ms = _query_int(query, "record_end_device_ms")
    if trigger_device_ms is not None and record_end_device_ms is not None:
        elapsed_ms = max(0, record_end_device_ms - trigger_device_ms)
    else:
        duration_ms = _query_int(query, "duration_ms")
        if duration_ms is not None:
            elapsed_ms = max(0, duration_ms)

    estimated_ms = received_at_unix_ms - (elapsed_ms or 0) + trigger_adjust_ms
    return estimated_ms * 1000


def build_radar_event_payload(
    query: dict[str, str],
    received_at_unix_ms: int,
    content_length: int,
    wav_file: str,
    trigger_adjust_ms: int = 0,
    event_storage_id: str | None = None,
) -> dict:
    """构造 cloud_radar_collector.py 可识别的 snore_event 消息。"""
    event_id = _safe_name(query.get("event_id", ""), str(received_at_unix_ms))
    payload = {
        "type": "snore_event",
        "event_id": event_storage_id or f"audio_{event_id}",
        "source": "snore_upload_server",
        "node_id": query.get("node_id", ""),
        "trigger_cloud_timestamp_us": _estimate_trigger_cloud_timestamp_us(
            query,
            received_at_unix_ms,
            trigger_adjust_ms,
        ),
        "audio_received_at_unix_ms": received_at_unix_ms,
        "audio_bytes": content_length,
        "audio_file": wav_file,
        "audio_wav_file": wav_file,
        "audio_query": query,
    }
    return payload


def write_wav_from_pcm(
    wav_path: Path,
    pcm_data: bytes,
    sample_rate_hz: int,
    channels: int,
    sample_width_bytes: int = 2,
) -> None:
    """把板端上传的 pcm_s16le 原始数据封装成标准 WAV 文件。"""
    with wave.open(str(wav_path), "wb") as wav_file:
        wav_file.setnchannels(channels)
        wav_file.setsampwidth(sample_width_bytes)
        wav_file.setframerate(sample_rate_hz)
        wav_file.writeframes(pcm_data)


def _forward_radar_event(server: ThreadingHTTPServer, payload: dict) -> bool:
    """把音频事件转成 UDP JSON 发给雷达采集器。"""
    if not getattr(server, "radar_event_enabled", True):
        return False

    host = getattr(server, "radar_event_host", "127.0.0.1")
    port = int(getattr(server, "radar_event_port", 9988))
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.sendto(data, (host, port))
    except OSError as exc:
        print(f"[RADAR_EVENT] forward failed host={host} port={port} error={exc}", flush=True)
        return False

    print(
        f"[RADAR_EVENT] forwarded host={host} port={port} "
        f"event_id={payload.get('event_id', '')}",
        flush=True,
    )
    return True


class SnoreUploadHandler(BaseHTTPRequestHandler):
    server_version = "SnoreUploadServer/1.2"

    def _send_json(self, status: HTTPStatus, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status.value)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path in {"/", "/health"}:
            self._send_json(HTTPStatus.OK, {"ok": True, "service": "snore_upload_server"})
            return

        if parsed.path in {"/api/session/status", "/api/control/status"}:
            upload_dir: Path = self.server.upload_dir  # type: ignore[attr-defined]
            self._send_json(
                HTTPStatus.OK,
                collect_session_status(
                    upload_dir,
                    self.server.subject_id,  # type: ignore[attr-defined]
                    self.server.session_id,  # type: ignore[attr-defined]
                    self.server.scene_id,  # type: ignore[attr-defined]
                    self.server.scene_description,  # type: ignore[attr-defined]
                    self.server.session_started_at_unix_ms,  # type: ignore[attr-defined]
                ),
            )
            return

        if parsed.path == "/rtc/get":
            self._send_json(HTTPStatus.OK, {"timestamp_ms": int(time.time() * 1000)})
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "not_found"})

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path != "/api/audio/events":
            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "not_found"})
            return

        try:
            content_length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "bad_content_length"})
            return

        if content_length <= 0:
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "empty_body"})
            return

        body = self.rfile.read(content_length)
        received_at_unix_ms = int(time.time() * 1000)
        query = {key: values[-1] for key, values in parse_qs(parsed.query).items()}

        upload_dir: Path = self.server.upload_dir  # type: ignore[attr-defined]
        subject_id: str = self.server.subject_id  # type: ignore[attr-defined]
        session_id: str = self.server.session_id  # type: ignore[attr-defined]
        scene_id: str = self.server.scene_id  # type: ignore[attr-defined]
        scene_description: str = self.server.scene_description  # type: ignore[attr-defined]
        session_started_at_unix_ms: int = self.server.session_started_at_unix_ms  # type: ignore[attr-defined]
        session_dir = build_session_directory(upload_dir, subject_id, session_id)
        ensure_session_metadata(
            session_dir,
            subject_id,
            session_id,
            scene_id,
            scene_description,
            session_started_at_unix_ms,
        )

        event_dir_name = build_event_directory_name(query, received_at_unix_ms)
        event_dir = session_dir / "events" / event_dir_name
        event_dir.mkdir(parents=True, exist_ok=True)

        wav_path = event_dir / "audio.wav"
        meta_path = event_dir / "audio_meta.json"

        sample_rate_hz = _query_int(query, "sample_rate") or 16000
        channels = _query_int(query, "channels") or 1
        write_wav_from_pcm(wav_path, body, sample_rate_hz, channels)

        wav_rel_path = _relative_posix_path(wav_path, upload_dir)
        meta_rel_path = _relative_posix_path(meta_path, upload_dir)
        radar_event = build_radar_event_payload(
            query,
            received_at_unix_ms,
            content_length,
            wav_rel_path,
            int(getattr(self.server, "radar_trigger_adjust_ms", 0)),
            event_dir_name,
        )
        radar_event_forwarded = _forward_radar_event(self.server, radar_event)

        meta = {
            "subject_id": subject_id,
            "session_id": session_id,
            "scene_id": scene_id,
            "event_dir": event_dir_name,
            "event_path": _relative_posix_path(event_dir, upload_dir),
            "received_at_unix_ms": received_at_unix_ms,
            "client": self.client_address[0],
            "path": parsed.path,
            "content_type": self.headers.get("Content-Type", ""),
            "content_length": content_length,
            "query": query,
            "audio_file": wav_rel_path,
            "wav_file": wav_rel_path,
            "radar_event": radar_event,
            "radar_event_forwarded": radar_event_forwarded,
        }
        meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

        print(
            f"[UPLOAD] client={self.client_address[0]} bytes={content_length} "
            f"event_dir={event_dir_name} wav={wav_rel_path}",
            flush=True,
        )

        self._send_json(
            HTTPStatus.CREATED,
            {
                "ok": True,
                "bytes": content_length,
                "subject_id": subject_id,
                "session_id": session_id,
                "scene_id": scene_id,
                "event_dir": event_dir_name,
                "event_path": _relative_posix_path(event_dir, upload_dir),
                "audio_file": wav_rel_path,
                "wav_file": wav_rel_path,
                "meta_file": meta_rel_path,
                "radar_event_forwarded": radar_event_forwarded,
            },
        )

    def log_message(self, fmt: str, *args: object) -> None:
        print(f"[HTTP] {self.address_string()} - {fmt % args}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="接收板端鼾声原始音频上传")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--upload-dir", default="data")
    parser.add_argument("--subject-id", default="subject_default")
    parser.add_argument("--session-id", default="")
    parser.add_argument("--scene-id", default="sleep_default")
    parser.add_argument("--scene-description", default="未填写场景说明")
    parser.add_argument("--radar-event-host", default="127.0.0.1")
    parser.add_argument("--radar-event-port", type=int, default=9988)
    parser.add_argument("--radar-trigger-adjust-ms", type=int, default=0)
    parser.add_argument("--no-radar-event-forward", action="store_true")
    args = parser.parse_args()

    session_started_at_unix_ms = int(time.time() * 1000)
    subject_id = _safe_name(args.subject_id, "subject_default")
    session_id = _safe_name(args.session_id, build_session_id(session_started_at_unix_ms))
    scene_id = _safe_name(args.scene_id, "sleep_default")

    upload_dir = Path(args.upload_dir).resolve()
    upload_dir.mkdir(parents=True, exist_ok=True)
    session_dir = build_session_directory(upload_dir, subject_id, session_id)
    ensure_session_metadata(
        session_dir,
        subject_id,
        session_id,
        scene_id,
        args.scene_description,
        session_started_at_unix_ms,
    )

    server = ThreadingHTTPServer((args.host, args.port), SnoreUploadHandler)
    server.upload_dir = upload_dir  # type: ignore[attr-defined]
    server.subject_id = subject_id  # type: ignore[attr-defined]
    server.session_id = session_id  # type: ignore[attr-defined]
    server.scene_id = scene_id  # type: ignore[attr-defined]
    server.scene_description = args.scene_description  # type: ignore[attr-defined]
    server.session_started_at_unix_ms = session_started_at_unix_ms  # type: ignore[attr-defined]
    server.radar_event_enabled = not args.no_radar_event_forward  # type: ignore[attr-defined]
    server.radar_event_host = args.radar_event_host  # type: ignore[attr-defined]
    server.radar_event_port = args.radar_event_port  # type: ignore[attr-defined]
    server.radar_trigger_adjust_ms = args.radar_trigger_adjust_ms  # type: ignore[attr-defined]

    print(f"Snore upload server listening on http://{args.host}:{args.port}", flush=True)
    print(f"Saving uploads to {upload_dir}", flush=True)
    print(
        f"Current session subject={subject_id} session={session_id} "
        f"scene={scene_id} dir={session_dir}",
        flush=True,
    )
    if server.radar_event_enabled:  # type: ignore[attr-defined]
        print(
            "Forwarding radar events to "
            f"udp://{args.radar_event_host}:{args.radar_event_port} "
            f"(trigger_adjust_ms={args.radar_trigger_adjust_ms})",
            flush=True,
        )
    else:
        print("Radar event forwarding disabled", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
