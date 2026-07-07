#!/usr/bin/env python3
"""
接收 PSoC Edge E84 上传的鼾声音频事件，并保存为可播放的 WAV 文件。

板端当前上传格式：
    POST /snore/audio?...metadata...
    Content-Type: application/octet-stream
    Body: 10 秒原始 PCM，格式为 16 kHz / 单声道 / int16 little-endian

本服务会同时保存：
    .pcm   原始 PCM，便于后续重新处理
    .wav   可直接播放/标注的 WAV
    .json  本次事件 metadata
"""

from __future__ import annotations

import argparse
import json
import re
import time
import wave
from dataclasses import asdict, dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Dict, Mapping
from urllib.parse import parse_qs, urlparse


DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 8080
DEFAULT_OUTPUT_DIR = "captures"
UPLOAD_PATH = "/snore/audio"


@dataclass(frozen=True)
class AudioEventMetadata:
    """一次鼾声候选事件的元信息。"""

    event_id: str
    slot: str
    sample_rate: int
    channels: int
    audio_bytes: int
    duration_ms: int
    audio_format: str
    confidence: float | None
    max_db: float | None
    timestamp_ms: str | None
    received_at_ms: int
    remote_addr: str


def _first(query: Mapping[str, list[str]], key: str, default: str = "") -> str:
    values = query.get(key)
    if not values:
        return default
    return values[0]


def _parse_int(query: Mapping[str, list[str]], key: str, default: int) -> int:
    raw_value = _first(query, key, str(default))
    try:
        return int(raw_value)
    except ValueError as exc:
        raise ValueError(f"{key} 必须是整数，当前值为 {raw_value!r}") from exc


def _parse_float_or_none(query: Mapping[str, list[str]], key: str) -> float | None:
    raw_value = _first(query, key, "")
    if raw_value == "":
        return None
    try:
        return float(raw_value)
    except ValueError as exc:
        raise ValueError(f"{key} 必须是数字，当前值为 {raw_value!r}") from exc


def sanitize_filename_part(value: str) -> str:
    """把 query 参数转换成安全的文件名片段。"""

    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", value.strip())
    return cleaned[:64] if cleaned else "unknown"


def parse_metadata(query: Mapping[str, list[str]], remote_addr: str) -> AudioEventMetadata:
    """从 URL query 参数解析 metadata，并填入合理默认值。"""

    sample_rate = _parse_int(query, "sample_rate", 16000)
    channels = _parse_int(query, "channels", 1)
    audio_bytes = _parse_int(query, "audio_bytes", 0)
    duration_ms = _parse_int(query, "duration_ms", 10000)
    audio_format = _first(query, "format", "pcm_s16le")

    if sample_rate <= 0:
        raise ValueError("sample_rate 必须大于 0")
    if channels <= 0:
        raise ValueError("channels 必须大于 0")
    if audio_bytes < 0:
        raise ValueError("audio_bytes 不能为负数")
    if audio_format != "pcm_s16le":
        raise ValueError(f"当前只支持 pcm_s16le，收到 {audio_format!r}")

    return AudioEventMetadata(
        event_id=_first(query, "event_id", "unknown"),
        slot=_first(query, "slot", "unknown"),
        sample_rate=sample_rate,
        channels=channels,
        audio_bytes=audio_bytes,
        duration_ms=duration_ms,
        audio_format=audio_format,
        confidence=_parse_float_or_none(query, "confidence"),
        max_db=_parse_float_or_none(query, "max_db"),
        timestamp_ms=_first(query, "timestamp_ms", None),
        received_at_ms=int(time.time() * 1000),
        remote_addr=remote_addr,
    )


def write_wav_from_pcm(pcm_path: Path, wav_path: Path, sample_rate: int, channels: int) -> None:
    """把板端上传的 int16 little-endian PCM 包装成 WAV。"""

    pcm_data = pcm_path.read_bytes()
    with wave.open(str(wav_path), "wb") as wav_file:
        wav_file.setnchannels(channels)
        wav_file.setsampwidth(2)
        wav_file.setframerate(sample_rate)
        wav_file.writeframes(pcm_data)


