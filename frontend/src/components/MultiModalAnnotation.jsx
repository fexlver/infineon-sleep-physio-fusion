import { createElement, useDeferredValue, useEffect, useMemo, useRef, useState } from 'react'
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
import {
  CheckCircle2,
  Database,
  Download,
  FileAudio,
  HeartPulse,
  Play,
  RadioTower,
  RefreshCw,
  Save,
  Search,
  Tags,
  Trash2,
} from 'lucide-react'
import WaveSurfer from 'wavesurfer.js'
import HoverPlugin from 'wavesurfer.js/plugins/hover'
import RegionsPlugin from 'wavesurfer.js/plugins/regions'
import TimelinePlugin from 'wavesurfer.js/plugins/timeline'
import { api } from '../api'
import { compactChartOptions, makeLineChartData } from '../chartTheme'

ChartJS.register(CategoryScale, LinearScale, PointElement, LineElement, Tooltip, Legend, Filler)

const QUEUE_PAGE_SIZE = 40
const MIN_AUDIO_SEGMENT_SECONDS = 0.05
const ANNOTATION_PANEL_HEIGHT_CLASS = '2xl:h-[calc(100vh-260px)] 2xl:min-h-[680px]'
const REGION_COLOR = 'rgba(34, 197, 94, 0.28)'
const REGION_ACTIVE_COLOR = 'rgba(34, 197, 94, 0.42)'

const queueFilters = [
  { value: 'all', label: '全部事件', countKey: 'total', style: 'bg-gray-50 text-gray-700 border-gray-200', active: 'bg-gray-900 text-white border-gray-900' },
  { value: 'review', label: '人工复核', countKey: 'review', style: 'bg-yellow-50 text-yellow-700 border-yellow-200', active: 'bg-yellow-500 text-white border-yellow-500' },
  { value: 'reject', label: '建议丢弃', countKey: 'reject', style: 'bg-red-50 text-red-700 border-red-200', active: 'bg-red-600 text-white border-red-600' },
  { value: 'invalid', label: '无效数据', countKey: 'invalid', style: 'bg-gray-100 text-gray-600 border-gray-200', active: 'bg-gray-600 text-white border-gray-600' },
  { value: 'pending', label: '待清洗', countKey: 'pending', style: 'bg-blue-50 text-blue-700 border-blue-200', active: 'bg-blue-600 text-white border-blue-600' },
  { value: 'unlabeled', label: '未标注', countKey: 'unlabeled', style: 'bg-white text-gray-600 border-gray-200', active: 'bg-blue-600 text-white border-blue-600' },
  { value: 'labeled', label: '已标注', countKey: 'labeled', style: 'bg-white text-gray-600 border-gray-200', active: 'bg-blue-600 text-white border-blue-600' },
  { value: 'high_quality', label: '高质量样本', countKey: 'high_quality', style: 'bg-white text-gray-600 border-gray-200', active: 'bg-emerald-600 text-white border-emerald-600' },
  { value: 'radar_missing', label: '雷达缺失', countKey: 'radar_missing', style: 'bg-white text-gray-600 border-gray-200', active: 'bg-cyan-600 text-white border-cyan-600' },
  { value: 'heart_rate_missing', label: '心率缺失', countKey: 'heart_rate_missing', style: 'bg-white text-gray-600 border-gray-200', active: 'bg-rose-600 text-white border-rose-600' },
]

const suggestionLabels = {
  keep: '模型检出鼾声',
  review: '人工复核',
  reject: '建议丢弃',
  invalid: '无效数据',
  pending: '待清洗',
}

const suggestionStyles = {
  keep: 'bg-green-50 text-green-700 border-green-200',
  review: 'bg-yellow-50 text-yellow-700 border-yellow-200',
  reject: 'bg-red-50 text-red-700 border-red-200',
  invalid: 'bg-gray-100 text-gray-600 border-gray-200',
  pending: 'bg-blue-50 text-blue-700 border-blue-200',
}

const suggestionBorderStyles = {
  keep: 'border-l-green-400',
  review: 'border-l-yellow-400',
  reject: 'border-l-red-400',
  invalid: 'border-l-gray-300',
  pending: 'border-l-blue-300',
}

const eventLabelStyles = {
  snore: 'bg-green-50 text-green-700 border-green-200',
  non_snore: 'bg-gray-50 text-gray-700 border-gray-200',
  uncertain: 'bg-yellow-50 text-yellow-700 border-yellow-200',
  invalid: 'bg-red-50 text-red-700 border-red-200',
}

const fusionStyles = {
  high_quality: 'bg-emerald-50 text-emerald-700 border-emerald-200',
  audio_only: 'bg-blue-50 text-blue-700 border-blue-200',
  needs_review: 'bg-yellow-50 text-yellow-700 border-yellow-200',
  reject: 'bg-red-50 text-red-700 border-red-200',
  unlabeled: 'bg-gray-50 text-gray-600 border-gray-200',
}

function formatScore(value) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return '-'
  return Number(value).toFixed(3)
}

function formatSeconds(value) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return '0.000'
  return Number(value).toFixed(3)
}

function normalizeAudioSegments(segments = []) {
  return [...segments]
    .map((segment) => ({
      start_s: Number(segment.start_s || 0),
      end_s: Number(segment.end_s || 0),
      label: segment.label || 'snore',
    }))
    .filter((segment) => segment.end_s > segment.start_s)
    .sort((left, right) => left.start_s - right.start_s || left.end_s - right.end_s)
    .map((segment) => ({
      start_s: Number(segment.start_s.toFixed(3)),
      end_s: Number(segment.end_s.toFixed(3)),
      label: segment.label,
    }))
}

