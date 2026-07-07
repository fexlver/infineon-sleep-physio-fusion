const API_BASE = import.meta.env.VITE_API_BASE || 'http://localhost:8080/api'
const AUTH_STORAGE_KEY = 'sleep_monitor_auth'

function apiUrl(path) {
  return `${API_BASE}${path}`
}

function encodePath(value) {
  return encodeURIComponent(value)
}

function boardUrl(setupUrl, path) {
  return `${String(setupUrl || '').replace(/\/+$/, '')}${path}`
}

function queryString(params) {
  const search = new URLSearchParams()
  Object.entries(params).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== '') search.set(key, String(value))
  })
  const text = search.toString()
  return text ? `?${text}` : ''
}

export const authStore = {
  get: () => {
    if (typeof localStorage === 'undefined') return null
    try {
      const payload = JSON.parse(localStorage.getItem(AUTH_STORAGE_KEY) || 'null')
      return payload?.token ? payload : null
    } catch {
      return null
    }
  },
  set: (payload) => {
    if (typeof localStorage === 'undefined') return
    localStorage.setItem(AUTH_STORAGE_KEY, JSON.stringify(payload))
  },
  clear: () => {
    if (typeof localStorage === 'undefined') return
    localStorage.removeItem(AUTH_STORAGE_KEY)
  },
}

async function requestBoard(setupUrl, path, options = {}) {
  const {
    method = 'GET',
    payload,
    timeoutMs = 5000,
    opaqueFallback = false,
  } = options
  const controller = new AbortController()
  const timeout = setTimeout(() => controller.abort(), timeoutMs)
  const body = payload === undefined ? undefined : JSON.stringify(payload)
  try {
    const response = await fetch(boardUrl(setupUrl, path), {
      method,
      headers: body ? { 'Content-Type': 'application/json' } : {},
      body,
      signal: controller.signal,
    })
    if (!response.ok) {
      const text = await response.text()
      throw new Error(text || `HTTP ${response.status}`)
    }
    const text = await response.text()
    let responseBody = {}
    try {
      responseBody = text ? JSON.parse(text) : {}
    } catch {
      responseBody = { raw: text }
    }
    return { ok: true, transport: 'browser', status_code: response.status, body: responseBody }
  } catch (error) {
    if (!opaqueFallback || method === 'GET') throw error
    const fallbackController = new AbortController()
    const fallbackTimeout = setTimeout(() => fallbackController.abort(), timeoutMs)
    try {
      // 部分板端 HTTP 服务未配置 CORS，no-cors 模式只能确认请求已交给浏览器发送，无法读取响应。
      await fetch(boardUrl(setupUrl, path), {
        method,
        mode: 'no-cors',
        headers: body ? { 'Content-Type': 'text/plain;charset=UTF-8' } : {},
        body,
        signal: fallbackController.signal,
      })
      return { ok: true, transport: 'browser-opaque', opaque: true }
    } finally {
      clearTimeout(fallbackTimeout)
    }
  } finally {
    clearTimeout(timeout)
  }
}

async function request(path, options = {}) {
  const { headers = {}, ...rest } = options
  const token = authStore.get()?.token
  const response = await fetch(apiUrl(path), {
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...headers,
    },
    ...rest,
  })
  if (!response.ok) {
    const text = await response.text()
    let message = text || `HTTP ${response.status}`
    try {
      const payload = JSON.parse(text)
      message = payload.detail || message
    } catch {
      // 非 JSON 错误保持原始文本，便于定位后端异常。
    }
    throw new Error(message)
  }
  return response.json()
}

async function requestText(path, options = {}) {
  const { headers = {}, ...rest } = options
  const token = authStore.get()?.token
  const response = await fetch(apiUrl(path), {
    headers: {
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...headers,
    },
    ...rest,
  })
  if (!response.ok) {
    const text = await response.text()
    throw new Error(text || `HTTP ${response.status}`)
  }
  return response.text()
}

async function requestBlob(path, options = {}) {
  const { headers = {}, ...rest } = options
  const token = authStore.get()?.token
  const response = await fetch(apiUrl(path), {
    headers: {
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...headers,
    },
    ...rest,
  })
  if (!response.ok) {
    const text = await response.text()
    throw new Error(text || `HTTP ${response.status}`)
  }
  return response.blob()
}

async function requestForm(path, formData, options = {}) {
  const { headers = {}, ...rest } = options
  const token = authStore.get()?.token
  const response = await fetch(apiUrl(path), {
    method: 'POST',
    headers: {
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...headers,
    },
    body: formData,
    ...rest,
  })
  if (!response.ok) {
    const text = await response.text()
    let message = text || `HTTP ${response.status}`
    try {
      const payload = JSON.parse(text)
      message = payload.detail || message
    } catch {
      // 保留原始错误文本。
    }
    throw new Error(message)
  }
  return response.json()
}