def save_audio_event(
    pcm_data: bytes,
    metadata: AudioEventMetadata,
    output_dir: Path,
) -> Dict[str, str]:
    """保存一次事件，返回生成的文件路径。"""

    if not pcm_data:
        raise ValueError("请求体为空，没有收到 PCM 数据")

    if metadata.audio_bytes and metadata.audio_bytes != len(pcm_data):
        raise ValueError(
            f"audio_bytes 与实际 body 长度不一致：metadata={metadata.audio_bytes}, actual={len(pcm_data)}"
        )

    output_dir.mkdir(parents=True, exist_ok=True)

    event_id = sanitize_filename_part(metadata.event_id)
    timestamp = sanitize_filename_part(metadata.timestamp_ms or str(metadata.received_at_ms))
    stem = f"snore_event_{timestamp}_{event_id}"

    pcm_path = output_dir / f"{stem}.pcm"
    wav_path = output_dir / f"{stem}.wav"
    json_path = output_dir / f"{stem}.json"

    pcm_path.write_bytes(pcm_data)
    write_wav_from_pcm(pcm_path, wav_path, metadata.sample_rate, metadata.channels)
    json_path.write_text(
        json.dumps(asdict(metadata), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    return {
        "pcm": str(pcm_path),
        "wav": str(wav_path),
        "metadata": str(json_path),
    }


class SnoreAudioRequestHandler(BaseHTTPRequestHandler):
    """HTTP 接口处理器。"""

    protocol_version = "HTTP/1.1"
    output_dir = Path(DEFAULT_OUTPUT_DIR)

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler 使用该命名
        if self.path == "/health":
            self._send_json(HTTPStatus.OK, {"status": "ok"})
            return
        self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler 使用该命名
        parsed_url = urlparse(self.path)
        if parsed_url.path != UPLOAD_PATH:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})
            return

        try:
            content_length = int(self.headers.get("Content-Length", "0"))
            pcm_data = self.rfile.read(content_length)
            metadata = parse_metadata(parse_qs(parsed_url.query), self.client_address[0])
            saved_files = save_audio_event(pcm_data, metadata, self.output_dir)
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return
        except OSError as exc:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"保存文件失败：{exc}"})
            return

        self._send_json(
            HTTPStatus.CREATED,
            {
                "status": "saved",
                "bytes": len(pcm_data),
                "files": saved_files,
            },
        )

    def log_message(self, fmt: str, *args: object) -> None:
        print(f"[{self.log_date_time_string()}] {self.address_string()} {fmt % args}")

    def _send_json(self, status: HTTPStatus, payload: Mapping[str, object]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        self.wfile.write(body)


def run_server(host: str, port: int, output_dir: Path) -> None:
    """启动 HTTP 服务。"""

    SnoreAudioRequestHandler.output_dir = output_dir
    server = ThreadingHTTPServer((host, port), SnoreAudioRequestHandler)
    print(f"Snore audio server listening on http://{host}:{port}")
    print(f"Upload endpoint: POST http://{host}:{port}{UPLOAD_PATH}")
    print(f"Output directory: {output_dir.resolve()}")
    server.serve_forever()


def main() -> None:
    parser = argparse.ArgumentParser(description="接收并保存 PSoC 上传的鼾声 PCM 音频")
    parser.add_argument("--host", default=DEFAULT_HOST, help="监听地址，默认 0.0.0.0")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="监听端口，默认 8080")
    parser.add_argument("--output-dir", type=Path, default=Path(DEFAULT_OUTPUT_DIR), help="保存目录")
    args = parser.parse_args()

    run_server(args.host, args.port, args.output_dir)


if __name__ == "__main__":
    main()
