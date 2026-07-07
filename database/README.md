# 数据库与存储代码说明

本目录把后端中的数据库和文件存储相关代码单独集中出来，便于查看数据模型。运行时主后端仍使用 `../backend/app/` 中的同名模块。

## 关键文件

| 文件 | 作用 |
| --- | --- |
| `config.py` | 定义 `data/`、`subjects/`、`sessions/`、`runtime/` 和 SQLite 数据库路径。 |
| `db.py` | SQLite 连接、建表、用户、批次、事件、标注和清洗结果索引。 |
| `storage.py` | 统一事件目录、JSON 元数据、WAV/BIN/NPY 文件路径和安全文件名处理。 |
| `annotations.py` | 标注记录写入、读取和导出逻辑。 |
| `cleaning.py` | 事件质量评估、雷达缺失检查和清洗结果写库。 |
| `scripts/migrate_sessions_to_subjects.py` | 旧会话目录到受试者结构的迁移脚本。 |
| `scripts/filter_subject_events_by_time.py` | 按时间窗口过滤受试者事件的辅助脚本。 |

## 数据目录说明

`data` 是运行时工作目录，保存采集过程中的原始音频、雷达、心率、事件元数据、运行状态和 SQLite 索引。代码整理包不附带真实数据，只保留 `../data/README.md` 说明推荐结构。

`result` 是采集后已经融合好并打好标签的数据目录。它应当用于比赛提交、复核和后续模型训练分析；不要把它理解成板端刚上传的原始缓存。

更详细的数据目录结构见 `../data/README.md`。

## SQLite 表

`db.py` 中初始化以下表：

- `subjects`：受试者信息。
- `sessions`：采集批次信息。
- `users`、`auth_tokens`：前端登录和访问令牌。
- `events`：统一事件索引，关联音频、雷达、心率和存储路径。
- `cleaning_results`：自动清洗和质量评估结果。
- `annotations`、`annotation_history`：人工标注和标注历史。