function optionLabel(schema, field, value) {
  const option = schema?.fields?.[field]?.find((item) => item.value === value)
  return option?.label || value || '-'
}

function filterCount(summary, filterItem) {
  if (!filterItem.countKey) return null
  const value = summary?.[filterItem.countKey]
  return Number.isFinite(Number(value)) ? Number(value) : 0
}

function StatusBadge({ text, className = 'bg-gray-50 text-gray-600 border-gray-200' }) {
  return (
    <span className={`inline-flex max-w-full items-center truncate whitespace-nowrap rounded-full border px-2.5 py-1 text-xs font-medium leading-none ${className}`}>
      {text}
    </span>
  )
}

function EmptyPanel({ text }) {
  return (
    <div className="flex h-56 items-center justify-center rounded-lg border border-gray-100 bg-gray-50 text-sm text-gray-500">
      {text}
    </div>
  )
}

function SectionHeader({ icon, title, status }) {
  return (
    <div className="mb-3 flex items-center justify-between gap-3">
      <div className="flex min-w-0 items-center gap-2">
        {createElement(icon, { className: 'h-5 w-5 shrink-0 text-blue-600' })}
        <h3 className="truncate text-base font-semibold tracking-normal text-gray-950">{title}</h3>
      </div>
      {status}
    </div>
  )
}

