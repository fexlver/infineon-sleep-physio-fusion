# 雷达代码说明

本目录整理 PSoC 6 雷达节点固件核心代码和云端雷达采集器。

## 关键文件

| 文件或目录 | 作用 |
| --- | --- |
| `Wi-Fi_UDP_Client_1/source/main.c` | 雷达节点主入口，初始化系统、Wi-Fi、雷达任务和 UDP 发送。 |
| `Wi-Fi_UDP_Client_1/source/radar_task.c` | 雷达帧采集、时间戳、序列号和原始数据组织。 |
| `Wi-Fi_UDP_Client_1/source/udp_server.c` | UDP 发送、心跳、目标主机配置和网络状态处理。 |
| `Wi-Fi_UDP_Client_1/source/multimodal_protocol.h` | 多模态数据帧协议字段定义。 |
| `Wi-Fi_UDP_Client_1/configs/wifi_config.h` | Wi-Fi SSID 和密码配置，整理包中已脱敏。 |
| `Wi-Fi_UDP_Client_1/configs/radar_node_config.h` | 雷达节点 ID、UDP 目标 IP、端口和心跳配置。 |
| `Wi-Fi_UDP_Client_1/cloud_radar_collector.py` | 云端/电脑端雷达 UDP 接收、CRC 校验、30 秒环形缓冲和事件窗口裁剪。 |
| `radar_processor.py` | 雷达数据后处理辅助代码。 |

## 运行采集器

```powershell
cd competition_key_code
python radar\Wi-Fi_UDP_Client_1\cloud_radar_collector.py --host 0.0.0.0 --port 9988 --dataset-dir data
```

## 板端配置

联调前需要修改：

- `Wi-Fi_UDP_Client_1/configs/wifi_config.h`：替换 `YOUR_WIFI_SSID` 和 `YOUR_WIFI_PASSWORD`。
- `Wi-Fi_UDP_Client_1/configs/radar_node_config.h`：把 `192.168.1.100` 改为运行后端或采集器的电脑/云端地址。

固件构建依赖 ModusToolbox、BSP 和 `.mtb` 依赖恢复。本目录保留关键源码和依赖清单，不包含 `build/` 输出和 BSP 文档缓存。

## 协议说明

雷达节点持续发送 UDP 二进制帧。云端采集器校验帧头、长度、CRC 和序列号，并维护最近 30 秒雷达环形缓冲。收到音频鼾声事件后，采集器按事件时间戳裁剪前后窗口，保存到统一事件目录。
