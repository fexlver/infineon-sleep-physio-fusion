import { useState } from 'react'
import { Activity, LockKeyhole, LogIn, User, UserPlus } from 'lucide-react'
import { api } from '../api'
import ShinyText from './effects/ShinyText'
import TextPressure from './effects/TextPressure'

const FLOATING_LINE_COUNT = 34

function FloatingLines() {
  const lines = Array.from({ length: FLOATING_LINE_COUNT }, (_, index) => {
    const position = (index * 37) % 100
    const height = 34 + ((index * 13) % 34)
    const delay = -((index * 0.42) % 9)
    const duration = 9 + ((index * 7) % 10)
    const drift = ((index % 5) - 2) * 16
    const opacity = 0.12 + ((index % 6) * 0.035)
    return { position, height, delay, duration, drift, opacity }
  })

  return (
    <div className="floating-lines" aria-hidden="true">
      {lines.map((line, index) => (
        <span
          key={index}
          className="floating-line"
          style={{
            '--line-x': `${line.position}%`,
            '--line-height': `${line.height}vh`,
            '--line-delay': `${line.delay}s`,
            '--line-duration': `${line.duration}s`,
            '--line-drift': `${line.drift}px`,
            '--line-opacity': line.opacity,
          }}
        />
      ))}
    </div>
  )
}

function AuthPage({ onAuthenticated }) {
  const [mode, setMode] = useState('login')
  const [form, setForm] = useState({
    username: '',
    password: '',
    display_name: '',
  })
  const [submitting, setSubmitting] = useState(false)
  const [message, setMessage] = useState('')

  const setField = (field, value) => setForm((current) => ({ ...current, [field]: value }))

  const submit = async (event) => {
    event.preventDefault()
    setSubmitting(true)
    setMessage('')
    try {
      const payload = {
        username: form.username,
        password: form.password,
        ...(mode === 'register' ? { display_name: form.display_name } : {}),
      }
      const result = mode === 'register' ? await api.register(payload) : await api.login(payload)
      onAuthenticated(result)
    } catch (error) {
      setMessage(error.message || '认证失败')
    } finally {
      setSubmitting(false)
    }
  }

  const isRegister = mode === 'register'

  return (
    <div className="auth-screen">
      <FloatingLines />
      <div className="auth-shell">
        <section className="auth-copy" aria-label="系统概览">
          <div className="auth-copy-kicker">Sleep Data Fusion</div>
          <ShinyText as="h1" text="多模态睡眠生理数据采集系统" />
          <p>音频鼾声事件、毫米波雷达窗口与心率数据在统一时间轴内完成采集、对齐和标注。</p>
          <div className="auth-signal-grid">
            <div>
              <span>Audio</span>
              <strong>Snore Event</strong>
            </div>
            <div>
              <span>Radar</span>
              <strong>Motion Window</strong>
            </div>
            <div>
              <span>Heart Rate</span>
              <strong>Cloud Sync</strong>
            </div>
          </div>
        </section>

        <section className="auth-card" aria-label="登录系统">
          <div className="mb-7 flex items-center gap-3">
            <div className="auth-brand-mark">
              <Activity className="h-5 w-5" />
            </div>
            <div className="min-w-0">
              <h2 className="auth-card-title">数据采集控制台</h2>
              <p className="auth-card-subtitle">Session-based Monitoring</p>
            </div>
          </div>

          <div className="auth-mode-toggle">
            <button
              type="button"
              onClick={() => {
                setMode('login')
                setMessage('')
              }}
              className={`auth-mode-button ${!isRegister ? 'auth-mode-button-active' : ''}`}
            >
              <LogIn className="h-4 w-4" />
              <span>登录</span>
            </button>
            <button
              type="button"
              onClick={() => {
                setMode('register')
                setMessage('')
              }}
              className={`auth-mode-button ${isRegister ? 'auth-mode-button-active' : ''}`}
            >
              <UserPlus className="h-4 w-4" />
              <span>注册</span>
            </button>
          </div>

          {message && (
            <div className="auth-message">
              {message}
            </div>
          )}

          <form className="auth-form" onSubmit={submit}>
            <label className="block">
              <span className="auth-label">用户名</span>
              <div className="relative">
                <User className="auth-input-icon" />
                <input
                  className="auth-input pl-10"
                  value={form.username}
                  onChange={(event) => setField('username', event.target.value)}
                  placeholder="3-40 位字母、数字或 ._@-"
                  autoComplete="username"
                  required
                />
              </div>
            </label>

            {isRegister && (
              <label className="block">
                <span className="auth-label">显示名称</span>
                <input
                  className="auth-input"
                  value={form.display_name}
                  onChange={(event) => setField('display_name', event.target.value)}
                  placeholder="标注员姓名"
                />
              </label>
            )}

            <label className="block">
              <span className="auth-label">密码</span>
              <div className="relative">
                <LockKeyhole className="auth-input-icon" />
                <input
                  className="auth-input pl-10"
                  value={form.password}
                  onChange={(event) => setField('password', event.target.value)}
                  placeholder="至少 6 位"
                  type="password"
                  autoComplete={isRegister ? 'new-password' : 'current-password'}
                  required
                />
              </div>
            </label>

            <button
              type="submit"
              disabled={submitting}
              className="auth-submit"
            >
              {isRegister ? <UserPlus className="h-4 w-4" /> : <LogIn className="h-4 w-4" />}
              <span>{submitting ? '处理中' : isRegister ? '注册并进入系统' : '登录系统'}</span>
            </button>
          </form>
        </section>
      </div>
      <div className="auth-credit">
        <TextPressure text="王昇旭 · 13482542226" />
      </div>
    </div>
  )
}

export default AuthPage
