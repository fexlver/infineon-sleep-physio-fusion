import { useEffect, useMemo, useState } from 'react'
import { Activity, Cpu, Database, RefreshCw, Router, Server, Wifi } from 'lucide-react'
import { api } from '../api'
import MagicRings from './MagicRings'

const BOARD_DEFINITIONS = [
  {
    node_id: 'node_audio_e84',
    name: 'PSoC Edge E84 音频板',
    typeLabel: '音频 HTTP',
    icon: Cpu,
    accent: 'text-blue-500',
    summary: '心跳 /api/devices/heartbeat，音频 /audio/events',
  },
  {
    node_id: 'node_radar_001',
    name: 'PSoC 6 雷达板',
    typeLabel: '雷达 UDP',
    icon: Wifi,
    accent: 'text-green-500',
    summary: 'UDP 9988 心跳与雷达帧',
  },
]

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

function browserBackendCandidate() {
  if (typeof window === 'undefined') return {}
  const host = window.location.hostname
  if (!host || host === 'localhost' || host === '127.0.0.1' || host === '::1') return {}
  const port = window.location.port ? Number(window.location.port) : (window.location.protocol === 'https:' ? 443 : 80)
  return { host, port }
}

function resolveBackend(profile) {
  const backend = profile?.backend || {}
  const browser = browserBackendCandidate()
  const hasPublicHost = Boolean(backend.public_host || browser.host)
  return {
    ...backend,
    recommended_host: backend.public_host || browser.host || backend.recommended_host || backend.request_host || '',
    backend_port: hasPublicHost ? (backend.public_host ? backend.backend_port || 80 : browser.port || 80) : backend.backend_port || 8080,
    browser_host: browser.host || '',
    browser_port: browser.port || null,
  }
}

function normalizeDeviceStatus(payload) {
  const items = payload?.devices || []
  return Object.fromEntries(items.map((item) => [item.node_id, item]))
}

function summarizeLinkResult(result) {
  if (!result) return '尚未测试'
  if (result.ok && result.warning === 'setup_endpoint_unreachable') return '运行链路通过'
  if (result.ok) return '链路测试通过'
  const failedStep = (result.steps || []).find((step) => !step.ok)
  const reason = result.diagnostic?.reason || failedStep?.error || failedStep?.name || '未收到板端心跳'
  return `链路测试失败：${reason}`
}

