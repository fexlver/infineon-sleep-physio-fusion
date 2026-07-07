import { useDeferredValue, useEffect, useMemo, useRef, useState } from 'react'
import { AlertTriangle, Brain, CheckCircle, FileAudio, FileText, FlaskConical, RefreshCw, Search, XCircle } from 'lucide-react'
import { api } from '../api'
import EventDetail from './EventDetail'
import GlassIcons from './GlassIcons'
import MultiModalAnnotation from './MultiModalAnnotation'

const QUEUE_PAGE_SIZE = 50
const STALE_RUNNING_MS = 10 * 60 * 1000

const suggestionStyles = {
  keep: 'bg-green-50 text-green-700 border-green-200',
  review: 'bg-yellow-50 text-yellow-700 border-yellow-200',
  reject: 'bg-red-50 text-red-700 border-red-200',
  invalid: 'bg-gray-100 text-gray-600 border-gray-200',
  pending: 'bg-blue-50 text-blue-700 border-blue-200',
  completed: 'bg-green-50 text-green-700 border-green-200',
}

const suggestionLabels = {
  keep: '模型检出鼾声',
  review: '人工复核',
  reject: '建议丢弃',
  invalid: '无效数据',
  pending: '待清洗',
  completed: '已完成',
}

const audioLabelLabels = {
  snore_like: '疑似鼾声',
  uncertain: '不确定',
  non_snore_like: '非鼾声',
  bad_audio: '坏音频',
  needs_external_model: '模型未就绪',
  pending: '待清洗',
}

function formatAudioLabel(value) {
  return audioLabelLabels[value] || value || '-'
}

function isRunningRunStale(run) {
  if (!run || run.status !== 'running') return false
  if (!run.updated_at) return true

  const updatedAt = Date.parse(run.updated_at)
  if (Number.isNaN(updatedAt)) return true
  return Date.now() - updatedAt > STALE_RUNNING_MS
}

function formatPercent(value) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return '-'
  return `${(Number(value) * 100).toFixed(1)}%`
}

function formatScore(value) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return '-'
  return Number(value).toFixed(3)
}

function countReadyHeartRate(alignmentResult) {
  return (alignmentResult?.events || []).filter((event) => event?.heart_rate?.status === 'ready').length
}

function StatusBadge({ value }) {
  const key = value || 'pending'
  return (
    <span className={`inline-flex items-center px-2.5 py-1 rounded-full border text-xs font-medium ${suggestionStyles[key] || suggestionStyles.pending}`}>
      {suggestionLabels[key] || key}
    </span>
  )
}