function AudioSegmentEditor({ audioUrl, segments = [], onSegmentsChange, onRegisterSegmentPlayer }) {
  const containerRef = useRef(null)
  const timelineRef = useRef(null)
  const wavesurferRef = useRef(null)
  const regionsRef = useRef(null)
  const applyingRegionsRef = useRef(false)
  const renderedSegmentsRef = useRef('')
  const [ready, setReady] = useState(false)
  const [duration, setDuration] = useState(0)
  const [zoom, setZoom] = useState(100)
  const [error, setError] = useState('')
  const segmentsKey = useMemo(() => JSON.stringify(normalizeAudioSegments(segments)), [segments])

  useEffect(() => {
    if (!audioUrl || !containerRef.current) return undefined
    setReady(false)
    setError('')

    const regions = RegionsPlugin.create()
    regionsRef.current = regions
    const timeline = TimelinePlugin.create({
      container: timelineRef.current,
      height: 24,
      style: { color: '#64748b', fontSize: '11px' },
    })
    const hover = HoverPlugin.create({
      lineColor: '#111827',
      lineWidth: 1,
      labelBackground: '#111827',
      labelColor: '#ffffff',
      labelSize: 11,
    })

    const wavesurfer = WaveSurfer.create({
      container: containerRef.current,
      url: audioUrl,
      height: 128,
      minPxPerSec: zoom,
      fillParent: false,
      normalize: true,
      autoScroll: true,
      autoCenter: true,
      dragToSeek: true,
      cursorColor: '#111827',
      cursorWidth: 2,
      waveColor: '#c7d2fe',
      progressColor: '#2563eb',
      barWidth: 2,
      barGap: 1,
      barRadius: 2,
      plugins: [regions, timeline, hover],
    })
    wavesurferRef.current = wavesurfer

    const syncSegmentsFromRegions = () => {
      if (applyingRegionsRef.current) return
      const next = normalizeAudioSegments(
        regions.getRegions().map((region) => ({
          start_s: region.start,
          end_s: region.end,
          label: 'snore',
        })),
      )
      renderedSegmentsRef.current = JSON.stringify(next)
      onSegmentsChange(next)
    }

    const stopDragSelection = regions.enableDragSelection(
      {
        color: REGION_COLOR,
        content: '呼噜',
        drag: true,
        resize: true,
        minLength: MIN_AUDIO_SEGMENT_SECONDS,
      },
      4,
    )

    const subscriptions = [
      wavesurfer.on('ready', (audioDuration) => {
        setDuration(audioDuration)
        setReady(true)
      }),
      wavesurfer.on('error', (nextError) => {
        setError(nextError?.message || '音频波形加载失败')
      }),
      regions.on('region-created', (region) => {
        region.setOptions({
          color: REGION_COLOR,
          content: '呼噜',
          drag: true,
          resize: true,
        })
        syncSegmentsFromRegions()
      }),
      regions.on('region-updated', syncSegmentsFromRegions),
      regions.on('region-removed', syncSegmentsFromRegions),
      regions.on('region-clicked', (region, event) => {
        event.stopPropagation()
        region.setOptions({ color: REGION_ACTIVE_COLOR })
        region.play(true)
      }),
    ]

    onRegisterSegmentPlayer?.((segment) => {
      wavesurfer.play(Number(segment.start_s || 0), Number(segment.end_s || 0))
    })

    return () => {
      onRegisterSegmentPlayer?.(null)
      stopDragSelection?.()
      subscriptions.forEach((unsubscribe) => unsubscribe?.())
      wavesurfer.destroy()
      wavesurferRef.current = null
      regionsRef.current = null
      renderedSegmentsRef.current = ''
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [audioUrl])

  useEffect(() => {
    const regions = regionsRef.current
    if (!ready || !regions) return
    const normalized = JSON.parse(segmentsKey || '[]')
    if (segmentsKey === renderedSegmentsRef.current) return

    applyingRegionsRef.current = true
    regions.clearRegions()
    normalized.forEach((segment, index) => {
      regions.addRegion({
        id: `snore-${index}-${segment.start_s}-${segment.end_s}`,
        start: segment.start_s,
        end: segment.end_s,
        color: REGION_COLOR,
        content: '呼噜',
        drag: true,
        resize: true,
        minLength: MIN_AUDIO_SEGMENT_SECONDS,
      })
    })
    renderedSegmentsRef.current = segmentsKey
    window.setTimeout(() => {
      applyingRegionsRef.current = false
    }, 0)
  }, [ready, segmentsKey])

  const handleZoomChange = (value) => {
    const nextZoom = Number(value)
    setZoom(nextZoom)
    wavesurferRef.current?.zoom(nextZoom)
  }

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-gray-100 bg-gray-50 px-3 py-2">
        <div className="flex items-center gap-2">
          <button
            type="button"
            disabled={!ready}
            onClick={() => wavesurferRef.current?.playPause()}
            className="inline-flex items-center gap-1.5 rounded-lg bg-gray-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-gray-800 disabled:bg-gray-200 disabled:text-gray-400"
          >
            <Play className="h-3.5 w-3.5" />
            播放/暂停
          </button>
          <span className="text-xs text-gray-500">
            {ready ? `时长 ${formatSeconds(duration)}s，片段 ${normalizeAudioSegments(segments).length} 个` : '正在加载波形...'}
          </span>
        </div>
        <label className="flex items-center gap-2 text-xs text-gray-500">
          缩放
          <input
            type="range"
            min="30"
            max="180"
            value={zoom}
            onChange={(event) => handleZoomChange(event.target.value)}
            className="w-28"
          />
        </label>
      </div>
      <div className="rounded-lg border border-gray-100 bg-white p-3">
        <div ref={containerRef} className="min-h-32 overflow-hidden" />
        <div ref={timelineRef} />
      </div>
      {error ? <div className="rounded-lg border border-red-100 bg-red-50 p-3 text-sm text-red-700">{error}</div> : null}
      <p className="text-xs text-gray-500">在波形空白处拖拽新增呼噜片段；拖动绿色区域可移动，拖动左右边界可调整起止时间。</p>
    </div>
  )
}

function EvidencePanel({ detail, visualization, sessionId, eventId, audioSegments, onAudioSegmentsChange, onRegisterSegmentPlayer }) {
  const audioUrl = detail?.files?.audio_wav ? api.eventAudioUrl(sessionId, eventId) : ''

  const radarChart = useMemo(() => {
    const series = visualization?.radar?.series || {}
    const times = series.time_s || []
    if (!times.length) return null
    return makeLineChartData(
      times.map((value) => Number(value || 0).toFixed(2)),
      [
        { label: '帧均值', data: series.frame_mean || [], borderColor: '#007aff', backgroundColor: 'rgba(0, 122, 255, 0.14)' },
        { label: '帧标准差', data: series.frame_std || [], borderColor: '#ff9500', backgroundColor: 'rgba(255, 149, 0, 0.16)' },
        { label: '相邻帧差 RMS', data: series.diff_rms || [], borderColor: '#af52de', backgroundColor: 'rgba(175, 82, 222, 0.16)' },
      ],
    )
  }, [visualization])

  const heartRateChart = useMemo(() => {
    const points = (visualization?.heart_rate?.points || []).filter((point) => point.heart_rate_bpm !== null && point.heart_rate_bpm !== undefined)
    if (!points.length) return null
    return makeLineChartData(
      points.map((point) => Number(point.time || 0).toFixed(2)),
      [{ label: '心率 bpm', data: points.map((point) => point.heart_rate_bpm), borderColor: '#ff3b30', backgroundColor: 'rgba(255, 59, 48, 0.16)' }],
    )
  }, [visualization])

  const rrChart = useMemo(() => {
    const points = (visualization?.heart_rate?.points || []).filter((point) => point.rr_ms !== null && point.rr_ms !== undefined)
    if (!points.length) return null
    return makeLineChartData(
      points.map((point) => Number(point.time || 0).toFixed(2)),
      [{ label: 'RR 间期 ms', data: points.map((point) => point.rr_ms), borderColor: '#af52de', backgroundColor: 'rgba(175, 82, 222, 0.16)' }],
    )
  }, [visualization])

  const radarReport = visualization?.radar?.report || {}
  const radarQuality = radarReport.quality || {}
  const radarStats = radarReport.radar || {}
  const heartRate = visualization?.heart_rate || {}

  return (
    <div className="space-y-4">
      <section className="rounded-xl border border-gray-100 bg-white p-5 shadow-sm">
        <SectionHeader
          icon={FileAudio}
          title="音频证据"
          status={<StatusBadge text={visualization?.audio?.status || 'missing'} />}
        />
        {audioUrl ? (
          <AudioSegmentEditor
            audioUrl={audioUrl}
            segments={audioSegments}
            onSegmentsChange={onAudioSegmentsChange}
            onRegisterSegmentPlayer={onRegisterSegmentPlayer}
          />
        ) : (
          <div className="mb-4 rounded-lg border border-gray-100 bg-gray-50 p-3 text-sm text-gray-500">无 audio.wav</div>
        )}
      </section>

      <section className="rounded-xl border border-gray-100 bg-white p-5 shadow-sm">
        <SectionHeader
          icon={RadioTower}
          title="雷达呼吸/体动窗口"
          status={<StatusBadge text={radarQuality.grade || visualization?.radar?.status || 'missing'} />}
        />
        <div className="chart-box h-56">
          {radarChart ? <Line data={radarChart} options={compactChartOptions} /> : <EmptyPanel text={visualization?.radar?.reason || '暂无雷达曲线'} />}
        </div>
        <div className="mt-4 grid grid-cols-2 gap-3 text-xs text-gray-600 lg:grid-cols-4">
          <span>帧数：{radarStats.parsed_frame_count ?? detail?.radar_frame_count ?? '-'}</span>
          <span>丢包：{radarStats.loss_ratio === undefined ? '-' : `${(radarStats.loss_ratio * 100).toFixed(1)}%`}</span>
          <span>体动：{radarReport.motion?.level || '-'}</span>
          <span>信号：{radarReport.signal?.status || '-'}</span>
        </div>
      </section>

      <section className="rounded-xl border border-gray-100 bg-white p-5 shadow-sm">
        <SectionHeader
          icon={HeartPulse}
          title="心率与 RR 间期"
          status={<StatusBadge text={heartRate.status || detail?.heart_rate?.status || 'pending'} />}
        />
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
          <div className="chart-box h-52">
            {heartRateChart ? <Line data={heartRateChart} options={compactChartOptions} /> : <EmptyPanel text={heartRate.reason || '暂无心率曲线'} />}
          </div>
          <div className="chart-box h-52">
            {rrChart ? <Line data={rrChart} options={compactChartOptions} /> : <EmptyPanel text="暂无 RR 间期曲线" />}
          </div>
        </div>
      </section>

      {detail && (
        <details className="rounded-xl border border-gray-100 bg-white shadow-sm">
          <summary className="cursor-pointer px-5 py-4 text-sm font-semibold text-gray-900">事件元数据</summary>
          <pre className="mx-5 mb-5 max-h-72 overflow-auto rounded-lg bg-gray-950 p-4 text-xs text-gray-100 whitespace-pre-wrap break-words">
            {JSON.stringify(detail.metadata || {}, null, 2)}
          </pre>
        </details>
      )}
    </div>
  )
}

function OptionGroup({ schema, field, value, onChange, columns = 'grid-cols-2', compact = false }) {
  const options = schema?.fields?.[field] || []
  return (
    <div className={`grid ${columns} gap-2`}>
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          onClick={() => onChange(option.value)}
          className={`min-w-0 truncate whitespace-nowrap rounded-lg border text-left transition ${
            value === option.value
              ? 'border-blue-500 bg-blue-50 text-blue-700'
              : 'border-gray-200 bg-white text-gray-600 hover:border-gray-300 hover:bg-gray-50'
          } ${compact ? 'px-2.5 py-1.5 text-xs' : 'px-3 py-2 text-sm'}`}
        >
          {option.label}
        </button>
      ))}
    </div>
  )
}

