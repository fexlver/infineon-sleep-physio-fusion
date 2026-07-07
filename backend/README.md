# 后端代码说明

本目录整理自 `sleep-monitor-app/backend/` 和 `sleep-monitor-app/scripts/`，核心是 FastAPI 主服务。

## 关键文件

| 文件 | 作用 |
| --- | --- |
| `app/main.py` | FastAPI 应用入口，注册采集、受试者、批次、事件、标注、设备和清洗相关接口。 |
| `app/config.py` | 数据目录、SQLite 路径、雷达 UDP 端口和音频服务地址等集中配置。 |
| `app/radar_service.py` | 后端内置雷达 UDP 接收与会话生命周期管理。 |
| `app/audio_ingest.py` | 接收 E84 上传的 PCM 音频事件，并写入统一事件目录。 |
| `app/device_link.py`、`device_status.py` | 设备配置、心跳、在线状态和链路测试。 |
| `app/event_detail.py` | 事件详情解析，读取音频、雷达、心率和元数据。 |
| `app/annotations.py` | 标注保存、历史记录和导出。 |
| `app/cleaning.py`、`external_audio_model.py` | 数据质量评估和外部鼾声模型推理封装。 |
| `scripts/run_backend.py` | 整理包内可用的主后端启动脚本。 |
| `scripts/run_audio_service.py` | 整理包内可用的音频接入服务启动脚本。 |

## 后端运行方法

### 1. 安装 Python 依赖

```powershell
cd competition_key_code
python -m pip install -r requirements.txt
```

### 2. 启动主后端

主后端默认监听 `0.0.0.0:8080`，浏览器和前端可以通过 `http://127.0.0.1:8080` 访问。

```powershell
python backend\scripts\run_backend.py
```

启动后可以检查健康接口：

```powershell
curl http://127.0.0.1:8080/api/health
```

### 3. 启动音频接入服务

音频接入服务默认监听 `0.0.0.0:8081`，用于接收 E84 上传的音频事件。

```powershell
python backend\scripts\run_audio_service.py
```

### 4. 推荐启动顺序

1. 先启动主后端。
2. 再启动音频接入服务。
3. 启动前端。
4. 最后打开板端设备或独立雷达采集器进行联调。

## 数据流

1. 前端调用 `app/main.py` 中的接口创建受试者和采集批次。
2. E84 音频节点通过 `/api/audio/events` 上传 PCM 音频和事件元数据。
3. 雷达节点通过 UDP `9988` 持续上传雷达帧。
4. 后端按事件编号和时间戳把音频、雷达、心率、标注写入统一数据目录。
5. 前端读取事件详情和标注队列，完成质检、筛选和导出。

数据库和文件落盘逻辑也保留在 `backend/app/` 中；为了便于审阅，数据库相关文件另在 `../database/` 做了集中副本。
