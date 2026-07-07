# 鼾声音频接收后端

这个后端用于接收 `proj_cm33_ns/service.c` 上传的原始 PCM 音频，并保存为可播放的 WAV 文件。

## 启动

在项目根目录运行：

```bash
python snore_audio_server.py --host 0.0.0.0 --port 8080 --output-dir captures
```

板端当前配置：

```c
#define HTTP_SERVER_HOST "172.20.10.2"
#define HTTP_PORT 8080
```

所以电脑需要和板子在同一个网络下，并且 `HTTP_SERVER_HOST` 要改成运行本后端电脑的 IP。

## 接口

```text
POST /snore/audio?...metadata...
Content-Type: application/octet-stream
Body: 10 秒原始 PCM
```

当前约定的音频格式：

```text
sample_rate = 16000
channels = 1
format = pcm_s16le
duration_ms = 10000
audio_bytes = 320000
```

## 保存结果

每次上传会在 `captures/` 下生成三类文件：

```text
snore_event_xxx.pcm   原始 PCM 数据
snore_event_xxx.wav   可直接播放的 WAV
snore_event_xxx.json  metadata
```

后续做数据清洗和标注时，优先使用 `.wav` 播放检查，保留 `.pcm` 作为原始数据备份。

## 健康检查

```text
GET /health
```

返回：

```json
{"status": "ok"}
```
