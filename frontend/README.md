# 前端代码说明

本目录整理自 `sleep-monitor-frontend/`，负责睡眠监测系统的 Web 操作界面。

## 关键文件

| 文件或目录 | 作用 |
| --- | --- |
| `src/App.jsx` | 前端主入口，组织登录、仪表盘、数据管理、标注和设置页面。 |
| `src/api.js` | 后端接口封装，集中管理请求路径和数据提交逻辑。 |
| `src/components/Dashboard.jsx` | 采集概览、运行状态和事件统计展示。 |
| `src/components/EventDetail.jsx` | 单个事件的音频、雷达、心率等多模态详情展示。 |
| `src/components/DataAnnotation.jsx`、`MultiModalAnnotation.jsx` | 事件标注、队列切换和多模态数据质检。 |
| `src/components/DataManagement.jsx` | 受试者、批次和数据管理入口。 |
| `src/components/SettingsPage.jsx` | 音频板、雷达板、网络参数和连通性测试配置。 |

## 前端运行方法

前端依赖 Node.js 和 npm。Windows PowerShell 下建议使用 `npm.cmd`，避免执行策略拦截 `npm.ps1`。

```powershell
cd competition_key_code\frontend
npm install
npm.cmd run dev
```

启动后按终端输出的 Vite 地址访问页面。前端需要主后端服务已经启动，主后端运行方法见 `../backend/README.md`。

生产构建：

```powershell
npm.cmd run build
```

本地预览构建结果：

```powershell
npm.cmd run preview
```

## 对接关系

前端通过 `src/api.js` 调用后端 FastAPI 接口。开发时通常访问 Vite 服务，接口请求转发到 `http://127.0.0.1:8080` 的主后端。
