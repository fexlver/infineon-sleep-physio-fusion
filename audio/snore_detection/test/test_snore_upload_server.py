import http.client
import json
import sys
import tempfile
import threading
import time
import unittest
import wave
from http.server import ThreadingHTTPServer
from pathlib import Path


TOOLS_DIR = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS_DIR))

from snore_upload_server import (  # noqa: E402
    build_event_directory_name,
    build_radar_event_payload,
    build_session_directory,
    collect_session_status,
    ensure_session_metadata,
    SnoreUploadHandler,
    write_wav_from_pcm,
)


class SnoreUploadServerTest(unittest.TestCase):
    def test_build_radar_event_payload_uses_record_window(self):
        payload = build_radar_event_payload(
            {
                "event_id": "1",
                "node_id": "node_audio_e84",
                "trigger_device_ms": "85824",
                "record_end_device_ms": "95824",
                "duration_ms": "10000",
            },
            received_at_unix_ms=1_000_000,
            content_length=320000,
            wav_file="event.wav",
        )

        self.assertEqual(payload["type"], "snore_event")
        self.assertEqual(payload["event_id"], "audio_1")
        self.assertEqual(payload["node_id"], "node_audio_e84")
        self.assertEqual(payload["trigger_cloud_timestamp_us"], 990_000_000)
        self.assertEqual(payload["audio_bytes"], 320000)
        self.assertEqual(payload["audio_file"], "event.wav")
        self.assertEqual(payload["audio_wav_file"], "event.wav")

    def test_build_radar_event_payload_falls_back_to_duration(self):
        payload = build_radar_event_payload(
            {"event_id": "abc", "duration_ms": "2500"},
            received_at_unix_ms=10_000,
            content_length=10,
            wav_file="event.wav",
            trigger_adjust_ms=-100,
        )

        self.assertEqual(payload["event_id"], "audio_abc")
        self.assertEqual(payload["trigger_cloud_timestamp_us"], 7_400_000)

    def test_build_radar_event_payload_sanitizes_event_id(self):
        payload = build_radar_event_payload(
            {"event_id": "../bad name"},
            received_at_unix_ms=10,
            content_length=1,
            wav_file="event.wav",
        )

        self.assertEqual(payload["event_id"], "audio_.._bad_name")

    def test_build_radar_event_payload_can_use_time_event_dir(self):
        payload = build_radar_event_payload(
            {"event_id": "1"},
            received_at_unix_ms=10,
            content_length=1,
            wav_file=(
                "sessions/sess_001/events/"
                "20260616_160610_123_node_audio_e84_event_1/audio.wav"
            ),
            event_storage_id="20260616_160610_123_node_audio_e84_event_1",
        )

        self.assertEqual(payload["event_id"], "20260616_160610_123_node_audio_e84_event_1")
        self.assertEqual(
            payload["audio_wav_file"],
            (
                "sessions/sess_001/events/"
                "20260616_160610_123_node_audio_e84_event_1/audio.wav"
            ),
        )

    def test_build_event_directory_name_uses_time_node_and_event_id(self):
        directory_name = build_event_directory_name(
            {"event_id": "../bad name", "node_id": "node audio/e84"},
            received_at_unix_ms=1_783_164_970_123,
        )

        self.assertRegex(directory_name, r"^\d{8}_\d{6}_123_node_audio_e84_event_.._bad_name$")

    def test_http_upload_writes_audio_under_time_event_directory(self):
        pcm_data = b"\x00\x00\xff\x7f" * 8
        with tempfile.TemporaryDirectory() as temp_dir:
            upload_dir = Path(temp_dir)
            server = ThreadingHTTPServer(("127.0.0.1", 0), SnoreUploadHandler)
            server.upload_dir = upload_dir  # type: ignore[attr-defined]
            server.subject_id = "sub_001"  # type: ignore[attr-defined]
            server.session_id = "sess_001"  # type: ignore[attr-defined]
            server.scene_id = "supine_quiet"  # type: ignore[attr-defined]
            server.scene_description = "仰卧安静睡眠"  # type: ignore[attr-defined]
            server.session_started_at_unix_ms = 1_783_164_900_000  # type: ignore[attr-defined]
            server.radar_event_enabled = False  # type: ignore[attr-defined]
            server.radar_trigger_adjust_ms = 0  # type: ignore[attr-defined]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                port = server.server_address[1]
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request(
                    "POST",
                    "/api/audio/events?event_id=1&node_id=node_audio_e84&duration_ms=10000",
                    body=pcm_data,
                    headers={"Content-Type": "application/octet-stream"},
                )
                response = conn.getresponse()
                response_body = json.loads(response.read().decode("utf-8"))
                conn.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

            self.assertEqual(response.status, 201)
            session_dir = upload_dir / "sessions" / "sess_001"
            event_dir = session_dir / "events" / response_body["event_dir"]
            self.assertFalse((event_dir / "audio.pcm").exists())
            self.assertTrue((event_dir / "audio.wav").exists())
            self.assertTrue((event_dir / "audio_meta.json").exists())
            self.assertTrue((session_dir / "scene_meta.json").exists())
            self.assertTrue((session_dir / "session_meta.json").exists())
            expected_audio_file = (
                f"sessions/sess_001/events/{response_body['event_dir']}/audio.wav"
            )
            self.assertEqual(response_body["subject_id"], "sub_001")
            self.assertEqual(response_body["session_id"], "sess_001")
            self.assertEqual(response_body["scene_id"], "supine_quiet")
            self.assertEqual(response_body["audio_file"], expected_audio_file)
            self.assertEqual(response_body["wav_file"], expected_audio_file)
            self.assertFalse(list(upload_dir.glob("*.pcm")))

    def test_session_status_reports_duration_count_and_recent_audio(self):
        pcm_data = b"\x00\x00\xff\x7f" * 8
        with tempfile.TemporaryDirectory() as temp_dir:
            upload_dir = Path(temp_dir)
            server = ThreadingHTTPServer(("127.0.0.1", 0), SnoreUploadHandler)
            server.upload_dir = upload_dir  # type: ignore[attr-defined]
            server.subject_id = "sub_001"  # type: ignore[attr-defined]
            server.session_id = "sess_001"  # type: ignore[attr-defined]
            server.scene_id = "lateral_quiet"  # type: ignore[attr-defined]
            server.scene_description = "侧卧安静睡眠"  # type: ignore[attr-defined]
            server.session_started_at_unix_ms = int(time.time() * 1000) - 65_000  # type: ignore[attr-defined]
            server.radar_event_enabled = False  # type: ignore[attr-defined]
            server.radar_trigger_adjust_ms = 0  # type: ignore[attr-defined]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                port = server.server_address[1]
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request(
                    "POST",
                    "/api/audio/events?event_id=1&node_id=node_audio_e84&duration_ms=10000",
                    body=pcm_data,
                    headers={"Content-Type": "application/octet-stream"},
                )
                response = conn.getresponse()
                response.read()
                conn.close()

                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request("GET", "/api/session/status")
                status_response = conn.getresponse()
                status_body = json.loads(status_response.read().decode("utf-8"))
                conn.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

            self.assertEqual(response.status, 201)
            self.assertEqual(status_response.status, 200)
            self.assertEqual(status_body["subject_id"], "sub_001")
            self.assertEqual(status_body["session_id"], "sess_001")
            self.assertGreaterEqual(status_body["duration_seconds"], 65)
            self.assertEqual(status_body["audio_event_count"], 1)
            self.assertEqual(len(status_body["recent_audio"]), 1)
            self.assertTrue(status_body["recent_audio"][0]["audio_file"].endswith("/audio.wav"))

    def test_collect_session_status_handles_empty_session(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            upload_dir = Path(temp_dir)
            session_dir = build_session_directory(upload_dir, "sub_001", "sess_001")
            ensure_session_metadata(
                session_dir,
                "sub_001",
                "sess_001",
                "quiet",
                "安静睡眠",
                started_at_unix_ms=1_000,
            )

            status = collect_session_status(
                upload_dir,
                "sub_001",
                "sess_001",
                "quiet",
                "安静睡眠",
                started_at_unix_ms=1_000,
                now_unix_ms=11_000,
            )

            self.assertEqual(status["duration_seconds"], 10)
            self.assertEqual(status["audio_event_count"], 0)
            self.assertEqual(status["recent_audio"], [])

    def test_write_wav_from_pcm_creates_playable_wav(self):
        pcm_data = (b"\x00\x00\xff\x7f" * 8)
        with tempfile.TemporaryDirectory() as temp_dir:
            wav_path = Path(temp_dir) / "event.wav"
            write_wav_from_pcm(wav_path, pcm_data, sample_rate_hz=16000, channels=1)

            with wave.open(str(wav_path), "rb") as wav_file:
                self.assertEqual(wav_file.getnchannels(), 1)
                self.assertEqual(wav_file.getframerate(), 16000)
                self.assertEqual(wav_file.getsampwidth(), 2)
                self.assertEqual(wav_file.readframes(wav_file.getnframes()), pcm_data)


if __name__ == "__main__":
    unittest.main()