function SettingsPage() {
  const [profile, setProfile] = useState(null)
  const [devices, setDevices] = useState([])
  const [deviceStatus, setDeviceStatus] = useState({ devices: [] })
  const [messages, setMessages] = useState({})
  const [linkResults, setLinkResults] = useState({})
  const [busyKey, setBusyKey] = useState('')
  const [pageMessage, setPageMessage] = useState('')

  const statusByNode = useMemo(() => normalizeDeviceStatus(deviceStatus), [deviceStatus])

  const load = async () => {
    try {
      const [deviceList, statusPayload, profilePayload] = await Promise.all([
        api.devices(),
        api.deviceStatus(),
        api.networkProfile(),
      ])
      setDevices(deviceList)
      setDeviceStatus(statusPayload)
      setProfile(profilePayload)
      setPageMessage('')
    } catch (error) {
      setPageMessage(`设备信息接口不可用：${error.message}`)
    }
  }

  useEffect(() => {
    load()
  }, [])

  const setBoardMessage = (nodeId, message) => {
    setMessages((current) => ({ ...current, [nodeId]: message }))
  }

  const withBusy = async (key, fn) => {
    setBusyKey(key)
    try {
      await fn()
    } finally {
      setBusyKey('')
    }
  }

  const runLinkTest = async (nodeId) => {
    await withBusy(`${nodeId}:link`, async () => {
      try {
        setBoardMessage(nodeId, '正在等待后端接收板端运行心跳')
        const result = await api.linkTestDevice(nodeId, {
          setup_url: 'http://192.168.4.1',
          wait_seconds: 8,
          trigger_setup: false,
        })
        setLinkResults((current) => ({ ...current, [nodeId]: result }))
        setBoardMessage(nodeId, summarizeLinkResult(result))
        await load()
      } catch (error) {
        setLinkResults((current) => ({ ...current, [nodeId]: { ok: false, error: error.message } }))
        setBoardMessage(nodeId, `链路测试失败：${error.message}`)
      }
    })
  }

  const backend = resolveBackend(profile)
  const interfaces = profile?.interfaces || []
  const knownDevices = devices.length ? devices : BOARD_DEFINITIONS

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-xl font-bold text-gray-900">系统设置</h2>
          <p className="text-sm text-gray-500">两块板链路测试和运行状态。</p>
        </div>
        <button onClick={load} className="flex items-center space-x-2 px-4 py-2 bg-gray-100 hover:bg-gray-200 text-gray-700 font-medium rounded-lg">
          <RefreshCw className="w-4 h-4" />
          <span>刷新</span>
        </button>
      </div>

      {pageMessage && <div className="p-4 bg-yellow-50 text-yellow-800 rounded-lg border border-yellow-100 text-sm">{pageMessage}</div>}

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        <div className="bg-white rounded-xl shadow-sm border border-gray-100 p-6">
          <div className="flex items-center space-x-3 mb-4">
            <Server className="w-6 h-6 text-blue-500" />
            <h3 className="font-semibold text-gray-900">后端地址</h3>
          </div>
          <div className="space-y-3 text-sm text-gray-600">
            <p>推荐地址：{backend.recommended_host || '-'}</p>
            <p>HTTP：{backend.backend_port || 8080}</p>
            <p>音频服务：{backend.audio_service_port || 8081}（内部）</p>
            <p>雷达 UDP：{backend.radar_udp_port || 9988}</p>
          </div>
        </div>

        <div className="bg-white rounded-xl shadow-sm border border-gray-100 p-6">
          <div className="flex items-center space-x-3 mb-4">
            <Router className="w-6 h-6 text-green-500" />
            <h3 className="font-semibold text-gray-900">网络接口</h3>
          </div>
          <div className="space-y-2 text-sm text-gray-600">
            {interfaces.length ? interfaces.map((item) => (
              <p key={item.ip}>{item.ip}{item.ip === backend.recommended_host ? '（推荐）' : item.recommended ? '（服务器内网）' : ''}</p>
            )) : <p>未发现可用本机地址</p>}
          </div>
        </div>

        <div className="bg-white rounded-xl shadow-sm border border-gray-100 p-6">
          <div className="flex items-center space-x-3 mb-4">
            <Database className="w-6 h-6 text-orange-500" />
            <h3 className="font-semibold text-gray-900">服务状态</h3>
          </div>
          <div className="space-y-3 text-sm text-gray-600">
            <p>雷达接收：{profile?.runtime?.radar_receiver_running ? '运行中' : '未运行'}</p>
            <p>活动设备：{knownDevices.length}</p>
            <p>心跳超时：{deviceStatus.stale_after_seconds || 120} 秒</p>
          </div>
        </div>
      </div>

      <div className="grid grid-cols-1 2xl:grid-cols-2 gap-6">
        {BOARD_DEFINITIONS.map((board) => {
          const Icon = board.icon
          const status = statusByNode[board.node_id] || {}
          const linkResult = linkResults[board.node_id]
          const message = messages[board.node_id]
          return (
            <div key={board.node_id} className="bg-white rounded-xl shadow-sm border border-gray-100">
              <div className="px-6 py-4 border-b border-gray-100 flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
                <div className="flex items-center space-x-3">
                  <Icon className={`w-6 h-6 ${board.accent}`} />
                  <div>
                    <h3 className="font-semibold text-gray-900">{board.name}</h3>
                    <p className="text-xs text-gray-500">{board.node_id} · {board.typeLabel} · {board.summary}</p>
                  </div>
                </div>
                <span className={`text-xs px-2 py-1 rounded-full border self-start lg:self-auto ${deviceStateClass(status.state)}`}>
                  {status.state_label || '未配置/未上线'}
                </span>
              </div>

              <div className="px-6 py-4 grid grid-cols-1 md:grid-cols-2 gap-4 text-sm text-gray-600">
                <p>最近心跳：{formatTime(status.last_seen_at)}</p>
                <p>最近数据：{formatTime(status.last_data_at)}</p>
                <p>来源地址：{status.last_source_ip || '-'}</p>
                <p>RSSI：{status.wifi_rssi ?? '-'}</p>
                <p>目标地址：{status.target_host || '-'}</p>
                <p>目标端口：{status.target_port ?? '-'}</p>
                <p className="md:col-span-2">最后错误：{status.last_error || '-'}</p>
              </div>

              {message && <div className="mx-6 mb-4 p-3 bg-yellow-50 text-yellow-800 rounded-lg border border-yellow-100 text-sm">{message}</div>}

              <div className="px-6 pb-6">
                <h4 className="font-medium text-gray-900 mb-3">链路测试</h4>
                <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
                  <button
                    onClick={() => runLinkTest(board.node_id)}
                    disabled={Boolean(busyKey)}
                    className="flex items-center justify-center space-x-2 px-4 py-2 bg-green-500 hover:bg-green-600 disabled:bg-green-200 text-white font-medium rounded-lg sm:w-40"
                  >
                    <Activity className="w-4 h-4" />
                    <span>{busyKey === `${board.node_id}:link` ? '等待心跳' : '运行链路'}</span>
                  </button>
                  <p className="text-sm text-gray-600">运行链路：{summarizeLinkResult(linkResult)}</p>
                </div>
              </div>
            </div>
          )
        })}
      </div>

      <div className="relative flex h-[300px] items-center justify-center overflow-hidden rounded-xl border border-gray-100 bg-white shadow-sm sm:h-[360px]">
        <div className="h-[250px] w-full max-w-[920px] px-4 sm:h-[300px] sm:px-6">
          <MagicRings
            color="#8ABCEF"
            colorTwo="#E8EFF6"
            ringCount={6}
            speed={0.75}
            attenuation={10}
            lineThickness={1.75}
            baseRadius={0.3}
            radiusStep={0.086}
            scaleRate={0.11}
            opacity={0.88}
            blur={0}
            noiseAmount={0.018}
            rotation={0}
            ringGap={1.48}
            fadeIn={0.7}
            fadeOut={0.62}
            followMouse={false}
            mouseInfluence={0.2}
            hoverScale={1.06}
            parallax={0.035}
            clickBurst={false}
          />
        </div>
      </div>
    </div>
  )
}

export default SettingsPage
