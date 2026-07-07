# 音频代码说明

本目录整理 PSoC Edge E84 音频鼾声检测相关源码、共享内存代码和音频上传接收服务。

## 关键文件

| 文件或目录 | 作用 |
| --- | --- |
| `snore_detection/proj_cm33_ns/` | E84 CM33 非安全侧工程，负责 Wi-Fi、HTTP 上传、事件服务和板端控制。 |
| `snore_detection/proj_cm33_ns/audio.c` | 麦克风音频采集和音频缓冲。 |
| `snore_detection/proj_cm33_ns/service.c` | 鼾声事件音频片段上传和事件元数据组织。 |
| `snore_detection/proj_cm33_ns/secure_http_client.*` | HTTP 客户端、服务端地址和网络请求封装，整理包中 Wi-Fi 与主机配置已脱敏。 |
| `snore_detection/proj_cm33_ns/secure_keys.h` | 设备证书和根证书占位文件，真实联调前必须替换。 |
| `snore_detection/proj_cm55/` | CM55 模型侧工程，包含模型输入、鼾声触发策略和模型数组。 |
| `snore_detection/shared/` | CM33 与 CM55 之间共享内存、版本号和日志工具。 |
| `snore_detection/tools/snore_upload_server.py` | 独立音频上传接收器，兼容 `/api/audio/events` 并可转发雷达裁剪事件。 |
| `cloud_audio_service/main.py` | FastAPI 音频接入服务，和主后端共享 `backend/app` 存储逻辑。 |
| `snore_audio_server.py` | 较轻量的本地 PCM/WAV 接收脚本。 |

## 运行音频接收服务

主系统音频服务：

```powershell
cd competition_key_code
python backend\scripts\run_audio_service.py
```

独立上传接收脚本：

```powershell
python audio\snore_detection\tools\snore_upload_server.py --port 8080 --upload-dir data
```

## 板端配置

联调前需要修改：

- `snore_detection/proj_cm33_ns/secure_http_client.h`：替换 Wi-Fi、后端 IP 和端口。
- `snore_detection/proj_cm33_ns/secure_keys.h`：替换真实证书和私钥，或按当前 HTTP/HTTPS 方案调整。

E84 固件构建依赖 ModusToolbox 和对应 BSP。本整理包保留核心源码、Makefile、`.mtb` 依赖清单和模型代码，不包含构建产物。
