import { useEffect, useMemo, useState } from 'react'
import { Line } from 'react-chartjs-2'
import {
  Chart as ChartJS,
  CategoryScale,
  LinearScale,
  PointElement,
  LineElement,
  Tooltip,
  Legend,
  Filler,
} from 'chart.js'
import { ArrowLeft, Database, FileAudio, HeartPulse, RadioTower, RefreshCw } from 'lucide-react'
import { api } from '../api'
import { chartOptions, makeLineChartData } from '../chartTheme'

ChartJS.register(CategoryScale, LinearScale, PointElement, LineElement, Tooltip, Legend, Filler)

function displayValue(value, suffix = '') {
  if (value === null || value === undefined || value === '') return '-'
  return `${value}${suffix}`
}

function formatBytes(value) {
  const bytes = Number(value || 0)
  if (!bytes) return '-'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`
}

function formatDurationMs(value) {
  const duration = Number(value || 0)
  if (!duration) return '-'
  return `${(duration / 1000).toFixed(2)} 秒`
}

function formatDurationSeconds(value) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return '-'
  return `${Number(value).toFixed(2)} 秒`
}

function formatPercent(value) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return '-'
  return `${(Number(value) * 100).toFixed(2)}%`
}

function formatTime(value) {
  if (!value) return '-'
  const date = new Date(Number(value))
  if (Number.isNaN(date.getTime())) return '-'
  return date.toLocaleString()
}

function statusClass(status) {
  if (status === 'ready' || status === true) return 'bg-green-50 text-green-700 border-green-100'
  if (status === 'missing' || status === false) return 'bg-gray-50 text-gray-600 border-gray-100'
  if (status === 'invalid') return 'bg-red-50 text-red-700 border-red-100'
  return 'bg-yellow-50 text-yellow-700 border-yellow-100'
}

function statusLabel(status) {
  if (status === true || status === 'ready') return '已就绪'
  if (status === false || status === 'missing') return '缺失'
  if (status === 'pending') return '待导入'
  if (status === 'invalid') return '无法解析'
  return status || '未知'
}

function StatusBadge({ status }) {
  return (
    <span className={`inline-flex max-w-full items-center truncate whitespace-nowrap px-2.5 py-1 rounded-full border text-xs font-medium leading-none ${statusClass(status)}`}>
      {statusLabel(status)}
    </span>
  )
}

function InfoCard({ title, value, hint, icon }) {
  const Icon = icon
  return (
    <div className="bg-white rounded-xl shadow-sm p-5 border border-gray-100">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="text-sm text-gray-500">{title}</p>
          <p className="metric-value text-xl font-bold text-gray-900 mt-1 truncate">{value}</p>
          {hint && <p className="text-xs text-gray-500 mt-1 truncate">{hint}</p>}
        </div>
        <div className="w-10 h-10 bg-blue-50 rounded-lg flex items-center justify-center flex-shrink-0">
          <Icon className="w-5 h-5 text-blue-600" />
        </div>
      </div>
    </div>
  )
}

function EmptyChart({ text }) {
  return (
    <div className="h-64 flex items-center justify-center text-sm text-gray-500 bg-gray-50 rounded-lg border border-gray-100">
      {text}
    </div>
  )
}

function JsonBlock({ title, payload }) {
  if (!payload) return null
  return (
    <details className="bg-white rounded-xl shadow-sm border border-gray-100">
      <summary className="cursor-pointer px-6 py-4 font-semibold text-gray-900">{title}</summary>
      <pre className="mx-6 mb-6 max-h-96 overflow-auto rounded-lg bg-gray-950 p-4 text-xs text-gray-100 whitespace-pre-wrap break-words">
        {JSON.stringify(payload, null, 2)}
      </pre>
    </details>
  )
}

function EventDetail({ sessionId, eventId, onBack }) {
  const [detail, setDetail] = useState(null)
  const [visualization, setVisualization] = useState(null)
  const [loading, setLoading] = useState(false)
  const [message, setMessage] = useState('')

  const load = async () => {
    if (!sessionId || !eventId) return
    setLoading(true)
    try {
      const [detailPayload, visualizationPayload] = await Promise.all([
        api.eventDetail(sessionId, eventId),
        api.eventVisualization(sessionId, eventId, 1200),
      ])
      setDetail(detailPayload)
      setVisualization(visualizationPayload)
      setMessage('')
    } catch (error) {
      setMessage(`无法读取事件详情：${error.message}`)
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    load()
    // 详情页仅在切换事件时加载，避免反复读取大文件摘要。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sessionId, eventId])

  const audioChart = useMemo(() => {
    const points = visualization?.audio?.points || []
    if (!points.length) return null
    const labels = points.map((point) => Number(point.time_s || 0).toFixed(2))
    return makeLineChartData(labels, [
      { label: '上包络', data: points.map((point) => point.max), borderColor: '#007aff', backgroundColor: 'rgba(0, 122, 255, 0.14)' },
      { label: '下包络', data: points.map((point) => point.min), borderColor: '#5ac8fa', backgroundColor: 'rgba(90, 200, 250, 0.16)' },
      { label: 'RMS', data: points.map((point) => point.rms), borderColor: '#34c759', backgroundColor: 'rgba(52, 199, 89, 0.16)' },
    ])
  }, [visualization])

  const radarChart = useMemo(() => {
    const series = visualization?.radar?.series || {}
    const times = series.time_s || []
    if (!times.length) return null
    const labels = times.map((value) => Number(value || 0).toFixed(2))
    return makeLineChartData(labels, [
      { label: '帧均值', data: series.frame_mean || [], borderColor: '#007aff', backgroundColor: 'rgba(0, 122, 255, 0.14)' },
      { label: '帧标准差', data: series.frame_std || [], borderColor: '#ff9500', backgroundColor: 'rgba(255, 149, 0, 0.16)' },
      { label: '相邻帧差 RMS', data: series.diff_rms || [], borderColor: '#af52de', backgroundColor: 'rgba(175, 82, 222, 0.16)' },
    ])
  }, [visualization])

  const heartRateChart = useMemo(() => {
    const points = visualization?.heart_rate?.points || []
    const heartPoints = points.filter((point) => point.heart_rate_bpm !== null && point.heart_rate_bpm !== undefined)
    if (!heartPoints.length) return null
    const labels = heartPoints.map((point) => Number(point.time || 0).toFixed(2))
    return makeLineChartData(labels, [
      { label: '心率 bpm', data: heartPoints.map((point) => point.heart_rate_bpm), borderColor: '#ff3b30', backgroundColor: 'rgba(255, 59, 48, 0.16)' },
    ])
  }, [visualization])

  const rrChart = useMemo(() => {
    const points = visualization?.heart_rate?.points || []
    const rrPoints = points.filter((point) => point.rr_ms !== null && point.rr_ms !== undefined)
    if (!rrPoints.length) return null
    const labels = rrPoints.map((point) => Number(point.time || 0).toFixed(2))
    return makeLineChartData(labels, [
      { label: 'RR 间期 ms', data: rrPoints.map((point) => point.rr_ms), borderColor: '#af52de', backgroundColor: 'rgba(175, 82, 222, 0.16)' },
    ])
  }, [visualization])

  const radarReport = visualization?.radar?.report || {}
  const radarQuality = radarReport.quality || {}
  const radarStats = radarReport.radar || {}
  const audio = visualization?.audio || {}
  const heartRate = visualization?.heart_rate || {}
  const audioUrl = detail?.files?.audio_wav ? api.eventAudioUrl(sessionId, eventId) : ''
  const fileRows = [
    { label: 'audio.wav', info: detail?.files?.audio_wav_info },
    { label: 'audio_meta.json', info: detail?.files?.audio_meta_info },
    { label: 'radar_frames.bin', info: detail?.files?.radar_bin_info },
    { label: 'radar_frames.npy', info: detail?.files?.radar_npy_info },
    { label: 'meta.json', info: detail?.files?.radar_meta_info },
    { label: 'alignment.json', info: detail?.files?.alignment_info },
  ]

  if (loading && !detail) {
    return <div className="h-96 flex items-center justify-center text-sm text-gray-500">正在读取事件详情...</div>
  }

  return (
    <div className="page-shell">
      <div className="page-header">
        <div className="min-w-0">
          <button onClick={onBack} className="inline-flex items-center space-x-2 text-sm text-gray-600 hover:text-gray-900 mb-3">
            <ArrowLeft className="w-4 h-4" />
            <span>返回事件列表</span>
          </button>
          <h2 className="page-title break-all">{eventId}</h2>
          <p className="page-subtitle">采集批次：{sessionId}</p>
        </div>
        <button onClick={load} className="ui-button flex-shrink-0">
          <RefreshCw className="w-4 h-4" />
          <span>刷新详情</span>
        </button>
      </div>

      {message && <div className="p-4 bg-yellow-50 text-yellow-800 rounded-lg border border-yellow-100 text-sm">{message}</div>}

      {detail && (
        <>
          <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-4">
            <InfoCard title="事件时间" value={formatTime(detail.received_at_unix_ms)} hint={formatDurationMs(detail.duration_ms)} icon={Database} />
            <InfoCard title="音频大小" value={formatBytes(detail.audio_bytes)} hint={`峰值 ${displayValue(audio.peak)}`} icon={FileAudio} />
            <InfoCard title="雷达帧数" value={displayValue(radarStats.parsed_frame_count ?? detail.radar_frame_count)} hint={radarQuality.grade || '待裁窗'} icon={RadioTower} />
            <InfoCard title="心率数据" value={statusLabel(heartRate.status || detail.heart_rate?.status)} hint={`${heartRate.point_count || 0} 个点`} icon={HeartPulse} />
          </div>

          <div className="grid grid-cols-1 2xl:grid-cols-[minmax(0,1fr)_360px] gap-6">
            <div className="space-y-6">
              <section className="bg-white rounded-xl shadow-sm border border-gray-100 p-6">
                <div className="flex items-center justify-between mb-4">
                  <div>
                    <h3 className="text-base font-semibold tracking-normal text-gray-950">音频播放与波形</h3>
                    <p className="mt-1 text-sm font-medium text-gray-600">完整音频来自后端 audio.wav 文件流，波形为降采样数据。</p>
                  </div>
                  <StatusBadge status={audio.status || detail.files?.audio_wav} />
                </div>
                {audioUrl ? (
                  <audio controls className="w-full mb-5" src={audioUrl}>
                    当前浏览器不支持音频播放。
                  </audio>
                ) : (
                  <div className="mb-5 p-4 bg-gray-50 text-sm text-gray-500 rounded-lg">当前事件没有 audio.wav。</div>
                )}
                <div className="chart-box h-72">
                  {audioChart ? <Line data={audioChart} options={chartOptions} /> : <EmptyChart text={audio.reason || '暂无音频波形'} />}
                </div>
                <div className="grid grid-cols-2 md:grid-cols-4 gap-3 mt-5 text-sm text-gray-600">
                  <p>采样率：{displayValue(audio.sample_rate_hz, ' Hz')}</p>
                  <p>声道：{displayValue(audio.channels)}</p>
                  <p>时长：{formatDurationSeconds(audio.duration_s)}</p>
                  <p>样本数：{displayValue(audio.sample_count)}</p>
                </div>
              </section>

              <section className="bg-white rounded-xl shadow-sm border border-gray-100 p-6">
                <div className="flex items-center justify-between mb-4">
                  <div>
                    <h3 className="text-base font-semibold tracking-normal text-gray-950">雷达数据曲线</h3>
                    <p className="mt-1 text-sm font-medium text-gray-600">复用后端雷达诊断结果，展示帧均值、标准差和相邻帧差。</p>
                  </div>
                  <StatusBadge status={visualization?.radar?.status} />
                </div>
                <div className="chart-box h-72">
                  {radarChart ? <Line data={radarChart} options={chartOptions} /> : <EmptyChart text={visualization?.radar?.reason || '暂无雷达曲线'} />}
                </div>
                <div className="grid grid-cols-2 md:grid-cols-4 gap-3 mt-5 text-sm text-gray-600">
                  <p>质量：{displayValue(radarQuality.grade)}</p>
                  <p>时间跨度：{formatDurationSeconds(radarStats.time_span_s)}</p>
                  <p>丢包率：{formatPercent(radarStats.loss_ratio)}</p>
                  <p>体动：{displayValue(radarReport.motion?.level)}</p>
                </div>
              </section>

              <section className="bg-white rounded-xl shadow-sm border border-gray-100 p-6">
                <div className="flex items-center justify-between mb-4">
                  <div>
                    <h3 className="text-base font-semibold tracking-normal text-gray-950">心率与 RR 间期</h3>
                    <p className="mt-1 text-sm font-medium text-gray-600">读取事件 heart_rate 目录下的 CSV/JSON 文件。</p>
                  </div>
                  <StatusBadge status={heartRate.status || detail.heart_rate?.status} />
                </div>
                <div className="grid grid-cols-1 xl:grid-cols-2 gap-5">
                  <div className="chart-box h-64">
                    {heartRateChart ? <Line data={heartRateChart} options={chartOptions} /> : <EmptyChart text={heartRate.reason || '暂无心率曲线'} />}
                  </div>
                  <div className="chart-box h-64">
                    {rrChart ? <Line data={rrChart} options={chartOptions} /> : <EmptyChart text="暂无 RR 间期曲线" />}
                  </div>
                </div>
              </section>
            </div>

            <aside className="space-y-6">
              <section className="bg-white rounded-xl shadow-sm border border-gray-100 p-6">
                <h3 className="font-semibold text-gray-900 mb-4">文件状态</h3>
                <div className="space-y-3">
                  {fileRows.map((row) => (
                    <div key={row.label} className="flex items-center justify-between gap-3 text-sm">
                      <span className="text-gray-600">{row.label}</span>
                      <div className="flex items-center gap-2">
                        <span className="text-xs text-gray-500">{formatBytes(row.info?.size_bytes)}</span>
                        <StatusBadge status={row.info?.exists} />
                      </div>
                    </div>
                  ))}
                </div>
              </section>

              <section className="bg-white rounded-xl shadow-sm border border-gray-100 p-6">
                <h3 className="font-semibold text-gray-900 mb-4">事件参数</h3>
                <div className="space-y-2 text-sm text-gray-600">
                  <p>最大分贝：{displayValue(detail.max_db)}</p>
                  <p>板端置信度：{displayValue(detail.confidence)}</p>
                  <p>音频时长：{formatDurationMs(detail.duration_ms)}</p>
                  <p>对齐状态：{detail.files?.alignment ? '已生成' : '未生成'}</p>
                  <p>存储目录：</p>
                  <p className="break-all text-xs text-gray-500">{detail.path}</p>
                </div>
              </section>

              <section className="bg-white rounded-xl shadow-sm border border-gray-100 p-6">
                <h3 className="font-semibold text-gray-900 mb-4">心率文件</h3>
                {detail.files?.heart_rate_files?.length ? (
                  <div className="space-y-2 text-sm text-gray-600">
                    {detail.files.heart_rate_files.map((file) => (
                      <p key={file.name} className="flex items-center justify-between gap-3">
                        <span className="truncate">{file.name}</span>
                        <span className="text-xs text-gray-500">{formatBytes(file.size_bytes)}</span>
                      </p>
                    ))}
                  </div>
                ) : (
                  <p className="text-sm text-gray-500">当前事件的 heart_rate 目录中还没有可解析文件。</p>
                )}
              </section>
            </aside>
          </div>

          <JsonBlock title="audio_meta.json" payload={detail.metadata?.audio_meta} />
          <JsonBlock title="meta.json" payload={detail.metadata?.radar_meta} />
          <JsonBlock title="alignment.json" payload={detail.metadata?.alignment} />
        </>
      )}
    </div>
  )
}

export default EventDetail
