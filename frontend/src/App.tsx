import { useEffect, useState } from 'react'
import { Layout, Menu } from 'antd'
import { Navigate, Route, Routes, useLocation, useNavigate } from 'react-router'
import { getConfig } from './api'
import JobsView from './views/JobsView'
import TermsView from './views/TermsView'
import CandidatesView from './views/CandidatesView'

const MENU_ITEMS = [
  { key: '/jobs', label: '翻译' },
  { key: '/candidates', label: '候选术语' },
  { key: '/terms', label: '术语库' },
]

export default function App() {
  const location = useLocation()
  const navigate = useNavigate()
  const [version, setVersion] = useState('')

  useEffect(() => {
    getConfig()
      .then((cfg) => setVersion(cfg.app_version))
      .catch(() => setVersion(''))
  }, [])

  return (
    <Layout className="layout">
      <Layout.Header className="header">
        <div className="brand">
          <img src={`${import.meta.env.BASE_URL}favicon.svg`} alt="" className="brand-logo" />
          CRF 翻译
        </div>
        <Menu
          mode="horizontal"
          className="top-menu"
          items={MENU_ITEMS}
          selectedKeys={[location.pathname]}
          onClick={({ key }) => navigate(key)}
          style={{ flex: 1, minWidth: 0 }}
        />
      </Layout.Header>
      <Layout.Content className="page">
        <Routes>
          <Route path="/" element={<Navigate to="/jobs" replace />} />
          <Route path="/jobs" element={<JobsView />} />
          <Route path="/terms" element={<TermsView />} />
          <Route path="/candidates" element={<CandidatesView />} />
          <Route path="*" element={<Navigate to="/jobs" replace />} />
        </Routes>
      </Layout.Content>
      <Layout.Footer className="footer">{version}</Layout.Footer>
    </Layout>
  )
}