export const api = {
  register: (payload) => request('/auth/register', { method: 'POST', body: JSON.stringify(payload) }),
  login: (payload) => request('/auth/login', { method: 'POST', body: JSON.stringify(payload) }),
  me: () => request('/auth/me'),
  logout: () => request('/auth/logout', { method: 'POST' }),
  health: () => request('/health'),
  serviceStatus: () => request('/services/status'),
  captureStatus: () => request('/capture/status'),
  subjects: () => request('/subjects'),
  createSubject: (payload) => request('/subjects', { method: 'POST', body: JSON.stringify(payload) }),
  deleteSubject: (subjectId) => request(`/subjects/${subjectId}`, { method: 'DELETE' }),
  sessions: ({ compact = false, signal } = {}) => request(`/sessions${queryString({ compact: compact || undefined })}`, { signal }),
  createSession: (payload) => request('/sessions', { method: 'POST', body: JSON.stringify(payload) }),
  deleteSession: (sessionId) => request(`/sessions/${sessionId}`, { method: 'DELETE' }),
  activeSession: () => request('/sessions/active'),
  startSession: (sessionId) => request(`/sessions/${sessionId}/start`, { method: 'POST' }),
  stopSession: (sessionId) => request(`/sessions/${sessionId}/stop`, { method: 'POST' }),
  sessionEvents: (sessionId) => request(`/sessions/${sessionId}/events`),
  sessionEventsPage: (sessionId, { offset = 0, limit = 50, search = '', signal } = {}) => request(
    `/sessions/${encodePath(sessionId)}/events${queryString({ offset, limit, search })}`,
    { signal },
  ),
  eventDetail: (sessionId, eventId) => request(`/sessions/${encodePath(sessionId)}/events/${encodePath(eventId)}`),
  eventVisualization: (sessionId, eventId, maxPoints = 1200) => request(`/sessions/${encodePath(sessionId)}/events/${encodePath(eventId)}/visualization?max_points=${maxPoints}`),
  eventAudioUrl: (sessionId, eventId) => apiUrl(`/sessions/${encodePath(sessionId)}/events/${encodePath(eventId)}/audio.wav`),
  alignSession: (sessionId) => request(`/sessions/${sessionId}/align`, { method: 'POST' }),
  importHeartRate: (sessionId, { heartFile, rriFile, timezone = 'Asia/Hong_Kong', preEventS = 30, postEventS = 120, offsetS = 0, dryRun = false }) => {
    const formData = new FormData()
    formData.set('heart_csv', heartFile)
    if (rriFile) formData.set('rri_csv', rriFile)
    formData.set('timezone', timezone)
    formData.set('pre_event_s', String(preEventS))
    formData.set('post_event_s', String(postEventS))
    formData.set('offset_s', String(offsetS))
    formData.set('dry_run', String(dryRun))
    return requestForm(`/sessions/${encodePath(sessionId)}/heart-rate/import`, formData)
  },
  createCleaningRun: (sessionId, mode = 'fast') => request(`/sessions/${sessionId}/cleaning-runs`, { method: 'POST', body: JSON.stringify({ session_id: sessionId, mode }) }),
  latestCleaningRun: (sessionId) => request(`/sessions/${sessionId}/cleaning-runs/latest`),
  latestCleaningStatus: (sessionId, { signal } = {}) => request(
    `/sessions/${encodePath(sessionId)}/cleaning-runs/latest/status`,
    { signal },
  ),
  latestCleaningQueue: (sessionId, { offset = 0, limit = 50, suggestion = 'all', search = '', signal } = {}) => request(
    `/sessions/${encodePath(sessionId)}/cleaning-runs/latest/queue${queryString({ offset, limit, suggestion, search })}`,
    { signal },
  ),
  annotationSchema: () => request('/annotation-schema'),
  annotationQueue: (sessionId, { offset = 0, limit = 50, filter = 'all', search = '', resync = false, signal } = {}) => request(
    `/sessions/${encodePath(sessionId)}/annotation-queue${queryString({ offset, limit, filter, search, resync: resync || undefined })}`,
    { signal },
  ),
  eventAnnotation: (sessionId, eventId) => request(`/sessions/${encodePath(sessionId)}/events/${encodePath(eventId)}/annotation`),
  saveAnnotation: (sessionId, eventId, payload) => request(
    `/sessions/${encodePath(sessionId)}/events/${encodePath(eventId)}/annotation`,
    { method: 'PUT', body: JSON.stringify(payload) },
  ),
  annotationsExport: (sessionId) => requestText(`/sessions/${encodePath(sessionId)}/annotations/export`),
  annotationsExportPackage: (sessionId) => requestBlob(`/sessions/${encodePath(sessionId)}/annotations/export-package`),
  annotationsExportUrl: (sessionId) => apiUrl(`/sessions/${encodePath(sessionId)}/annotations/export`),
  devices: () => request('/devices'),
  deviceStatus: () => request('/devices/status'),
  networkInterfaces: () => request('/network/interfaces'),
  networkProfile: () => request('/system/network-profile'),
  boardSetupStatusDirect: (_nodeId, setupUrl) => requestBoard(setupUrl, '/status'),
  boardSetupHeartbeatDirect: (setupUrl) => requestBoard(setupUrl, '/test-heartbeat', { method: 'POST', opaqueFallback: true }),
  provisionDeviceDirect: (nodeId, payload) => {
    const { setup_url: setupUrl, ...configPayload } = payload
    return requestBoard(setupUrl, '/config', {
      method: 'POST',
      payload: { ...configPayload, node_id: nodeId },
      opaqueFallback: true,
    })
  },
  boardSetupStatus: (nodeId, setupUrl) => request(`/devices/${encodePath(nodeId)}/setup/status`, { method: 'POST', body: JSON.stringify({ setup_url: setupUrl }) }),
  boardSetupHeartbeat: (setupUrl) => request('/devices/setup/test-heartbeat', { method: 'POST', body: JSON.stringify({ setup_url: setupUrl }) }),
  provisionDevice: (nodeId, payload) => request(`/devices/${encodePath(nodeId)}/provision`, { method: 'POST', body: JSON.stringify(payload) }),
  linkTestDevice: (nodeId, payload) => request(`/devices/${encodePath(nodeId)}/link-test`, { method: 'POST', body: JSON.stringify(payload) }),
  provisionBoard: (payload) => request('/devices/provision', { method: 'POST', body: JSON.stringify(payload) }),
}
