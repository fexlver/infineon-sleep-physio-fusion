import ast
import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from cloud_radar_collector import (  # noqa: E402
    DATA_FRAME_CRC_OFFSET,
    DATA_FRAME_HEADER_LEN,
    DATA_FRAME_MAGIC,
    HEADER_STRUCT,
    SENSOR_ID_RADAR_EXTERNAL,
    PendingEvent,
    RadarFrame,
    RadarRingBuffer,
    crc32_for_frame,
    parse_event,
    parse_radar_frame,
    write_event,
)


def read_radar_npy(path):
    data = path.read_bytes()
    if data[:6] != b"\x93NUMPY":
        raise AssertionError("invalid npy magic")
    header_len = struct.unpack_from("<H", data, 8)[0]
    header = ast.literal_eval(data[10 : 10 + header_len].decode("latin1").strip())
    max_sample_count = header["descr"][-1][2][0]
    row_header_size = struct.calcsize("<IQQIII")
    row_size = row_header_size + max_sample_count * 2
    rows = []
    offset = 10 + header_len
    for index in range(header["shape"][0]):
        row_offset = offset + index * row_size
        sequence_id, timestamp_us, cloud_receive_timestamp_us, sample_rate_hz, payload_len, sample_count = (
            struct.unpack_from("<IQQIII", data, row_offset)
        )
        samples = struct.unpack_from(f"<{max_sample_count}H", data, row_offset + row_header_size)
        rows.append(
            {
                "sequence_id": sequence_id,
                "timestamp_us": timestamp_us,
                "cloud_receive_timestamp_us": cloud_receive_timestamp_us,
                "sample_rate_hz": sample_rate_hz,
                "payload_len": payload_len,
                "sample_count": sample_count,
                "samples": samples[:sample_count],
            }
        )
    return header, rows


def build_packet(timestamp_us=1_000_000, sequence_id=1, payload=None):
    payload = payload if payload is not None else struct.pack("<4H", 1, 2, 3, 4)
    header = HEADER_STRUCT.pack(
        DATA_FRAME_MAGIC,
        DATA_FRAME_HEADER_LEN,
        1,
        SENSOR_ID_RADAR_EXTERNAL,
        0,
        timestamp_us,
        sequence_id,
        2_000_000,
        len(payload),
        0,
    )
    packet_with_empty_crc = header + payload
    crc = crc32_for_frame(packet_with_empty_crc)
    header_with_crc = bytearray(header)
    struct.pack_into("<I", header_with_crc, DATA_FRAME_CRC_OFFSET, crc)
    return bytes(header_with_crc) + payload


class CloudRadarCollectorTest(unittest.TestCase):
    def test_parse_valid_radar_frame(self):
        packet = build_packet(timestamp_us=123_456, sequence_id=7)

        frame = parse_radar_frame(packet, ("127.0.0.1", 9988))

        self.assertEqual(frame.timestamp_us, 123_456)
        self.assertEqual(frame.sequence_id, 7)
        self.assertEqual(frame.sample_rate_hz, 2_000_000)
        self.assertEqual(frame.payload_len, 8)

    def test_reject_crc_mismatch(self):
        packet = bytearray(build_packet())
        packet[-1] ^= 0x01

        with self.assertRaisesRegex(ValueError, "crc mismatch"):
            parse_radar_frame(bytes(packet), ("127.0.0.1", 9988))

    def test_ring_buffer_keeps_last_30_seconds(self):
        ring = RadarRingBuffer(duration_seconds=30)
        for idx, timestamp_us in enumerate([0, 10_000_000, 30_000_000, 31_000_000], start=1):
            ring.append(
                RadarFrame(
                    raw_packet=build_packet(timestamp_us=timestamp_us, sequence_id=idx),
                    timestamp_us=timestamp_us,
                    sequence_id=idx,
                    sample_rate_hz=2_000_000,
                    payload_len=8,
                    cloud_receive_timestamp_us=timestamp_us,
                    source=("127.0.0.1", 9988),
                )
            )

        self.assertEqual([frame.sequence_id for frame in ring.frames], [2, 3, 4])

    def test_write_event_records_incomplete_pre_window_and_missing_sequences(self):
        frames = [
            parse_radar_frame(build_packet(timestamp_us=1_000_000, sequence_id=1), ("127.0.0.1", 9988)),
            parse_radar_frame(build_packet(timestamp_us=2_000_000, sequence_id=3), ("127.0.0.1", 9988)),
        ]
        event = PendingEvent(
            event_id="event_test",
            trigger_timestamp_us=2_000_000,
            start_timestamp_us=0,
            end_timestamp_us=12_000_000,
            ready_after_cloud_us=0,
            radar_time_offset_us=100,
            source_payload={"type": "snore_event", "event_id": "event_test", "trigger_timestamp_us": 2_000_000},
        )

        with tempfile.TemporaryDirectory() as tmp_dir:
            write_event(Path(tmp_dir), event, frames, pre_incomplete=True)
            meta_path = Path(tmp_dir) / "events" / "event_test" / "meta.json"
            radar_path = Path(tmp_dir) / "events" / "event_test" / "radar_frames.bin"
            npy_path = Path(tmp_dir) / "events" / "event_test" / "radar_frames.npy"

            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            npy_header, npy_rows = read_radar_npy(npy_path)

            self.assertTrue(radar_path.exists())
            self.assertTrue(npy_path.exists())
            self.assertEqual(meta["files"]["radar_binary"], "radar_frames.bin")
            self.assertEqual(meta["files"]["radar_npy"], "radar_frames.npy")
            self.assertTrue(meta["radar_window"]["pre_window_incomplete"])
            self.assertEqual(meta["radar_window"]["frame_count"], 2)
            self.assertEqual(meta["radar_window"]["missing_sequence_ranges"], [[2, 2]])
            self.assertEqual(meta["sync"]["radar_time_offset_us"], 100)
            self.assertEqual(npy_header["shape"], (2,))
            self.assertEqual(len(npy_rows), 2)
            self.assertEqual(npy_rows[0]["sequence_id"], 1)
            self.assertEqual(npy_rows[0]["sample_count"], 4)
            self.assertEqual(npy_rows[0]["samples"], (1, 2, 3, 4))
            self.assertEqual(npy_rows[1]["sequence_id"], 3)
            self.assertEqual(npy_rows[1]["sample_count"], 4)
            self.assertEqual(npy_rows[1]["samples"], (1, 2, 3, 4))

    def test_parse_event_converts_cloud_timestamp_with_offset(self):
        event = parse_event(
            {
                "type": "snore_event",
                "event_id": "audio_1",
                "trigger_cloud_timestamp_us": 1_000_000_000,
            },
            radar_time_offset_us=900_000_000,
        )

        self.assertIsNotNone(event)
        assert event is not None
        self.assertEqual(event.event_id, "audio_1")
        self.assertEqual(event.trigger_timestamp_us, 100_000_000)

    def test_parse_event_reports_missing_offset_for_cloud_timestamp(self):
        with self.assertRaisesRegex(ValueError, "radar time offset is not ready"):
            parse_event(
                {
                    "type": "snore_event",
                    "event_id": "audio_1",
                    "trigger_cloud_timestamp_us": 1_000_000_000,
                },
                radar_time_offset_us=None,
            )


if __name__ == "__main__":
    unittest.main()