function DataAnnotation({ mode = 'analysis' }) {
  const [sessions, setSessions] = useState([])
  const [selectedSession, setSelectedSession] = useState('')
  const [cleaningRun, setCleaningRun] = useState(null)
  const [queuePage, setQueuePage] = useState({ items: [], total: 0, datasetTotal: 0, offset: 0 })
  const [loadingQueue, setLoadingQueue] = useState(false)
  const [filter, setFilter] = useState('all')
  const [search, setSearch] = useState('')
  const [selectedResult, setSelectedResult] = useState(null)
  const [selectedEventId, setSelectedEventId] = useState('')
  const [running, setRunning] = useState(false)
  const [message, setMessage] = useState('')
  const [heartCsvFile, setHeartCsvFile] = useState(null)
  const [rriCsvFile, setRriCsvFile] = useState(null)
  const [heartImporting, setHeartImporting] = useState(false)
  const queueAbortRef = useRef(null)
  const heartCsvInputRef = useRef(null)
  const rriCsvInputRef = useRef(null)
  const deferredSearch = useDeferredValue(search)
  const normalizedSearch = useMemo(() => deferredSearch.trim().toLowerCase(), [deferredSearch])

  const loadSessions = async (preferredSession = selectedSession) => {
    try {
      const sessionList = await api.sessions({ compact: true })
      setSessions(sessionList)
      const nextSession = sessionList.some((session) => session.session_id === preferredSession)
        ? preferredSession
        : sessionList[0]?.session_id || ''
      setSelectedSession(nextSession)
      setMessage('')
      return nextSession
    } catch (error) {
      setMessage(`后端未连接：${error.message}`)
      return ''
    }
  }

  const loadQueue = async (
    sessionId = selectedSession,
    offset = queuePage.offset,
    suggestion = filter,
    searchText = normalizedSearch,
  ) => {
    queueAbortRef.current?.abort()
    if (!sessionId) {
      setCleaningRun(null)
      setQueuePage({ items: [], total: 0, datasetTotal: 0, offset: 0 })
      setLoadingQueue(false)
      return true
    }

    const controller = new AbortController()
    queueAbortRef.current = controller
    setLoadingQueue(true)
    try {
      const page = await api.latestCleaningQueue(sessionId, {
        offset,
        limit: QUEUE_PAGE_SIZE,
        suggestion,
        search: searchText,
        signal: controller.signal,
      })
      if (queueAbortRef.current !== controller) return false
      setCleaningRun({ run: page.run, summary: page.summary })
      setQueuePage({
        items: page.items || [],
        total: Number(page.total || 0),
        datasetTotal: Number(page.dataset_total || 0),
        offset: Number(page.offset || 0),
      })
      setRunning(page?.run?.status === 'running' && !isRunningRunStale(page?.run))
      return true
    } catch (error) {
      if (error.name === 'AbortError') return false
      setMessage(`无法读取清洗队列：${error.message}`)
      return false
    } finally {
      if (queueAbortRef.current === controller) setLoadingQueue(false)
    }
  }

  const refresh = async () => {
    const nextSession = await loadSessions(selectedSession)
    if (nextSession) await loadQueue(nextSession, queuePage.offset, filter, normalizedSearch)
  }

  useEffect(() => {
    loadSessions('')
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useEffect(() => {
    setSelectedResult(null)
    setSelectedEventId('')
    loadQueue(selectedSession, queuePage.offset, filter, normalizedSearch).then((loaded) => {
      if (loaded) setMessage('')
    })
    return () => queueAbortRef.current?.abort()
    // queuePage.offset 由翻页按钮维护；其他筛选条件变化时会先归零。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedSession, queuePage.offset, filter, normalizedSearch])

  useEffect(() => {
    const status = cleaningRun?.run?.status
    if (!selectedSession || status !== 'running') return undefined

    setRunning(true)
    let cancelled = false
    const timer = window.setInterval(async () => {
      try {
        const latest = await api.latestCleaningStatus(selectedSession)
        if (cancelled) return
        setCleaningRun((current) => ({ ...current, run: latest.run, summary: latest.summary }))
        const nextStatus = latest?.run?.status
        if (isRunningRunStale(latest?.run)) {
          setRunning(false)
          setMessage('上次筛选长时间没有更新，已视为中断，可以重新筛选。')
          return
        }
        if (nextStatus === 'completed') {
          setRunning(false)
          setMessage('云端初筛完成，结果已写入当前批次 processed/snore_cleaning。')
          await loadQueue(selectedSession, queuePage.offset, filter, normalizedSearch)
        } else if (nextStatus === 'failed') {
          setRunning(false)
          setMessage(`云端初筛失败：${latest?.run?.error || '未知错误'}`)
        } else if (nextStatus === 'interrupted') {
          setRunning(false)
          setMessage('上次筛选已中断，可以重新筛选。')
        } else if (nextStatus === 'stale') {
          setRunning(false)
          setMessage('事件目录已经变化，旧清洗结果已过期，需要重新筛选。')
        }
      } catch (error) {
        setRunning(false)
        setMessage(`轮询清洗进度失败：${error.message}`)
      }
    }, 1500)

    return () => {
      cancelled = true
      window.clearInterval(timer)
    }
    // 轮询只依赖任务身份和状态，避免每次进度变化都重建定时器。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [cleaningRun?.run?.run_id, cleaningRun?.run?.status, selectedSession])

  const runAlignment = async () => {
    if (!selectedSession || isRunActive || heartImporting) return
    setHeartImporting(true)
    try {
      let importResult = null
      if (heartCsvFile) {
        importResult = await api.importHeartRate(selectedSession, {
          heartFile: heartCsvFile,
          rriFile: rriCsvFile,
        })
      }
      const alignmentResult = await api.alignSession(selectedSession)
      await loadQueue(selectedSession, queuePage.offset, filter, normalizedSearch)

      if (importResult) {
        setMessage(
          importResult.written_count > 0
            ? `时间对齐完成：已写入 ${importResult.written_count} 个事件的心率数据，${importResult.no_match_count} 个事件未覆盖。`
            : '时间对齐已刷新，但心率文件没有覆盖当前批次事件；请检查心率文件和采集批次是否对应。',
        )
        return
      }

      const readyHeartRateCount = countReadyHeartRate(alignmentResult)
      setMessage(
        readyHeartRateCount > 0
          ? `时间对齐完成：检测到 ${readyHeartRateCount} 个事件已有心率数据。`
          : '时间对齐已刷新，但当前批次没有心率数据；需要心率曲线时请先选择心率 CSV，再点击生成时间对齐。',
      )
    } catch (error) {
      setMessage(`时间对齐失败：${error.message}`)
    } finally {
      setHeartImporting(false)
    }
  }

  const runCleaning = async () => {
    if (!selectedSession || isRunActive) return
    setRunning(true)
    setSelectedResult(null)
    setSelectedEventId('')
    setMessage('已提交云端初筛任务，后台正在处理，可以继续浏览页面。')
    try {
      const result = await api.createCleaningRun(selectedSession, 'fast')
      setCleaningRun({ run: result.run, summary: result.summary })
      setRunning(result?.run?.status === 'running')
      setQueuePage((current) => ({ ...current, offset: 0 }))
      await loadQueue(selectedSession, 0, filter, normalizedSearch)
      if (result?.run?.status !== 'running') {
        setMessage('云端初筛完成，结果已写入当前批次 processed/snore_cleaning。')
      }
    } catch (error) {
      setRunning(false)
      setMessage(`清洗启动失败：${error.message}`)
    }
  }

  const results = queuePage.items || []
  const summary = cleaningRun?.summary || {}
  const runMeta = cleaningRun?.run || {}
  const runStatus = runMeta.status || 'idle'
  const isDatasetStale = runStatus === 'stale'
  const isStaleRunning = isRunningRunStale(runMeta)
  const isRunActive = (running || runStatus === 'running') && !isStaleRunning
  const effectiveResults = results
  const totalCount = queuePage.datasetTotal
  const processedCount = isDatasetStale ? 0 : runMeta.processed_count ?? summary.processed ?? 0
  const progressPercent = totalCount > 0 ? Math.min(100, Math.round((processedCount / totalCount) * 100)) : 0
  const hasExistingRun = Boolean(runMeta.run_id)
  const canRerun = Boolean(selectedSession) && !isRunActive
  const runButtonText = isRunActive
    ? `筛选中 ${processedCount}/${totalCount}`
    : hasExistingRun
      ? '重新筛选'
      : '运行云端初筛'
  const progressStatusText = isStaleRunning || runStatus === 'interrupted'
    ? '已中断'
    : runStatus === 'stale'
      ? '数据已变更'
      : runStatus === 'completed'
      ? '已完成'
      : runStatus === 'failed'
        ? '失败'
        : isRunActive
          ? '处理中'
          : '待运行'
  const visibleRows = effectiveResults
  const alignedCount = visibleRows.filter((event) => event.files?.alignment).length
  const radarReady = summary.radar_usable ?? '-'
  const activeResult = loadingQueue ? null : selectedResult || visibleRows[0] || null
  const heartFileName = heartCsvFile?.name || '未选择心率 CSV'
  const rriFileName = rriCsvFile?.name || '未选择 RRI CSV'

  if (mode === 'annotation') {
    return <MultiModalAnnotation />
  }

  if (selectedEventId && selectedSession) {
    return (
      <EventDetail
        sessionId={selectedSession}
        eventId={selectedEventId}
        onBack={() => setSelectedEventId('')}
      />
    )
  }

  const stats = [
    { label: '事件总数', value: totalCount, icon: FileAudio, tone: 'text-blue-600 bg-blue-50' },
    { label: '已处理', value: processedCount, icon: RefreshCw, tone: 'text-slate-600 bg-slate-50' },
    { label: '人工复核', value: summary.review ?? 0, icon: AlertTriangle, tone: 'text-yellow-600 bg-yellow-50' },
    { label: '建议丢弃', value: summary.reject ?? 0, icon: XCircle, tone: 'text-red-600 bg-red-50' },
    { label: '雷达可用', value: radarReady, icon: CheckCircle, tone: 'text-emerald-600 bg-emerald-50' },
  ]

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between gap-4">
        <div>
          <h2 className="text-xl font-bold text-gray-900">清洗分析</h2>
          <p className="text-sm text-gray-500">云端鼾声初筛、雷达质量诊断和心率状态检查集中在这里完成。</p>
        </div>
        <button onClick={refresh} className="flex items-center space-x-2 px-4 py-2 bg-gray-100 hover:bg-gray-200 text-gray-700 font-medium rounded-lg">
          <RefreshCw className="w-4 h-4" />
          <span>刷新</span>
        </button>
      </div>

      {message && <div className="p-4 bg-blue-50 text-blue-800 rounded-lg border border-blue-100 text-sm">{message}</div>}

      <div className="bg-white rounded-xl shadow-sm border border-gray-100 p-6">
        <div className="grid grid-cols-1 items-end gap-3 xl:grid-cols-[minmax(480px,3.4fr)_minmax(120px,0.45fr)_minmax(120px,0.45fr)_minmax(132px,0.5fr)_minmax(142px,0.55fr)]">
          <label className="min-w-0 text-xs text-gray-500">
            采集批次
            <select
              className="mt-1 h-11 w-full px-4 py-2 border border-gray-200 rounded-lg text-base font-medium"
              value={selectedSession}
              onChange={(event) => {
                setQueuePage({ items: [], total: 0, datasetTotal: 0, offset: 0 })
                setSelectedSession(event.target.value)
              }}
            >
              <option value="">选择采集批次</option>
              {sessions.map((session) => (
                <option key={session.session_id} value={session.session_id}>{session.title || session.session_id}</option>
              ))}
            </select>
          </label>
          <label className="min-w-0 text-xs text-gray-500">
            心率 CSV
            <input
              ref={heartCsvInputRef}
              type="file"
              accept=".csv,text/csv"
              onClick={(event) => {
                event.currentTarget.value = ''
              }}
              onChange={(event) => {
                setHeartCsvFile(event.target.files?.[0] || null)
              }}
              className="hidden"
            />
            <div className="heart-import-file-control mt-1">
              <GlassIcons
                items={[{
                  id: 'heart_csv',
                  icon: <FileText />,
                  color: 'red',
                  label: '选择心率 CSV',
                  active: Boolean(heartCsvFile),
                  disabled: heartImporting || isRunActive,
                  onClick: () => heartCsvInputRef.current?.click(),
                }]}
                compact
                colorful={false}
                className="heart-import-glass"
              />
              <span className="heart-import-file-name" title={heartFileName}>
                {heartCsvFile?.name || '选择文件'}
              </span>
            </div>
          </label>
          <label className="min-w-0 text-xs text-gray-500">
            RRI CSV（可选）
            <input
              ref={rriCsvInputRef}
              type="file"
              accept=".csv,text/csv"
              onClick={(event) => {
                event.currentTarget.value = ''
              }}
              onChange={(event) => {
                setRriCsvFile(event.target.files?.[0] || null)
              }}
              className="hidden"
            />
            <div className="heart-import-file-control mt-1">
              <GlassIcons
                items={[{
                  id: 'rri_csv',
                  icon: <FileText />,
                  color: 'blue',
                  label: '选择 RRI CSV',
                  active: Boolean(rriCsvFile),
                  disabled: heartImporting || isRunActive,
                  onClick: () => rriCsvInputRef.current?.click(),
                }]}
                compact
                colorful={false}
                className="heart-import-glass"
              />
              <span className="heart-import-file-name" title={rriFileName}>
                {rriCsvFile?.name || '选择文件'}
              </span>
            </div>
          </label>
          <button onClick={runCleaning} disabled={!canRerun || heartImporting} className="flex h-11 w-full items-center justify-center space-x-2 rounded-lg bg-gray-900 px-4 py-2 text-sm font-medium text-white hover:bg-gray-800 disabled:bg-gray-200 disabled:text-gray-400">
            <Brain className="w-4 h-4" />
            <span>{runButtonText}</span>
          </button>
          <button onClick={runAlignment} disabled={!selectedSession || isRunActive || heartImporting} className="flex h-11 w-full items-center justify-center space-x-2 rounded-lg bg-blue-500 px-4 py-2 text-sm font-medium text-white hover:bg-blue-600 disabled:bg-gray-200 disabled:text-gray-400">
            <CheckCircle className="w-4 h-4" />
            <span>{heartImporting ? '对齐中...' : '生成时间对齐'}</span>
          </button>
        </div>
        <div className="mt-4 flex flex-wrap items-center gap-3 text-sm text-gray-600">
          <span className="inline-flex items-center px-3 py-1 rounded-full bg-gray-100 text-gray-700">
            推荐模型：{runMeta.model?.name || 'Audio Spectrogram Transformer (AudioSet)'}
          </span>
          <span className="inline-flex items-center px-3 py-1 rounded-full bg-gray-100 text-gray-700">
            后端：{effectiveResults[0]?.audio?.model_backend || '待运行'}
          </span>
          <span className="inline-flex items-center px-3 py-1 rounded-full bg-gray-100 text-gray-700">
            状态：{progressStatusText}
          </span>
          <span className="inline-flex items-center px-3 py-1 rounded-full bg-gray-100 text-gray-700">
            本页已对齐：{alignedCount}
          </span>
        </div>
        <div className="mt-5 rounded-lg border border-gray-100 bg-gray-50 p-4">
          <div className="flex items-center justify-between gap-4 text-sm">
            <div className="min-w-0">
              <p className="font-medium text-gray-900">筛选进度</p>
              <p className="text-xs text-gray-500 mt-1 break-all">
                {progressStatusText}
                {runMeta.current_event_id ? ` · 当前事件：${runMeta.current_event_id}` : ''}
              </p>
            </div>
            <div className="text-right shrink-0">
              <p className="font-semibold text-gray-900">{progressPercent}%</p>
              <p className="text-xs text-gray-500">{processedCount}/{totalCount}</p>
            </div>
          </div>
          <div className="mt-3 h-2.5 w-full overflow-hidden rounded-full bg-gray-200">
            <div
              className={`h-full rounded-full transition-all duration-500 ${runStatus === 'failed' || runStatus === 'interrupted' || runStatus === 'stale' || isStaleRunning ? 'bg-red-500' : runStatus === 'completed' ? 'bg-green-500' : 'bg-blue-500'}`}
              style={{ width: `${progressPercent}%` }}
            />
          </div>
        </div>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-6 gap-4">
        {stats.map((stat) => (
          <div key={stat.label} className="bg-white rounded-xl shadow-sm p-5 border border-gray-100">
            <div className="flex items-center justify-between">
              <div>
                <p className="text-sm text-gray-500">{stat.label}</p>
                <p className="text-2xl font-bold text-gray-900 mt-1">{stat.value}</p>
              </div>
              <div className={`w-10 h-10 rounded-lg flex items-center justify-center ${stat.tone}`}>
                <stat.icon className="w-5 h-5" />
              </div>
            </div>
          </div>
        ))}
      </div>

      <div className="grid grid-cols-1 2xl:grid-cols-[minmax(0,1fr)_380px] gap-6">
        <div className="bg-white rounded-xl shadow-sm border border-gray-100">
          <div className="px-6 py-4 border-b border-gray-100 space-y-4">
            <div className="flex items-center justify-between gap-4">
              <div>
                <h3 className="font-semibold text-gray-900">清洗结果队列</h3>
                <p className="text-xs text-gray-500 mt-1">结果会写入当前批次的 processed/snore_cleaning 目录。</p>
              </div>
              <StatusBadge value={runStatus === 'completed' ? 'completed' : 'pending'} />
            </div>
            <div className="grid grid-cols-1 lg:grid-cols-[220px_1fr] gap-3">
              <select
                className="px-3 py-2 text-sm border border-gray-200 rounded-lg"
                value={filter}
                onChange={(event) => {
                  setQueuePage((current) => ({ ...current, items: [], offset: 0 }))
                  setFilter(event.target.value)
                }}
              >
                <option value="all">全部结果</option>
                <option value="review">人工复核</option>
                <option value="reject">建议丢弃</option>
                <option value="invalid">无效数据</option>
                <option value="pending">待清洗</option>
              </select>
              <div className="relative">
                <Search className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 text-gray-400" />
                <input
                  className="w-full pl-9 pr-3 py-2 text-sm border border-gray-200 rounded-lg"
                  placeholder="按 event_id 搜索"
                  value={search}
                  onChange={(event) => {
                    setQueuePage((current) => ({ ...current, items: [], offset: 0 }))
                    setSearch(event.target.value)
                  }}
                />
              </div>
            </div>
            <div className="flex flex-wrap items-center justify-between gap-3 text-xs text-gray-500">
              <span>
                当前筛选共 {queuePage.total} 条{queuePage.total > 0 ? ` · 第 ${Math.floor(queuePage.offset / QUEUE_PAGE_SIZE) + 1} 页` : ''}
              </span>
              <div className="flex items-center gap-2">
                <button
                  onClick={() => setQueuePage((current) => ({ ...current, offset: Math.max(0, current.offset - QUEUE_PAGE_SIZE) }))}
                  disabled={loadingQueue || queuePage.offset === 0}
                  className="px-3 py-1.5 text-sm rounded-lg bg-gray-100 hover:bg-gray-200 disabled:text-gray-400 disabled:hover:bg-gray-100"
                >
                  上一页
                </button>
                <button
                  onClick={() => setQueuePage((current) => ({ ...current, offset: current.offset + current.items.length }))}
                  disabled={loadingQueue || queuePage.offset + queuePage.items.length >= queuePage.total}
                  className="px-3 py-1.5 text-sm rounded-lg bg-gray-100 hover:bg-gray-200 disabled:text-gray-400 disabled:hover:bg-gray-100"
                >
                  下一页
                </button>
              </div>
            </div>
          </div>

          <div className="max-h-[560px] overflow-auto">
            <table className="w-full min-w-[980px]">
              <thead className="sticky top-0 z-10">
                <tr className="bg-gray-50">
                  <th className="px-6 py-3 text-left text-xs font-medium text-gray-500">事件</th>
                  <th className="px-6 py-3 text-left text-xs font-medium text-gray-500">音频初筛</th>
                  <th className="px-6 py-3 text-left text-xs font-medium text-gray-500">分数</th>
                  <th className="px-6 py-3 text-left text-xs font-medium text-gray-500">雷达</th>
                  <th className="px-6 py-3 text-left text-xs font-medium text-gray-500">心率</th>
                  <th className="px-6 py-3 text-left text-xs font-medium text-gray-500">建议</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-100">
                {loadingQueue && (
                  <tr>
                    <td className="px-6 py-8 text-sm text-gray-500 text-center" colSpan="6">正在加载当前页...</td>
                  </tr>
                )}
                {!loadingQueue && visibleRows.map((row) => (
                  <tr
                    key={row.event_id}
                    onClick={() => {
                      setSelectedResult(row)
                      setSelectedEventId(row.event_id)
                    }}
                    className="hover:bg-blue-50 cursor-pointer"
                  >
                    <td className="px-6 py-4 text-sm font-medium text-blue-700 break-all">{row.event_id}</td>
                    <td className="px-6 py-4 text-sm text-gray-600">{formatAudioLabel(row.audio?.label)}</td>
                    <td className="px-6 py-4 text-sm text-gray-600">{formatScore(row.audio?.snore_score)}</td>
                    <td className="px-6 py-4 text-sm text-gray-600">{row.radar?.quality?.grade || row.radar?.quality || '-'}</td>
                    <td className="px-6 py-4 text-sm text-gray-600">{row.heart_rate?.status || '-'}</td>
                    <td className="px-6 py-4 text-sm"><StatusBadge value={row.suggestion} /></td>
                  </tr>
                ))}
                {!loadingQueue && visibleRows.length === 0 && (
                  <tr>
                    <td className="px-6 py-8 text-sm text-gray-500 text-center" colSpan="6">当前筛选条件下没有事件</td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>

        <div className="bg-white rounded-xl shadow-sm border border-gray-100 p-6 min-h-[420px]">
          <div className="flex items-center space-x-3 mb-5">
            <FlaskConical className="w-6 h-6 text-blue-500" />
            <div>
              <h3 className="font-semibold text-gray-900">事件详情</h3>
              <p className="text-xs text-gray-500">点击左侧事件查看清洗依据</p>
            </div>
          </div>

          {activeResult ? (
            <div className="space-y-5">
              <div>
                <p className="text-xs text-gray-500">Event ID</p>
                <p className="text-sm font-medium text-gray-900 break-all mt-1">{activeResult.event_id}</p>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-sm text-gray-500">最终建议</span>
                <StatusBadge value={activeResult.suggestion} />
              </div>
              <div className="rounded-lg bg-gray-50 p-4">
                <p className="text-sm font-medium text-gray-900 mb-2">音频</p>
                <div className="space-y-1 text-sm text-gray-600">
                  <p>标签：{formatAudioLabel(activeResult.audio?.label)}</p>
                  <p>鼾声分数：{formatScore(activeResult.audio?.snore_score)}</p>
                  <p>板端置信度：{formatScore(activeResult.audio?.board_confidence)}</p>
                  <p>活跃片段：{formatPercent(activeResult.audio?.features?.active_chunk_ratio)}</p>
                </div>
              </div>
              <div className="rounded-lg bg-gray-50 p-4">
                <p className="text-sm font-medium text-gray-900 mb-2">雷达</p>
                <div className="space-y-1 text-sm text-gray-600">
                  <p>质量：{activeResult.radar?.quality?.grade || '-'}</p>
                  <p>帧数：{activeResult.radar?.frame_count ?? '-'}</p>
                  <p>丢包：{formatPercent(activeResult.radar?.loss_ratio)}</p>
                  <p>体动：{activeResult.radar?.motion_level || '-'}</p>
                </div>
              </div>
              <div className="rounded-lg bg-gray-50 p-4">
                <p className="text-sm font-medium text-gray-900 mb-2">清洗理由</p>
                <p className="text-sm text-gray-600">{activeResult.reason || activeResult.audio?.reason || '-'}</p>
              </div>
            </div>
          ) : (
            <div className="h-64 flex items-center justify-center text-sm text-gray-500">暂无清洗结果</div>
          )}
        </div>
      </div>
    </div>
  )
}

export default DataAnnotation