function SelectField({ schema, field, value, onChange, label }) {
  const options = schema?.fields?.[field] || []
  return (
    <label className="block">
      <span className="mb-1 block text-xs font-medium text-gray-500">{label}</span>
      <select
        className="w-full rounded-lg border border-gray-200 bg-white px-3 py-2 text-sm text-gray-700"
        value={value || ''}
        onChange={(event) => onChange(event.target.value)}
      >
        {options.map((option) => (
          <option key={option.value} value={option.value}>{option.label}</option>
        ))}
      </select>
    </label>
  )
}

function LabelSection({ title, icon, children }) {
  return (
    <section className="rounded-lg border border-gray-100 bg-gray-50 p-3">
      <div className="mb-2 flex items-center gap-2">
        {createElement(icon, { className: 'h-4 w-4 text-blue-500' })}
        <h3 className="text-sm font-semibold text-gray-900">{title}</h3>
      </div>
      {children}
    </section>
  )
}

function LabelPanel({ schema, draft, onDraftChange, onSave, saving, onPlaySegment }) {
  if (!draft) {
    return (
      <div className="rounded-xl border border-gray-100 bg-white p-6 text-sm text-gray-500 shadow-sm">
        暂无可标注事件
      </div>
    )
  }

  const setField = (field, value) => onDraftChange({ ...draft, [field]: value })
  const audioSegments = normalizeAudioSegments(draft.audio_segments || [])
  const segmentOptions = schema?.fields?.audio_segment_label || [{ value: 'snore', label: '呼噜片段' }]
  const setAudioSegments = (segments) => setField('audio_segments', normalizeAudioSegments(segments))
  const updateAudioSegment = (index, field, value) => {
    const next = audioSegments.map((segment, segmentIndex) => (
      segmentIndex === index
        ? { ...segment, [field]: field === 'label' ? value : Number(value) }
        : segment
    ))
    setAudioSegments(next)
  }
  const removeAudioSegment = (index) => {
    setAudioSegments(audioSegments.filter((_segment, segmentIndex) => segmentIndex !== index))
  }

  return (
    <aside className={`${ANNOTATION_PANEL_HEIGHT_CLASS} self-start overflow-auto rounded-xl border border-gray-100 bg-white p-4 shadow-sm 2xl:sticky 2xl:top-6`}>
      <div className="flex items-center justify-between gap-3">
        <div>
          <h2 className="text-base font-semibold text-gray-900">快速标注</h2>
          <p className="mt-1 break-all text-xs text-gray-500">{draft.event_id}</p>
        </div>
        <StatusBadge text={optionLabel(schema, 'fusion_grade', draft.fusion_grade)} className={fusionStyles[draft.fusion_grade]} />
      </div>

      <div className="mt-4 space-y-3">
        <LabelSection title="事件主标签" icon={Tags}>
          <OptionGroup schema={schema} field="event_label" value={draft.event_label} onChange={(value) => setField('event_label', value)} compact />
        </LabelSection>

        <LabelSection title="音频证据" icon={FileAudio}>
          <OptionGroup schema={schema} field="audio_quality" value={draft.audio_quality} onChange={(value) => setField('audio_quality', value)} compact />
        </LabelSection>

        <LabelSection title="呼噜片段" icon={FileAudio}>
          <div className="space-y-2">
            {audioSegments.length === 0 ? (
              <div className="rounded-lg border border-dashed border-gray-200 bg-white p-3 text-xs text-gray-500">
                暂无片段。可在左侧波形上拖拽生成。
              </div>
            ) : (
              audioSegments.map((segment, index) => (
                <div key={`${segment.start_s}-${segment.end_s}-${index}`} className="rounded-lg border border-gray-200 bg-white p-2">
                  <div className="mb-2 flex items-center justify-between gap-2">
                    <span className="text-xs font-medium text-gray-700">片段 {index + 1}</span>
                    <div className="flex items-center gap-1">
                      <button
                        type="button"
                        onClick={() => onPlaySegment?.(segment)}
                        className="rounded-md border border-gray-200 p-1.5 text-gray-600 hover:bg-gray-50"
                        title="播放片段"
                      >
                        <Play className="h-3.5 w-3.5" />
                      </button>
                      <button
                        type="button"
                        onClick={() => removeAudioSegment(index)}
                        className="rounded-md border border-red-100 p-1.5 text-red-600 hover:bg-red-50"
                        title="删除片段"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                  <div className="grid grid-cols-2 gap-2">
                    <label className="text-xs text-gray-500">
                      开始(s)
                      <input
                        type="number"
                        min="0"
                        step="0.001"
                        value={formatSeconds(segment.start_s)}
                        onChange={(event) => updateAudioSegment(index, 'start_s', event.target.value)}
                        className="mt-1 w-full rounded-md border border-gray-200 px-2 py-1 text-xs text-gray-700"
                      />
                    </label>
                    <label className="text-xs text-gray-500">
                      结束(s)
                      <input
                        type="number"
                        min="0"
                        step="0.001"
                        value={formatSeconds(segment.end_s)}
                        onChange={(event) => updateAudioSegment(index, 'end_s', event.target.value)}
                        className="mt-1 w-full rounded-md border border-gray-200 px-2 py-1 text-xs text-gray-700"
                      />
                    </label>
                  </div>
                  <select
                    value={segment.label}
                    onChange={(event) => updateAudioSegment(index, 'label', event.target.value)}
                    className="mt-2 w-full rounded-md border border-gray-200 px-2 py-1 text-xs text-gray-700"
                  >
                    {segmentOptions.map((option) => (
                      <option key={option.value} value={option.value}>{option.label}</option>
                    ))}
                  </select>
                </div>
              ))
            )}
          </div>
        </LabelSection>

        <LabelSection title="雷达证据" icon={RadioTower}>
          <div className="space-y-2">
            <OptionGroup schema={schema} field="radar_quality" value={draft.radar_quality} onChange={(value) => setField('radar_quality', value)} compact />
            <SelectField schema={schema} field="radar_observation" value={draft.radar_observation} onChange={(value) => setField('radar_observation', value)} label="窗口观察" />
          </div>
        </LabelSection>

        <LabelSection title="心率反应" icon={HeartPulse}>
          <div className="space-y-2">
            <OptionGroup schema={schema} field="heart_rate_quality" value={draft.heart_rate_quality} onChange={(value) => setField('heart_rate_quality', value)} columns="grid-cols-3" compact />
            <SelectField schema={schema} field="heart_rate_response" value={draft.heart_rate_response} onChange={(value) => setField('heart_rate_response', value)} label="事件后反应" />
          </div>
        </LabelSection>

        <LabelSection title="融合等级" icon={CheckCircle2}>
          <OptionGroup schema={schema} field="fusion_grade" value={draft.fusion_grade} onChange={(value) => setField('fusion_grade', value)} compact />
        </LabelSection>

        <input
          className="w-full rounded-lg border border-gray-200 px-3 py-2 text-sm"
          value={draft.annotator || ''}
          onChange={(event) => setField('annotator', event.target.value)}
          placeholder="标注人"
        />
        <textarea
          className="min-h-16 w-full resize-y rounded-lg border border-gray-200 px-3 py-2 text-sm"
          value={draft.note || ''}
          onChange={(event) => setField('note', event.target.value)}
          placeholder="备注"
        />
      </div>

      <button
        type="button"
        disabled={saving}
        onClick={onSave}
        className="mt-4 flex w-full items-center justify-center gap-2 rounded-lg bg-gray-900 px-4 py-2.5 text-sm font-medium text-white hover:bg-gray-800 disabled:bg-gray-200 disabled:text-gray-400"
      >
        <Save className="h-4 w-4" />
        <span>{saving ? '保存中' : '保存并下一条'}</span>
      </button>
    </aside>
  )
}

