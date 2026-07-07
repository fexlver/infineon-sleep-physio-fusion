import { useEffect, useState } from 'react'
import { AlertCircle, CheckCircle, Clock, Database, HardDrive, Play, RefreshCw, Square, Volume2, Wifi } from 'lucide-react'
import { api } from '../api'

const STATUS_REFRESH_MS = 60 * 1000

function formatBytes(value) {
  const bytes = Number(value || 0)
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`
}

function formatDuration(seconds) {
  if (seconds === null || seconds === undefined) return '-'
  const total = Number(seconds || 0)
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const secs = total % 60
  return hours > 0 ? `${hours}小时${minutes}分` : `${minutes}分${secs}秒`
}

function formatTime(value) {
  if (!value) return '-'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString()
}

function deviceStateClass(state) {
  if (state === 'online') return 'bg-green-50 text-green-700 border-green-100'
  if (state === 'waiting_data') return 'bg-blue-50 text-blue-700 border-blue-100'
  if (state === 'timeout') return 'bg-yellow-50 text-yellow-700 border-yellow-100'
  return 'bg-gray-50 text-gray-600 border-gray-100'
}

function summarizeAudioEvents(events, serviceAudio = {}) {
  const audioEvents = (Array.isArray(events) ? events : [])
    .filter((event) => event?.files?.audio_meta || Number(event?.audio_bytes || 0) > 0)
    .sort((a, b) => {
      const timeDiff = Number(b.received_at_unix_ms || 0) - Number(a.received_at_unix_ms || 0)
      if (timeDiff !== 0) return timeDiff
      return String(b.event_id || '').localeCompare(String(a.event_id || ''))
    })
  const lastEvent = audioEvents[0]

  return {
    ...serviceAudio,
    // 控制台展示当前批次已经落盘的数据，避免服务重启后内存计数归零导致误判。
    accepted_count: audioEvents.length,
    total_audio_bytes: audioEvents.reduce((sum, event) => sum + Number(event.audio_bytes || 0), 0),
    last_audio_at: lastEvent?.received_at_unix_ms || null,
    last_event_dir: lastEvent?.event_id || null,
    recent_audio: audioEvents.slice(0, 5),
  }
}

function Dashboard() {
  const [sessions, setSessions] = useState([])
  const [capture, setCapture] = useState(null)
  const [selectedSession, setSelectedSession] = useState('')
  const [message, setMessage] = useState('')

  const load = async () => {
    try {
      const [sessionList, captureStatus] = await Promise.all([
        api.sessions(),
        api.captureStatus(),
      ])
      const activeSessionId = captureStatus.active_session?.session_id
      let nextCaptureStatus = captureStatus
      if (activeSessionId) {
        const events = await api.sessionEvents(activeSessionId)
        nextCaptureStatus = {
          ...captureStatus,
          audio: summarizeAudioEvents(events, captureStatus.audio),
        }
      }
      setSessions(sessionList)
      setCapture(nextCaptureStatus)
      setSelectedSession((current) => {
        if (activeSessionId) return activeSessionId
        return sessionList.some((session) => session.session_id === current)
          ? current
          : sessionList[0]?.session_id || ''
      })
      setMessage('')
    } catch (error) {
      setMessage(`后端未连接：${error.message}`)
    }
  }

  useEffect(() => {
    load()
    const timer = window.setInterval(load, STATUS_REFRESH_MS)
    return () => window.clearInterval(timer)
  }, [])

  const handleToggleCapture = async () => {
    const sessionId = capture?.active_session?.session_id
    if (!sessionId && !selectedSession) {
      setMessage('请先在数据管理页创建采集批次')
      return
    }

    try {
      if (sessionId) {
        await api.stopSession(sessionId)
      } else {
        await api.startSession(selectedSession)
      }
      await load()
    } catch (error) {
      setMessage(`${sessionId ? '停止' : '开始'}采集失败：${error.message}`)
      await load()
    }
  }

  const audio = capture?.audio || {}
  const radar = capture?.radar || {}
  const devices = capture?.devices || {}
  const audioDevice = devices.audio || {}
  const radarDevice = devices.radar || {}
  const activeSessionId = capture?.active_session?.session_id
  const selectedSessionData = sessions.find((session) => session.session_id === selectedSession)
  const isCapturing = Boolean(activeSessionId)
  const displayedSessionId = activeSessionId || selectedSession
  const displayedDurationSeconds = isCapturing
    ? capture?.elapsed_seconds
    : selectedSessionData?.capture_duration_seconds

  const overview = [
    { label: '当前采集批次', value: displayedSessionId || '未选择批次', hint: isCapturing ? '新数据写入当前批次' : '当前选中批次', icon: Database },
    { label: '采集时长', value: formatDuration(displayedDurationSeconds), hint: '按批次累计采集时间', icon: Clock },
    { label: '音频事件数', value: audio.accepted_count ?? 0, hint: `累计 ${formatBytes(audio.total_audio_bytes)}`, icon: Volume2 },
    { label: '最近音频', value: formatTime(audio.last_audio_at), hint: audio.last_event_dir || '尚未收到音频', icon: HardDrive },
  ]

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-xl font-bold text-gray-900">采集控制</h2>
          <p className="text-sm text-gray-500">采集阶段负责激活音频接收、启动雷达接收并归档数据，不做实时内容判断。</p>
        </div>
        <button onClick={load} className="flex items-center space-x-2 px-4 py-2 bg-gray-100 hover:bg-gray-200 text-gray-700 font-medium rounded-lg">
          <RefreshCw className="w-4 h-4" />
          <span>刷新状态</span>
        </button>
      </div>

      {message && (
        <div className="flex items-center space-x-2 p-4 bg-yellow-50 text-yellow-800 rounded-lg border border-yellow-100">
          <AlertCircle className="w-5 h-5" />
          <span className="text-sm">{message}</span>
        </div>
      )}

      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <div className="bg-white rounded-xl shadow-sm p-5 border border-gray-100">
          <div className="flex items-center justify-between">
            <div>
              <p className="text-sm text-gray-500">FastAPI 后端</p>
              <p className="text-2xl font-bold text-gray-900 mt-1">{capture?.fastapi?.running ? '已启动' : '未知'}</p>
              <p className="text-xs text-gray-500 mt-1">HTTP 8080 /api/capture/status</p>
            </div>
            <CheckCircle className="w-10 h-10 text-green-500" />
          </div>
        </div>

        <div className="bg-white rounded-xl shadow-sm p-5 border border-gray-100">
          <div className="flex items-center justify-between">
            <div>
              <p className="text-sm text-gray-500">音频接收服务</p>
              <p className="text-2xl font-bold text-gray-900 mt-1">{audio.enabled ? '已激活' : '未激活'}</p>
              <p className="text-xs text-gray-500 mt-1">HTTP 8081 /audio/events</p>
            </div>
            <Volume2 className={`w-10 h-10 ${audio.enabled ? 'text-green-500' : 'text-gray-300'}`} />
          </div>
        </div>

        <div className="bg-white rounded-xl shadow-sm p-5 border border-gray-100">
          <div className="flex items-center justify-between">
            <div>
              <p className="text-sm text-gray-500">雷达 UDP 服务</p>
              <p className="text-2xl font-bold text-gray-900 mt-1">{radar.running ? '运行中' : '未运行'}</p>
              <p className="text-xs text-gray-500 mt-1">UDP 9988，仅采集时开启</p>
            </div>
            <Wifi className={`w-10 h-10 ${radar.running ? 'text-green-500' : 'text-gray-300'}`} />
          </div>
        </div>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-4">
        {overview.map((item) => (
          <div key={item.label} className="bg-white rounded-xl shadow-sm p-5 border border-gray-100">
            <div className="flex items-start justify-between">
              <div className="min-w-0">
                <p className="text-sm text-gray-500">{item.label}</p>
                <p className="text-lg font-bold text-gray-900 mt-1 truncate">{item.value}</p>
                <p className="text-xs text-gray-500 mt-1 truncate">{item.hint}</p>
              </div>
              <item.icon className="w-8 h-8 text-blue-500 flex-shrink-0" />
            </div>
          </div>
        ))}
      </div>

      <div className="bg-white rounded-xl shadow-sm border border-gray-100 p-6">
        <div className="flex items-center justify-between mb-4">
          <h3 className="font-semibold text-gray-900">板端链路状态</h3>
          <span className="text-xs text-gray-500">心跳超时阈值 {devices.stale_after_seconds || 120} 秒</span>
        </div>
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          {[
            { title: 'E84 音频板', device: audioDevice, lastDataLabel: '最近音频' },
            { title: '雷达板', device: radarDevice, lastDataLabel: '最近雷达帧' },
          ].map((item) => (
            <div key={item.title} className="border border-gray-100 rounded-lg p-4">
              <div className="flex items-center justify-between">
                <div>
                  <p className="text-sm font-medium text-gray-900">{item.title}</p>
                  <p className="text-xs text-gray-500">{item.device.node_id || '-'}</p>
                </div>
                <span className={`text-xs px-2 py-1 rounded-full border ${deviceStateClass(item.device.state)}`}>
                  {item.device.state_label || '未配置/未上线'}
                </span>
              </div>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-2 mt-4 text-sm text-gray-600">
                <p>最近心跳：{formatTime(item.device.last_seen_at)}</p>
                <p>{item.lastDataLabel}：{formatTime(item.device.last_data_at)}</p>
                <p>来源地址：{item.device.last_source_ip || '-'}</p>
                <p>RSSI：{item.device.wifi_rssi ?? '-'}</p>
                <p>活动间隔：{item.device.age_seconds === null || item.device.age_seconds === undefined ? '-' : `${item.device.age_seconds} 秒前`}</p>
                <p>最后错误：{item.device.last_error || '-'}</p>
              </div>
            </div>
          ))}
        </div>
      </div>

      <div className="bg-white rounded-xl shadow-sm border border-gray-100 p-6">
        <h3 className="font-semibold text-gray-900 mb-4">开始一次采集</h3>
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
          <select
            value={selectedSession}
            onChange={(event) => setSelectedSession(event.target.value)}
            disabled={isCapturing}
            className="lg:col-span-2 px-4 py-2 border border-gray-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500 disabled:bg-gray-50 disabled:text-gray-500"
          >
            <option value="">选择采集批次</option>
            {sessions.map((session) => (
              <option key={session.session_id} value={session.session_id}>
                {session.title || session.session_id}（{session.status}）
              </option>
            ))}
          </select>
          <button
            onClick={handleToggleCapture}
            className={`flex items-center justify-center space-x-2 px-4 py-2 text-white font-medium rounded-lg ${isCapturing ? 'bg-gray-700 hover:bg-gray-800' : 'bg-blue-500 hover:bg-blue-600'}`}
          >
            {isCapturing ? <Square className="w-4 h-4" /> : <Play className="w-4 h-4" />}
            <span>{isCapturing ? '停止采集' : '开始采集'}</span>
          </button>
        </div>
        <div className="grid grid-cols-1 md:grid-cols-3 gap-4 mt-4 text-sm text-gray-600">
          <p>雷达帧数：{radar.frames ?? 0}</p>
          <p>CRC 错误：{radar.crc_errors ?? 0}</p>
          <p>解析错误：{radar.parse_errors ?? 0}</p>
        </div>
        {audio.last_error && <p className="text-sm text-yellow-700 mt-3">音频服务提示：{audio.last_error}</p>}
        {radar.last_error && <p className="text-sm text-yellow-700 mt-2">雷达服务提示：{radar.last_error}</p>}
      </div>
    </div>
  )
}

export default Dashboard
