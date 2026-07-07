# 多模态睡眠监测关键代码整理包

本目录是从当前比赛工程中整理出的关键源码包，用于代码审阅、比赛材料提交和快速复现实验流程。它不是对原工程的重构，也不会替代原工程目录；完整编译、烧录和联调仍建议回到原仓库执行。

## 目录结构

| 目录 | 内容 |
| --- | --- |
| `frontend/` | Web 前端，包含 React 页面、图表、标注、设备配置和数据管理页面。 |
| `backend/` | FastAPI 后端，包含采集控制、设备状态、事件详情、标注、清洗、雷达诊断和音频接入接口。 |
| `database/` | SQLite 数据库、文件存储和迁移清洗脚本的集中副本。 |
| `data/` | 数据目录结构说明，不包含真实采集数据。 |
| `result/` | 采集完成后整理出的融合标注结果数据，当前包含一组男性采集数据和一组女性采集数据。 |
| `radar/` | PSoC 6 雷达节点固件核心源码、UDP 协议配置和云端雷达采集器。 |
| `audio/` | PSoC Edge E84 音频鼾声检测固件、CM55 模型侧代码和音频上传接收服务。 |
| `requirements.txt` | Python 运行依赖汇总；前端依赖见 `frontend/package.json`。 |

## 前后端运行方法

建议启动顺序是：主后端 -> 音频接入服务 -> 前端。下面命令默认在本目录的上一级执行；如果已经进入本目录，可以去掉第一行 `cd competition_key_code`。

### 1. 安装 Python 依赖

```powershell
cd competition_key_code
python -m pip install -r requirements.txt
```

### 2. 启动主后端

主后端提供受试者、批次、事件、标注、清洗、设备状态和雷达控制接口，默认监听 `http://127.0.0.1:8080`。

```powershell
python backend\scripts\run_backend.py
```

启动后可检查：

```powershell
curl http://127.0.0.1:8080/api/health
```

### 3. 启动音频接入服务

音频服务负责接收 E84 上传的音频事件，默认监听 `http://127.0.0.1:8081`。

```powershell
python backend\scripts\run_audio_service.py
```

### 4. 启动前端

另开一个终端：

```powershell
cd competition_key_code\frontend
npm install
npm.cmd run dev
```

前端开发服务启动后，按终端输出的 Vite 地址在浏览器打开。生产构建命令：

```powershell
npm.cmd run build
```

## 雷达和音频独立服务

如果不通过主后端，也可以单独启动雷达采集器和音频上传接收器做板端联调。

```powershell
python radar\Wi-Fi_UDP_Client_1\cloud_radar_collector.py --host 0.0.0.0 --port 9988 --dataset-dir data
```

```powershell
python audio\snore_detection\tools\snore_upload_server.py --port 8080 --upload-dir data
```

## 数据目录说明

`data` 表示采集运行过程中的工作数据目录，包含受试者、批次、事件、音频、雷达、心率、运行状态和 SQLite 索引等内容。它偏向采集过程和系统运行状态，可能包含未清洗、未筛选或尚未标注完成的数据。

`result` 表示采集完成后，已经完成多模态时间对齐、融合处理，并且打好人工或自动标签的数据。也就是说，`result` 面向结果提交、复核和后续建模分析，不是板端直接上传的原始缓存。

当前 `result/` 中包含两份已标注融合结果压缩包，分别对应两位受试者，其中一组为男性采集数据，另一组为女性采集数据：

| 文件 | 内容 |
| --- | --- |
| `（wsx01）session_20260627_190058_218019_labeled_events.zip` | 已标注融合事件数据，共 36 个事件。 |
| `（ztt01）session_20260627_221446_828869_labeled_events.zip` | 已标注融合事件数据，共 44 个事件。 |

每个结果包内包含 `labels.jsonl`、事件级音频片段、雷达窗口、心率数据、时间对齐信息和事件元数据，可直接用于复核、统计分析和后续模型训练。

## 配置注意

整理包中的 Wi-Fi 密码、设备证书私钥和目标服务器地址已经脱敏为占位值。联调前需要修改：

- `audio/snore_detection/proj_cm33_ns/secure_http_client.h`
- `audio/snore_detection/proj_cm33_ns/secure_keys.h`
- `radar/Wi-Fi_UDP_Client_1/configs/wifi_config.h`
- `radar/Wi-Fi_UDP_Client_1/configs/radar_node_config.h`

固件目录只保留关键源码、Makefile、依赖清单和配置，不包含 `build/`、BSP 文档、历史预测数据和采集数据集。若要在 ModusToolbox 中完整构建，请在原工程或按 `.mtb` 依赖恢复后的工程中执行。