function statCards(summary) {
  return [
    { label: '事件总数', value: summary.total ?? 0, icon: Database, tone: 'text-blue-600 bg-blue-50' },
    { label: '已标注', value: summary.labeled ?? 0, icon: Tags, tone: 'text-slate-600 bg-slate-50' },
    { label: '高质量融合样本', value: summary.high_quality ?? 0, icon: CheckCircle2, tone: 'text-emerald-600 bg-emerald-50' },
    { label: '雷达可用', value: summary.radar_usable ?? 0, icon: RadioTower, tone: 'text-cyan-600 bg-cyan-50' },
    { label: '心率可用', value: summary.heart_rate_usable ?? 0, icon: HeartPulse, tone: 'text-red-600 bg-red-50' },
  ]
}

function downloadBlob(blob, filename) {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  URL.revokeObjectURL(url)
}

function MultiModalAnnotation() {
  const [schema, setSchema] = useState(null)
  const [sessions, setSessions] = useState([])
  const [selectedSession, setSelectedSession] = useState('')
  const [queuePage, setQueuePage] = useState({ items: [], total: 0, offset: 0, summary: {} })
  const [filter, setFilter] = useState('all')
  const [search, setSearch] = useState('')
  const [selectedEventId, setSelectedEventId] = useState('')
  const [detail, setDetail] = useState(null)
  const [visualization, setVisualization] = useState(null)
  const [draft, setDraft] = useState(null)
  const [loadingQueue, setLoadingQueue] = useState(false)
  const [loadingEvidence, setLoadingEvidence] = useState(false)
  const [saving, setSaving] = useState(false)
  const [exporting, setExporting] = useState(false)
  const [message, setMessage] = useState('')
  const queueRequestId = useRef(0)
  const segmentPlayerRef = useRef(null)
  const deferredSearch = useDeferredValue(search)
  const normalizedSearch = useMemo(() => deferredSearch.trim().toLowerCase(), [deferredSearch])

  const loadSessions = async () => {
    const [schemaPayload, sessionList] = await Promise.all([
      api.annotationSchema(),
      api.sessions({ compact: true }),
    ])
    setSchema(schemaPayload)
    setSessions(sessionList)
    setSelectedSession((current) => (
      sessionList.some((session) => session.session_id === current)
        ? current
        : sessionList[0]?.session_id || ''
    ))
  }

  const loadQueue = async (
    sessionId = selectedSession,
    offset = queuePage.offset,
    queueFilter = filter,
    query = normalizedSearch,
    resync = false,
  ) => {
    const requestId = queueRequestId.current + 1
    queueRequestId.current = requestId
    if (!sessionId) {
      setQueuePage({ items: [], total: 0, offset: 0, summary: {} })
      setSelectedEventId('')
      return { items: [] }
    }
    setLoadingQueue(true)
    try {
      const page = await api.annotationQueue(sessionId, {
        offset,
        limit: QUEUE_PAGE_SIZE,
        filter: queueFilter,
        search: query,
        resync,
      })
      if (requestId !== queueRequestId.current) return page
      setQueuePage({
        items: page.items || [],
        total: Number(page.total || 0),
        datasetTotal: Number(page.dataset_total || 0),
        offset: Number(page.offset || 0),
        summary: page.summary || {},
      })
      setSelectedEventId((current) => (
        page.items?.some((item) => item.event_id === current)
          ? current
          : page.items?.[0]?.event_id || ''
      ))
      return page
    } catch (error) {
      if (requestId === queueRequestId.current) {
        setMessage(`无法读取标注队列：${error.message}`)
      }
      return { items: [] }
    } finally {
      if (requestId === queueRequestId.current) {
        setLoadingQueue(false)
      }
    }
  }

  const loadEvidence = async () => {
    if (!selectedSession || !selectedEventId) {
      setDetail(null)
      setVisualization(null)
      setDraft(null)
      return
    }
    setLoadingEvidence(true)
    try {
      const [detailPayload, visualizationPayload, annotationPayload] = await Promise.all([
        api.eventDetail(selectedSession, selectedEventId),
        api.eventVisualization(selectedSession, selectedEventId, 1200),
        api.eventAnnotation(selectedSession, selectedEventId),
      ])
      setDetail(detailPayload)
      setVisualization(visualizationPayload)
      setDraft({
        ...annotationPayload.draft,
        audio_segments: normalizeAudioSegments(annotationPayload.draft?.audio_segments || []),
      })
      setMessage('')
    } catch (error) {
      setMessage(`无法读取事件证据：${error.message}`)
    } finally {
      setLoadingEvidence(false)
    }
  }

  useEffect(() => {
    loadSessions().catch((error) => setMessage(`后端未连接：${error.message}`))
  }, [])

  useEffect(() => {
    setQueuePage((current) => ({ ...current, offset: 0 }))
    loadQueue(selectedSession, 0, filter, normalizedSearch)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedSession, filter, normalizedSearch])

  useEffect(() => {
    loadEvidence()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedSession, selectedEventId])

  const refresh = async () => {
    const sessionId = selectedSession
    await loadSessions()
    await loadQueue(sessionId, queuePage.offset, filter, normalizedSearch, true)
    await loadEvidence()
  }

  const saveCurrent = async () => {
    if (!selectedSession || !selectedEventId || !draft) return
    const normalizedSegments = normalizeAudioSegments(draft.audio_segments || [])
    if (draft.event_label === 'snore' && normalizedSegments.length === 0) {
      setMessage('事件标为呼噜时，请先在音频波形上标出至少一个呼噜片段。')
      return
    }
    setSaving(true)
    try {
      const result = await api.saveAnnotation(selectedSession, selectedEventId, { ...draft, audio_segments: normalizedSegments })
      setDraft(result.annotation)
      const page = await loadQueue(selectedSession, queuePage.offset, filter, normalizedSearch)
      const rows = page.items || []
      const currentIndex = rows.findIndex((item) => item.event_id === selectedEventId)
      const nextUnlabeled = rows
        .slice(Math.max(0, currentIndex + 1))
        .find((item) => item.annotation_status !== 'labeled')
        || rows.find((item) => item.annotation_status !== 'labeled' && item.event_id !== selectedEventId)
      if (nextUnlabeled) setSelectedEventId(nextUnlabeled.event_id)
      setMessage('标注已保存。')
    } catch (error) {
      setMessage(`保存标注失败：${error.message}`)
    } finally {
      setSaving(false)
    }
  }

  const exportAnnotated = async () => {
    if (!selectedSession) return
    setExporting(true)
    try {
      const blob = await api.annotationsExportPackage(selectedSession)
      const filename = `${selectedSession}_labeled_events.zip`
      downloadBlob(blob, filename)
      setMessage(`已下载已标注事件数据包：${filename}`)
    } catch (error) {
      setMessage(`导出已标注事件数据包失败：${error.message}`)
    } finally {
      setExporting(false)
    }
  }

  const updateAudioSegments = (segments) => {
    setDraft((current) => (
      current ? { ...current, audio_segments: normalizeAudioSegments(segments) } : current
    ))
  }

  const registerSegmentPlayer = (player) => {
    segmentPlayerRef.current = player
  }

  const playAudioSegment = (segment) => {
    segmentPlayerRef.current?.(segment)
  }

  const selectedRow = queuePage.items.find((item) => item.event_id === selectedEventId)
  const summary = queuePage.summary || {}
  const currentFilter = queueFilters.find((item) => item.value === filter) || queueFilters[0]

  return (
    <div className="page-shell">
      <div className="page-header">
        <div>
          <h2 className="page-title">多模态事件标注</h2>
          <p className="page-subtitle">音频鼾声判断、雷达呼吸/体动证据和心率反应在同一事件窗口内归档。</p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button onClick={refresh} className="ui-button">
            <RefreshCw className="h-4 w-4" />
            <span>刷新</span>
          </button>
          <button
            type="button"
            disabled={!selectedSession || exporting}
            onClick={exportAnnotated}
            className="ui-button ui-button-primary disabled:bg-gray-200 disabled:text-gray-400"
          >
            <Download className="h-4 w-4" />
            <span>{exporting ? '导出中...' : '导出事件包'}</span>
          </button>
        </div>
      </div>

      {message && <div className="rounded-lg border border-blue-100 bg-blue-50 p-4 text-sm text-blue-800">{message}</div>}

      <div className="rounded-xl border border-gray-100 bg-white p-5 shadow-sm">
        <div className="grid grid-cols-1 gap-3 xl:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
          <select
            className="rounded-lg border border-gray-200 px-4 py-2 text-sm"
            value={selectedSession}
            onChange={(event) => setSelectedSession(event.target.value)}
          >
            <option value="">选择采集批次</option>
            {sessions.map((session) => (
              <option key={session.session_id} value={session.session_id}>{session.title || session.session_id}</option>
            ))}
          </select>
          <div className="relative">
            <Search className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-gray-400" />
            <input
              className="w-full rounded-lg border border-gray-200 py-2 pl-9 pr-3 text-sm"
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              placeholder="按 event_id 搜索"
            />
          </div>
        </div>
        <div className="mt-4 flex flex-wrap gap-2">
          {queueFilters.map((item) => {
            const count = filterCount(summary, item)
            const active = filter === item.value
            return (
              <button
                key={item.value}
                type="button"
                onClick={() => {
                  setFilter(item.value)
                  setQueuePage((current) => ({ ...current, offset: 0 }))
                }}
                className={`max-w-full truncate whitespace-nowrap rounded-full border px-3 py-1.5 text-sm font-medium leading-none transition ${active ? item.active : `${item.style} hover:border-gray-300`}`}
              >
                {item.label}
                {count !== null ? <span className="ml-1 text-xs opacity-80">{count}</span> : null}
              </button>
            )
          })}
        </div>
      </div>

      <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-5">
        {statCards(summary).map((stat) => (
          <div key={stat.label} className="rounded-xl border border-gray-100 bg-white p-5 shadow-sm">
            <div className="flex items-center justify-between gap-3">
              <div className="min-w-0">
                <p className="text-sm text-gray-500">{stat.label}</p>
                <p className="metric-value mt-1 text-2xl font-bold text-gray-900">{stat.value}</p>
              </div>
              <div className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-lg ${stat.tone}`}>
                <stat.icon className="h-5 w-5" />
              </div>
            </div>
          </div>
        ))}
      </div>

      <div className="grid grid-cols-1 items-start gap-6 2xl:grid-cols-[420px_minmax(0,1fr)_420px]">
        <section className={`${ANNOTATION_PANEL_HEIGHT_CLASS} flex flex-col overflow-hidden rounded-xl border border-gray-100 bg-white shadow-sm`}>
          <div className="shrink-0 border-b border-gray-100 px-5 py-4">
            <h3 className="font-semibold text-gray-900">事件队列</h3>
            <p className="mt-1 text-xs text-gray-500">
              当前分类：{currentFilter.label} · {queuePage.total} 条{queuePage.total > 0 ? ` · 第 ${Math.floor(queuePage.offset / QUEUE_PAGE_SIZE) + 1} 页` : ''}
            </p>
          </div>
          <div className="min-h-0 flex-1 overflow-auto">
            {loadingQueue && <div className="p-6 text-center text-sm text-gray-500">正在加载事件...</div>}
            {!loadingQueue && queuePage.items.map((row) => {
              const annotation = row.annotation
              const isSelected = row.event_id === selectedEventId
              const eventLabel = annotation?.event_label
              const fusionGrade = annotation?.fusion_grade || 'unlabeled'
              return (
                <button
                  key={row.event_id}
                  type="button"
                  onClick={() => setSelectedEventId(row.event_id)}
                  className={`event-queue-row block w-full border-b border-l-4 border-gray-100 px-5 py-4 text-left transition ${suggestionBorderStyles[row.suggestion] || suggestionBorderStyles.pending} ${
                    isSelected ? 'event-queue-row-active bg-blue-50' : 'bg-white hover:bg-gray-50'
                  }`}
                >
                  <div className="flex items-start justify-between gap-3">
                    <p className="min-w-0 break-all text-sm font-medium text-gray-900">{row.event_id}</p>
                    <StatusBadge
                      text={row.annotation_status === 'labeled' ? '已标注' : '未标注'}
                      className={row.annotation_status === 'labeled' ? 'bg-green-50 text-green-700 border-green-200' : 'bg-gray-50 text-gray-600 border-gray-200'}
                    />
                  </div>
                  <div className="mt-3 flex flex-wrap gap-2">
                    <StatusBadge text={suggestionLabels[row.suggestion] || row.suggestion} className={suggestionStyles[row.suggestion] || suggestionStyles.pending} />
                    {eventLabel ? <StatusBadge text={`人工：${optionLabel(schema, 'event_label', eventLabel)}`} className={eventLabelStyles[eventLabel]} /> : null}
                    <StatusBadge text={optionLabel(schema, 'fusion_grade', fusionGrade)} className={fusionStyles[fusionGrade]} />
                  </div>
                  <div className="mt-3 grid grid-cols-3 gap-2 text-xs text-gray-500">
                    <span>分数 {formatScore(row.audio?.snore_score)}</span>
                    <span>雷达 {annotation?.radar_quality || row.radar?.quality?.grade || '-'}</span>
                    <span>心率 {annotation?.heart_rate_quality || row.heart_rate?.status || '-'}</span>
                  </div>
                </button>
              )
            })}
            {!loadingQueue && queuePage.items.length === 0 && (
              <div className="p-8 text-center text-sm text-gray-500">当前筛选条件下没有事件</div>
            )}
          </div>
          <div className="shrink-0 flex items-center justify-between gap-3 border-t border-gray-100 px-5 py-3">
            <button
              type="button"
              disabled={loadingQueue || queuePage.offset === 0}
              onClick={() => loadQueue(selectedSession, Math.max(0, queuePage.offset - QUEUE_PAGE_SIZE))}
              className="ui-button min-h-0 px-3 py-1.5 text-sm disabled:text-gray-400 disabled:hover:bg-gray-100"
            >
              上一页
            </button>
            <button
              type="button"
              disabled={!selectedSession || exporting}
              onClick={exportAnnotated}
              className="ui-button min-h-0 px-3 py-1.5 text-sm disabled:text-gray-400 disabled:hover:bg-gray-100"
            >
              <Download className="h-4 w-4" />
              <span>{exporting ? '导出中...' : '导出事件包'}</span>
            </button>
            <button
              type="button"
              disabled={loadingQueue || queuePage.offset + queuePage.items.length >= queuePage.total}
              onClick={() => loadQueue(selectedSession, queuePage.offset + queuePage.items.length)}
              className="ui-button min-h-0 px-3 py-1.5 text-sm disabled:text-gray-400 disabled:hover:bg-gray-100"
            >
              下一页
            </button>
          </div>
        </section>

        <main className={`${ANNOTATION_PANEL_HEIGHT_CLASS} flex min-w-0 flex-col`}>
          <div className="mb-4 shrink-0 rounded-xl border border-gray-100 bg-white p-5 shadow-sm">
            <div className="flex flex-wrap items-start justify-between gap-4">
              <div className="min-w-0">
                <p className="text-xs text-gray-500">当前事件</p>
                <h3 className="mt-1 break-all text-lg font-semibold text-gray-900">{selectedEventId || '未选择事件'}</h3>
              </div>
              <div className="flex flex-wrap gap-2">
                <StatusBadge text={`初筛：${suggestionLabels[selectedRow?.suggestion] || selectedRow?.suggestion || '-'}`} className={suggestionStyles[selectedRow?.suggestion] || suggestionStyles.pending} />
                <StatusBadge text={`融合：${optionLabel(schema, 'fusion_grade', draft?.fusion_grade)}`} className={fusionStyles[draft?.fusion_grade] || fusionStyles.unlabeled} />
              </div>
            </div>
          </div>
          {loadingEvidence ? (
            <div className="flex min-h-0 flex-1 items-center justify-center rounded-xl border border-gray-100 bg-white text-sm text-gray-500 shadow-sm">
              正在读取事件证据...
            </div>
          ) : (
            <div className="min-h-0 flex-1 overflow-auto">
              <EvidencePanel
                detail={detail}
                visualization={visualization}
                sessionId={selectedSession}
                eventId={selectedEventId}
                audioSegments={draft?.audio_segments || []}
                onAudioSegmentsChange={updateAudioSegments}
                onRegisterSegmentPlayer={registerSegmentPlayer}
              />
            </div>
          )}
        </main>

        <LabelPanel
          schema={schema}
          draft={draft}
          onDraftChange={setDraft}
          onSave={saveCurrent}
          saving={saving}
          onPlaySegment={playAudioSegment}
        />
      </div>
    </div>
  )
}

export default MultiModalAnnotation
