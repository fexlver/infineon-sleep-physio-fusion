# CY8CKIT 雷达节点统一后端配置

本工程的 `Wi-Fi_UDP_Client_1` 用作 CY8CKIT-062S2-AI 雷达上传固件，
与 `DEEPCRAFT_Deploy_Ready_Model/snore_audio_server.py` 统一后端对接。

## 网络配置

```c
#define WIFI_SSID      "dbgroup"
#define WIFI_PASSWORD  "1qaz2wsx@"
```

默认 UDP 目标为运行统一后端的电脑：

```c
#define UDP_TARGET_IP_ADDRESS MAKE_IPV4_ADDRESS(192,168,1,16)
#define UDP_SERVER_PORT       9988
```

如果电脑 IP 变化，优先通过编译宏覆盖 `UDP_TARGET_IP_ADDRESS`，或修改
`Wi-Fi_UDP_Client_1/source/udp_server.c` 中的默认值。

## 雷达 UDP 协议

雷达帧为二进制 UDP 包：

```text
magic(2)="RD"
version(1)=1
header_len(1)=22
frame_num(4, little-endian)
device_timestamp_ms(8, little-endian)
payload_len(2, little-endian)=1024
crc32(4, little-endian)
payload=512 个 uint16 小端采样
```

心跳为文本 UDP 包：

```text
RADAR_HEARTBEAT node_id=node_radar_001 device_timestamp_ms=<ms> frame_num=<n>
```

后端启动命令：

```bash
python snore_audio_server.py --host 0.0.0.0 --http-port 8080 --radar-udp-port 9988 --output-dir captures
```
