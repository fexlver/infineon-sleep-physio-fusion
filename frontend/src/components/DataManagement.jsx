import { useEffect, useMemo, useRef, useState } from 'react'
import { Calendar, Database, FileAudio, Plus, RefreshCw, Trash2, UserRound } from 'lucide-react'
import { api } from '../api'
import EventDetail from './EventDetail'

const EVENT_PAGE_SIZE = 50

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
  return `${(duration / 1000).toFixed(1)} 秒`
}

function formatTime(value) {
  if (!value) return '-'
  const date = new Date(Number(value))
  if (Number.isNaN(date.getTime())) return '-'
  return date.toLocaleString()
}

function DataManagement() {
  const [subjects, setSubjects] = useState([])
  const [sessions, setSessions] = useState([])
  const [events, setEvents] = useState([])
  const [eventTotal, setEventTotal] = useState(0)
  const [eventOffset, setEventOffset] = useState(0)
  const [loadingEvents, setLoadingEvents] = useState(false)
  const [selectedSession, setSelectedSession] = useState('')
  const [selectedEventId, setSelectedEventId] = useState('')
  const [selectedSubjectId, setSelectedSubjectId] = useState('')
  const [message, setMessage] = useState('')
  const eventAbortRef = useRef(null)
  const [subjectForm, setSubjectForm] = useState({
    name: '',
    gender: '',
    age: '',
    height_cm: '',
    weight_kg: '',
    notes: '',
  })
  const [sessionForm, setSessionForm] = useState({
    subject_id: '',
    title: '',
    scenario: '',
    radar_position: '',
    audio_position: '',
    notes: '',
  })

  const loadEventPage = async (sessionId, offset = 0) => {
    eventAbortRef.current?.abort()
    if (!sessionId) {
      setEvents([])
      setEventTotal(0)
      setEventOffset(0)
      setLoadingEvents(false)
      return true
    }

    const controller = new AbortController()
    eventAbortRef.current = controller
    setLoadingEvents(true)
    try {
      const page = await api.sessionEventsPage(sessionId, {
        offset,
        limit: EVENT_PAGE_SIZE,
        signal: controller.signal,
      })
      if (eventAbortRef.current !== controller) return false
      setEvents(page.items || [])
      setEventTotal(Number(page.total || 0))
      setEventOffset(Number(page.offset || 0))
      return true
    } catch (error) {
      if (error.name === 'AbortError') return false
      setMessage(`无法读取事件数据：${error.message}`)
      return false
    } finally {
      if (eventAbortRef.current === controller) setLoadingEvents(false)
    }
  }

  const load = async (sessionId = selectedSession, offset = 0) => {
    try {
      const [subjectList, sessionList] = await Promise.all([api.subjects(), api.sessions({ compact: true })])
      setSubjects(subjectList)
      setSessions(sessionList)
      setSelectedSubjectId((current) => (
        subjectList.some((subject) => subject.subject_id === current) ? current : subjectList[0]?.subject_id || ''
      ))
      const candidateSession = sessionId || selectedSession
      const nextSession = sessionList.some((session) => session.session_id === candidateSession)
        ? candidateSession
        : sessionList[0]?.session_id || ''
      setSelectedSession(nextSession)
      setSelectedEventId('')
      const loaded = await loadEventPage(nextSession, offset)
      if (loaded) setMessage('')
    } catch (error) {
      setMessage(`无法读取后端数据：${error.message}`)
    }
  }

  const changeSession = async (sessionId) => {
    setSelectedSession(sessionId)
    setSelectedEventId('')
    setEvents([])
    setEventTotal(0)
    const loaded = await loadEventPage(sessionId, 0)
    if (loaded) setMessage('')
  }

  useEffect(() => {
    load('')
    // 初次进入页面时加载一次，后续由刷新按钮和批次选择触发。
    return () => eventAbortRef.current?.abort()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const selectedSessionData = useMemo(
    () => sessions.find((session) => session.session_id === selectedSession),
    [sessions, selectedSession],
  )
  const selectedSubject = useMemo(
    () => subjects.find((subject) => subject.subject_id === selectedSessionData?.subject_id),
    [subjects, selectedSessionData],
  )
  const selectedSubjectForDelete = useMemo(
    () => subjects.find((subject) => subject.subject_id === selectedSubjectId),
    [subjects, selectedSubjectId],
  )
  const captureContext = selectedSessionData?.capture_context || {}

  const createSubject = async () => {
    const payload = {
      ...subjectForm,
      age: subjectForm.age ? Number(subjectForm.age) : null,
      height_cm: subjectForm.height_cm ? Number(subjectForm.height_cm) : null,
      weight_kg: subjectForm.weight_kg ? Number(subjectForm.weight_kg) : null,
    }
    const subject = await api.createSubject(payload)
    setSubjectForm({ name: '', gender: '', age: '', height_cm: '', weight_kg: '', notes: '' })
    setSessionForm((current) => ({ ...current, subject_id: subject.subject_id }))
    await load(selectedSession)
  }

  const deleteSelectedSubject = async () => {
    if (!selectedSubjectForDelete) {
      setMessage('请先选择要删除的人员')
      return
    }
    const label = selectedSubjectForDelete.name || selectedSubjectForDelete.subject_id
    if (!window.confirm(`确定删除人员“${label}”吗？如果该人员已有采集批次，请先删除对应批次。`)) return
    try {
      await api.deleteSubject(selectedSubjectForDelete.subject_id)
      setSelectedSubjectId('')
      if (sessionForm.subject_id === selectedSubjectForDelete.subject_id) {
        setSessionForm((current) => ({ ...current, subject_id: '' }))
      }
      await load(selectedSession)
      setMessage(`已删除人员：${label}`)
    } catch (error) {
      setMessage(`删除人员失败：${error.message}`)
    }
  }

  const createSession = async () => {
    if (!sessionForm.subject_id) {
      setMessage('请先选择人员，再创建采集批次')
      return
    }
    const session = await api.createSession(sessionForm)
    setSessionForm({
      subject_id: sessionForm.subject_id,
      title: '',
      scenario: '',
      radar_position: '',
      audio_position: '',
      notes: '',
    })
    await load(session.session_id)
  }

  const deleteSelectedSession = async () => {
    if (!selectedSessionData) {
      setMessage('请先选择要删除的采集批次')
      return
    }
    const label = selectedSessionData.title || selectedSessionData.session_id
    if (!window.confirm(`确定删除采集批次“${label}”及其事件数据吗？`)) return
    try {
      await api.deleteSession(selectedSessionData.session_id)
      setSelectedSession('')
      setSelectedEventId('')
      await load('')
      setMessage(`已删除采集批次：${label}`)
    } catch (error) {
      setMessage(`删除失败：${error.message}`)
    }
  }

  const stats = [
    { label: '人员数量', value: subjects.length, icon: UserRound },
    { label: '采集批次', value: sessions.length, icon: Database },
    { label: '当前事件', value: eventTotal, icon: FileAudio },
    { label: '数据根目录', value: 'data/subjects', icon: Calendar },
  ]

  if (selectedEventId && selectedSession) {
    return (
      <EventDetail
        sessionId={selectedSession}
        eventId={selectedEventId}
        onBack={() => setSelectedEventId('')}
      />
    )
  }

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-xl font-bold text-gray-900">数据管理</h2>
          <p className="text-sm text-gray-500">按人员、采集批次和采集条件管理原始音频、雷达和预留心率数据。</p>
        </div>
        <button onClick={() => load(selectedSession, eventOffset)} className="flex items-center space-x-2 px-4 py-2 bg-gray-100 hover:bg-gray-200 text-gray-700 font-medium rounded-lg">
          <RefreshCw className="w-4 h-4" />
          <span>刷新</span>
        </button>
      </div>

      {message && <div className="p-4 bg-yellow-50 text-yellow-800 rounded-lg border border-yellow-100 text-sm">{message}</div>}

      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4">
        {stats.map((stat) => (
          <div key={stat.label} className="bg-white rounded-xl shadow-sm p-5 border border-gray-100">
            <div className="flex items-center justify-between">
              <div>
                <p className="text-sm text-gray-500">{stat.label}</p>
                <p className="text-2xl font-bold text-gray-900 mt-1">{stat.value}</p>
              </div>
              <div className="w-12 h-12 bg-blue-100 rounded-lg flex items-center justify-center">
                <stat.icon className="w-6 h-6 text-blue-600" />
              </div>
            </div>
          </div>
        ))}
      </div>

      <div className="grid grid-cols-1 xl:grid-cols-2 gap-6">
        <div className="bg-white rounded-xl shadow-sm border border-gray-100 p-6">
          <h3 className="font-semibold text-gray-900 mb-4">新增人员</h3>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <input className="px-4 py-2 border border-gray-200 rounded-lg" placeholder="姓名或编号" value={subjectForm.name} onChange={(e) => setSubjectForm({ ...subjectForm, name: e.target.value })} />
            <input className="px-4 py-2 border border-gray-200 rounded-lg" placeholder="性别" value={subjectForm.gender} onChange={(e) => setSubjectForm({ ...subjectForm, gender: e.target.value })} />
            <input className="px-4 py-2 border border-gray-200 rounded-lg" placeholder="年龄" value={subjectForm.age} onChange={(e) => setSubjectForm({ ...subjectForm, age: e.target.value })} />
            <input className="px-4 py-2 border border-gray-200 rounded-lg" placeholder="身高 cm" value={subjectForm.height_cm} onChange={(e) => setSubjectForm({ ...subjectForm, height_cm: e.target.value })} />
            <input className="px-4 py-2 border border-gray-200 rounded-lg" placeholder="体重 kg" value={subjectForm.weight_kg} onChange={(e) => setSubjectForm({ ...subjectForm, weight_kg: e.target.value })} />
            <input className="px-4 py-2 border border-gray-200 rounded-lg" placeholder="备注" value={subjectForm.notes} onChange={(e) => setSubjectForm({ ...subjectForm, notes: e.target.value })} />
            <select className="md:col-span-2 px-4 py-2 border border-gray-200 rounded-lg" value={selectedSubjectId} onChange={(e) => setSelectedSubjectId(e.target.value)}>
              <option value="">选择要删除的人员</option>
              {subjects.map((subject) => (
                <option key={subject.subject_id} value={subject.subject_id}>{subject.name || subject.subject_id}</option>
              ))}
            </select>
          </div>
          <div className="mt-4 flex flex-wrap gap-3">
            <button onClick={createSubject} className="flex items-center space-x-2 px-4 py-2 bg-blue-500 hover:bg-blue-600 text-white font-medium rounded-lg">
              <Plus className="w-4 h-4" />
              <span>保存人员</span>
            </button>
            <button
              onClick={deleteSelectedSubject}
              disabled={!selectedSubjectForDelete}
              className="flex items-center space-x-2 px-4 py-2 bg-red-50 hover:bg-red-100 disabled:bg-gray-100 disabled:text-gray-400 text-red-600 font-medium rounded-lg"
            >
              <Trash2 className="w-4 h-4" />
              <span>删除人员</span>
            </button>
          </div>
        </div>

        <div className="bg-white rounded-xl shadow-sm border border-gray-100 p-6">
          <h3 className="font-semibold text-gray-900 mb-4">新增采集批次</h3>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <select className="px-4 py-2 border border-gray-200 rounded-lg" value={sessionForm.subject_id} onChange={(e) => setSessionForm({ ...sessionForm, subject_id: e.target.value })}>
              <option value="">选择人员</option>
              {subjects.map((subject) => (
                <option key={subject.subject_id} value={subject.subject_id}>{subject.name || subject.subject_id}</option>
              ))}
            </select>
            <input className="px-4 py-2 border border-gray-200 rounded-lg" placeholder="批次名称" value={sessionForm.title} onChange={(e) => setSessionForm({ ...sessionForm, title: e.target.value })} />
            <input className="px-4 py-2 border border-gray-200 rounded-lg" placeholder="采集场景" value={sessionForm.scenario} onChange={(e) => setSessionForm({ ...sessionForm, scenario: e.target.value })} />
            <input className="px-4 py-2 border border-gray-200 rounded-lg" placeholder="雷达位置" value={sessionForm.radar_position} onChange={(e) => setSessionForm({ ...sessionForm, radar_position: e.target.value })} />
            <input className="px-4 py-2 border border-gray-200 rounded-lg" placeholder="音频采集位置" value={sessionForm.audio_position} onChange={(e) => setSessionForm({ ...sessionForm, audio_position: e.target.value })} />
            <input className="md:col-span-2 px-4 py-2 border border-gray-200 rounded-lg" placeholder="备注" value={sessionForm.notes} onChange={(e) => setSessionForm({ ...sessionForm, notes: e.target.value })} />
          </div>
          <button onClick={createSession} className="mt-4 flex items-center space-x-2 px-4 py-2 bg-blue-500 hover:bg-blue-600 text-white font-medium rounded-lg">
            <Plus className="w-4 h-4" />
            <span>创建批次</span>
          </button>
        </div>
      </div>

      <div className="bg-white rounded-xl shadow-sm border border-gray-100 p-6">
        <div className="flex items-center justify-between mb-4">
          <h3 className="font-semibold text-gray-900">采集情况说明</h3>
          <div className="flex items-center space-x-3">
            <select
              className="px-3 py-2 text-sm border border-gray-200 rounded-lg"
              value={selectedSession}
              onChange={(e) => {
                changeSession(e.target.value)
              }}
            >
              <option value="">选择批次</option>
              {sessions.map((session) => (
                <option key={session.session_id} value={session.session_id}>{session.title || session.session_id}</option>
              ))}
            </select>
            <button
              onClick={deleteSelectedSession}
              disabled={!selectedSessionData}
              className="flex items-center space-x-2 px-3 py-2 text-sm bg-red-50 hover:bg-red-100 disabled:bg-gray-100 disabled:text-gray-400 text-red-600 font-medium rounded-lg"
            >
              <Trash2 className="w-4 h-4" />
              <span>删除批次</span>
            </button>
          </div>
        </div>
        <div className="grid grid-cols-1 md:grid-cols-3 gap-4 text-sm">
          <div className="space-y-2">
            <p className="font-medium text-gray-900">人员信息</p>
            <p className="text-gray-600">姓名/编号：{displayValue(selectedSubject?.name || selectedSubject?.subject_id || selectedSessionData?.subject_id)}</p>
            <p className="text-gray-600">性别：{displayValue(selectedSubject?.gender)}</p>
            <p className="text-gray-600">年龄：{displayValue(selectedSubject?.age)}</p>
            <p className="text-gray-600">身高：{displayValue(selectedSubject?.height_cm, ' cm')}</p>
            <p className="text-gray-600">体重：{displayValue(selectedSubject?.weight_kg, ' kg')}</p>
          </div>
          <div className="space-y-2">
            <p className="font-medium text-gray-900">批次信息</p>
            <p className="text-gray-600">批次名称：{displayValue(selectedSessionData?.title)}</p>
            <p className="text-gray-600">采集场景：{displayValue(selectedSessionData?.scenario)}</p>
            <p className="text-gray-600">雷达位置：{displayValue(captureContext.radar_position)}</p>
            <p className="text-gray-600">存储位置：{displayValue(selectedSessionData?.storage_path)}</p>
          </div>
          <div className="space-y-2">
            <p className="font-medium text-gray-900">音频与备注</p>
            <p className="text-gray-600">音频采集位置：{displayValue(captureContext.audio_position)}</p>
            <p className="text-gray-600">批次备注：{displayValue(selectedSessionData?.notes)}</p>
            <p className="text-gray-600">人员备注：{displayValue(selectedSubject?.notes)}</p>
          </div>
        </div>
      </div>

      <div className="bg-white rounded-xl shadow-sm border border-gray-100">
        <div className="px-6 py-4 border-b border-gray-100 flex flex-wrap items-center justify-between gap-3">
          <div>
            <h3 className="font-semibold text-gray-900">采集批次与事件</h3>
            <p className="text-xs text-gray-500 mt-1">
              共 {eventTotal} 条{eventTotal > 0 ? ` · 第 ${Math.floor(eventOffset / EVENT_PAGE_SIZE) + 1} 页` : ''}
            </p>
          </div>
          <div className="flex items-center gap-2">
            <button
              onClick={() => loadEventPage(selectedSession, Math.max(0, eventOffset - EVENT_PAGE_SIZE))}
              disabled={loadingEvents || eventOffset === 0}
              className="px-3 py-1.5 text-sm rounded-lg bg-gray-100 hover:bg-gray-200 disabled:text-gray-400 disabled:hover:bg-gray-100"
            >
              上一页
            </button>
            <button
              onClick={() => loadEventPage(selectedSession, eventOffset + events.length)}
              disabled={loadingEvents || eventOffset + events.length >= eventTotal}
              className="px-3 py-1.5 text-sm rounded-lg bg-gray-100 hover:bg-gray-200 disabled:text-gray-400 disabled:hover:bg-gray-100"
            >
              下一页
            </button>
          </div>
        </div>
        <div className="max-h-[520px] overflow-auto">
          <table className="w-full min-w-[980px]">
            <thead className="sticky top-0 z-10">
              <tr className="bg-gray-50">
                <th className="px-6 py-3 text-left text-xs font-medium text-gray-500">事件目录</th>
                <th className="px-6 py-3 text-left text-xs font-medium text-gray-500">最近事件时间</th>
                <th className="px-6 py-3 text-left text-xs font-medium text-gray-500">音频时长</th>
                <th className="px-6 py-3 text-left text-xs font-medium text-gray-500">最大分贝</th>
                <th className="px-6 py-3 text-left text-xs font-medium text-gray-500">置信度</th>
                <th className="px-6 py-3 text-left text-xs font-medium text-gray-500">音频大小</th>
                <th className="px-6 py-3 text-left text-xs font-medium text-gray-500">雷达</th>
                <th className="px-6 py-3 text-left text-xs font-medium text-gray-500">心率</th>
                <th className="px-6 py-3 text-left text-xs font-medium text-gray-500">对齐</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100">
              {loadingEvents && (
                <tr>
                  <td className="px-6 py-8 text-sm text-gray-500 text-center" colSpan="9">正在加载当前页...</td>
                </tr>
              )}
              {!loadingEvents && events.map((event) => (
                <tr
                  key={event.event_id}
                  onClick={() => setSelectedEventId(event.event_id)}
                  className="hover:bg-blue-50 cursor-pointer"
                >
                  <td className="px-6 py-4 text-sm font-medium text-blue-700 break-all">{event.event_id}</td>
                  <td className="px-6 py-4 text-sm text-gray-600">{formatTime(event.received_at_unix_ms)}</td>
                  <td className="px-6 py-4 text-sm text-gray-600">{formatDurationMs(event.duration_ms)}</td>
                  <td className="px-6 py-4 text-sm text-gray-600">{displayValue(event.max_db)}</td>
                  <td className="px-6 py-4 text-sm text-gray-600">{displayValue(event.confidence)}</td>
                  <td className="px-6 py-4 text-sm text-gray-600">{formatBytes(event.audio_bytes)}</td>
                  <td className="px-6 py-4 text-sm text-gray-600">{event.files.radar_bin ? `${event.radar_frame_count || 0} 帧` : '待裁窗'}</td>
                  <td className="px-6 py-4 text-sm text-gray-600">{event.files.heart_rate_dir ? '目录已预留' : '缺失'}</td>
                  <td className="px-6 py-4 text-sm text-gray-600">{event.files.alignment ? '已生成' : '未生成'}</td>
                </tr>
              ))}
              {!loadingEvents && events.length === 0 && (
                <tr>
                  <td className="px-6 py-8 text-sm text-gray-500 text-center" colSpan="9">当前批次还没有事件数据</td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  )
}

export default DataManagement
