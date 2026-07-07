import { useEffect, useState } from 'react'
import { Activity, BarChart3, Database, FileText, LogOut, Settings, User } from 'lucide-react'
import { api, authStore } from './api'
import AuthPage from './components/AuthPage'
import Dashboard from './components/Dashboard'
import DataAnnotation from './components/DataAnnotation'
import DataManagement from './components/DataManagement'
import SettingsPage from './components/SettingsPage'
import ShinyText from './components/effects/ShinyText'

function App() {
  const [activeTab, setActiveTab] = useState('capture')
  const [authSession, setAuthSession] = useState(() => authStore.get())
  const [authLoading, setAuthLoading] = useState(Boolean(authStore.get()?.token))

  const navItems = [
    { id: 'capture', icon: Activity, label: '采集控制' },
    { id: 'management', icon: Database, label: '数据管理' },
    { id: 'analysis', icon: BarChart3, label: '清洗分析' },
    { id: 'annotation', icon: FileText, label: '多模态标注' },
    { id: 'settings', icon: Settings, label: '系统设置' },
  ]

  useEffect(() => {
    const stored = authStore.get()
    if (!stored?.token) {
      setAuthLoading(false)
      return
    }
    api.me()
      .then((payload) => {
        const nextSession = { ...stored, user: payload.user }
        authStore.set(nextSession)
        setAuthSession(nextSession)
      })
      .catch(() => {
        authStore.clear()
        setAuthSession(null)
      })
      .finally(() => setAuthLoading(false))
  }, [])

  const handleAuthenticated = (payload) => {
    authStore.set(payload)
    setAuthSession(payload)
  }

  const handleLogout = async () => {
    try {
      await api.logout()
    } catch {
      // 本地退出优先，后端 token 失效或服务不可用时也清理前端态。
    }
    authStore.clear()
    setAuthSession(null)
    setActiveTab('capture')
  }

  if (authLoading) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-gray-50 text-sm text-gray-500">
        正在校验登录状态...
      </div>
    )
  }

  if (!authSession?.user) {
    return <AuthPage onAuthenticated={handleAuthenticated} />
  }

  const displayName = authSession.user.display_name || authSession.user.username || '标注员'

  return (
    <div className="app-frame">
      <header className="app-header">
        <div className="app-header-inner">
          <div className="app-header-row">
            <div className="brand-lockup">
              <div className="min-w-0">
                <ShinyText
                  as="h1"
                  className="brand-title"
                  text="✨多模态睡眠生理数据采集系统"
                  color="#1d1d1f"
                  shineColor="#0071e3"
                  speed={2.8}
                  spread={120}
                  pauseOnHover
                />
              </div>
            </div>
            <div className="user-cluster">
              <div className="user-avatar">
                <User className="h-4 w-4" />
              </div>
              <span className="max-w-32 truncate text-sm font-medium text-gray-700">{displayName}</span>
              <button
                type="button"
                onClick={handleLogout}
                className="quiet-icon-button"
              >
                <LogOut className="h-4 w-4" />
                <span>退出</span>
              </button>
            </div>
          </div>
        </div>
      </header>

      <div className="app-layout">
        <nav className="app-sidebar" aria-label="主导航">
          <div className="app-nav-group">
            {navItems.map((item) => (
              <button
                key={item.id}
                onClick={() => setActiveTab(item.id)}
                className={`nav-item ${activeTab === item.id ? 'nav-item-active' : ''}`}
              >
                <item.icon className="h-5 w-5 shrink-0" />
                <span>{item.label}</span>
              </button>
            ))}
          </div>
        </nav>

        <main className="app-main">
          <div key={activeTab} className="view-transition">
            {activeTab === 'capture' && <Dashboard />}
            {activeTab === 'management' && <DataManagement />}
            {activeTab === 'analysis' && <DataAnnotation mode="analysis" />}
            {activeTab === 'annotation' && <DataAnnotation mode="annotation" />}
            {activeTab === 'settings' && <SettingsPage />}
          </div>
        </main>
      </div>

      <footer className="app-footer">
        <div className="app-footer-inner">
          <div aria-hidden="true" />
          <div className="app-footer-content">
            <span><strong>项目作者</strong>：王昇旭</span>
            <span><strong>联系方式</strong>：13482542226</span>
          </div>
        </div>
      </footer>
    </div>
  )
}

export default App
