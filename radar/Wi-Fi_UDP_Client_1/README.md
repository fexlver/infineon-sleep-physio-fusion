# PSoC 6 BGT60 Radar Node

这个工程是双板多模态睡眠采集系统中的 **雷达节点固件**，不再是原始 Infineon LED UDP 示例。

系统整体职责划分：

- E84 节点：音频采集、Deepcraft 鼾声检测、鼾声事件触发、音频片段保存。
- PSoC 6 + BGT60 节点：毫米波雷达原始帧持续采集，并通过 UDP 持续上报。
- 云端/电脑：维护最近 30 秒雷达缓存，收到 E84 鼾声事件后裁剪 `trigger - 2s` 到 `trigger + 10s` 的雷达数据。

## 数据流

```text
BGT60 雷达 -> SPI FIFO -> PSoC 6 FreeRTOS radar_task
          -> SLPD 多模态帧头 + uint16 原始 payload
          -> UDP 持续发送到云端/电脑
```

雷达节点默认启动后自动进入连续传输模式，不等待 E84 事件触发。这样云端能保留鼾声触发前 2 秒的雷达数据。

## UDP 协议

雷达二进制包使用统一多模态帧头：

```c
typedef struct {
    uint32_t magic;          /* 'SLPD' */
    uint16_t header_len;     /* 36 */
    uint16_t version;        /* 1 */
    uint16_t sensor_id;      /* 4: radar_external */
    uint16_t flags;
    uint64_t timestamp_us;   /* 雷达节点本地时间 */
    uint32_t sequence_id;    /* 雷达帧号 */
    uint32_t sample_rate_hz;
    uint32_t payload_len;
    uint32_t crc32;
} data_frame_header_t;
```

payload 第一版保持 `uint16_t` 小端原始雷达采样，不做压缩、不做特征提取。CRC32 覆盖 header 中 `crc32` 字段之前的内容和 payload。

心跳包是 JSON 文本：

```json
{
  "type": "heartbeat",
  "node_id": "node_radar_001",
  "sensor_id": "radar_external",
  "device_timestamp_us": 123456789,
  "sequence_id": 1024
}
```

## 配置

主要配置在 `configs/radar_node_config.h` 和 `configs/wifi_config.h`：

- `RADAR_NODE_ID`：雷达节点 ID。
- `RADAR_UDP_TARGET_IP_ADDRESS`：云端/电脑接收地址。
- `RADAR_UDP_PORT`：UDP 端口，默认 `9988`。
- `RADAR_HEARTBEAT_INTERVAL_MS`：心跳周期。
- `WIFI_SSID`、`WIFI_PASSWORD`、`WIFI_SECURITY`：Wi-Fi 配置。

如需在编译时覆盖目标 IP，可通过 `DEFINES` 增加 `RADAR_UDP_TARGET_IP_ADDRESS=...`。

## 云端接收

本仓库提供第一版云端接收脚本：

```bash
python cloud_radar_collector.py --host 0.0.0.0 --port 9988 --dataset-dir dataset
```

脚本行为：

- 持续接收雷达 UDP 二进制帧。
- 校验 `SLPD` 帧头、payload 长度和 CRC。
- 维护最近 30 秒雷达环形缓存。
- 接收 E84 事件 JSON 后，裁剪 `trigger_timestamp_us - 2s` 到 `trigger_timestamp_us + 10s` 的雷达帧。
- 生成事件目录：

```text
dataset/
  events/
    event_000001/
      radar_frames.bin
      radar_frames.npy
      meta.json
  logs/
    heartbeat.jsonl
    packet_stats.jsonl
```

E84 事件 JSON 格式第一版约定：

```json
{
  "type": "snore_event",
  "event_id": "event_000001",
  "trigger_timestamp_us": 1234567890,
  "confidence": 0.82,
  "audio_file": "event_000001_audio.wav"
}
```

## 构建与烧录

使用 ModusToolbox 命令行环境：

```bash
make build
make program
```

当前 Makefile 目标为 `APP_CY8CKIT-062S2-AI`，工具链默认为 `GCC_ARM`。

## 测试

Python 云端协议和缓存测试：

```bash
python -m unittest discover -s test
```

固件侧建议测试：

- 连续发送 1 小时，确认 `sequence_id` 单调递增。
- 云端统计接收帧率、丢包数和 CRC 错误数。
- 云端缓存始终只保留最近 30 秒，不无限增长。
- E84 触发事件后，云端生成包含雷达片段和 `meta.json` 的事件目录。
